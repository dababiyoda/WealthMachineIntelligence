"""Append-only files: how lines are linked, written, and set aside when a crash cut one short.

`Journal` is the one implementation of a durable record here. The ledger, the record of
refusals and the budget each keep their own file through it, so each has the same
properties: many processes may write, one at a time; every line is chained to the one
before; the clock belongs to the file; an append that was cut short is set aside; and a
file that was edited, reordered or shortened does not open.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Callable

GENESIS = "0" * 64
CLOCK_SKEW = timedelta(minutes=5)          # how far two clocks writing one file may disagree


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def chain_hash(event: dict) -> str:
    """sha256 over the canonical event without its own hash: links every line to the one before."""
    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _not_json(name: str):
    raise ValueError(f"{name} is not JSON")


def cut_unfinished_line(path: str, start: int = 0) -> None:
    """Move bytes after the last newline (from `start`) into `<path>.torn` and cut them off.

    Call it only while holding the file's write lock: then no writer is still at it,
    the append was interrupted, and its caller was never told it succeeded."""
    with open(path, "r+b") as fh:
        fh.seek(start)
        tail = fh.read()
        whole = tail.rfind(b"\n") + 1
        if whole == len(tail):
            return
        with open(path + ".torn", "ab") as torn:
            torn.write(tail[whole:] + b"\n")
            torn.flush()
            os.fsync(torn.fileno())
        fh.truncate(start + whole)
        fh.flush()
        os.fsync(fh.fileno())


def append_lines(fh, lines: list[str]) -> None:
    """Write whole lines and wait for the disk. `fh` is open "ab", unbuffered, and locked.

    On failure the file is cut back before the lock is released. A buffered handle
    would instead write its leftovers on closing, after another process had the lock."""
    data, start = "".join(line + "\n" for line in lines).encode("utf-8"), os.fstat(fh.fileno()).st_size
    try:
        while data:
            data = data[os.write(fh.fileno(), data):]
        os.fsync(fh.fileno())
    except OSError:
        os.ftruncate(fh.fileno(), start)
        raise


class Journal:
    """A hash-chained file that several processes may append to.

    `apply(op, args)` gives an event its meaning. It raises to refuse one, before anything
    is written, and it is what replays the file on open, so memory and file cannot disagree."""

    def __init__(self, path: str, apply: Callable[[str, dict], object], clock=None,
                 name: str = "ledger") -> None:
        self.path, self.name, self.now = path, name, clock or utc_now
        self._apply = apply
        self.hashes: list[str] = []          # of every event read or written, oldest first
        self._offset = 0
        self._last_at: datetime | None = None
        self.lost = ""                       # why this object may no longer write
        if os.path.exists(path):
            self._follow()

    @property
    def head(self) -> str:
        return self.hashes[-1] if self.hashes else GENESIS

    def _follow(self) -> None:
        """Verify and apply every whole line not read yet. An unfinished last line was never
        acknowledged: a crash, or a writer still at it."""
        with open(self.path, "rb") as fh:
            fh.seek(self._offset)
            raw = fh.read()
        raw = raw[: raw.rfind(b"\n") + 1]
        for line in raw.split(b"\n"):
            if not line.strip():
                continue
            where = f"{self.name} corrupt at line {len(self.hashes) + 1}"
            try:
                event = json.loads(line, parse_constant=_not_json)
                if event.get("prev_hash") != self.head or event.get("hash") != chain_hash(event):
                    raise ValueError("hash chain broken (edited, reordered or deleted event)")
                self._keep_time(parse_time(event["at"]))
                self._apply(event["op"], event["args"])
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                self.lost = f"{where}: {exc}"          # half applied: only a replay can tell
                raise RuntimeError(self.lost) from exc
            self.hashes.append(event["hash"])
        self._offset += len(raw)

    def _keep_time(self, at: datetime) -> None:
        """Events are written in order. One dated well before its predecessor was held back,
        forged, or stamped by a broken clock."""
        if self._last_at and at < self._last_at - CLOCK_SKEW:
            raise ValueError(f"time runs backwards, {at.isoformat()} after {self._last_at.isoformat()}")
        self._last_at = max(at, self._last_at or at)

    def write(self, op: str, args: dict, prepare: Callable[[dict, datetime], dict] | None = None,
              envelope: Callable[[dict], dict] | None = None):
        """Append one event and return what applying it returned.

        Under the lock, and after applying whatever other processes appended: `prepare`
        may complete or refuse the arguments, then `apply` may refuse the event. `envelope`
        adds fields beside `args` that say who and why, and carry no meaning on replay."""
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "ab", buffering=0) as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                if self.lost:
                    raise RuntimeError(f"an earlier write failed ({self.lost}); reopen the {self.name}")
                size = os.fstat(fh.fileno()).st_size
                if size < self._offset:
                    raise RuntimeError(f"{self.name} is shorter than when it was read: events were removed")
                if size > self._offset:
                    cut_unfinished_line(self.path, self._offset)
                    self._follow()
                moment = self.now()
                try:
                    self._keep_time(moment)
                except ValueError as exc:
                    raise RuntimeError(f"this machine's clock is behind the {self.name}: {exc}") from None
                args = prepare(args, moment) if prepare else args
                about = envelope(args) if envelope else {}
                result = self._apply(op, args)
                event = {**about, "op": op, "args": args, "at": moment.isoformat(), "prev_hash": self.head}
                event["hash"] = chain_hash(event)
                try:
                    append_lines(fh, [json.dumps(event, sort_keys=True, allow_nan=False)])
                except (OSError, TypeError, ValueError) as exc:
                    # Memory now holds an operation the file may not. Only a replay can tell.
                    self.lost = str(exc)
                    raise
                self.hashes.append(event["hash"])
                self._offset = os.fstat(fh.fileno()).st_size
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        return result

    def events(self) -> list[dict]:
        """Every event this object has verified, read from the file again."""
        if not self.hashes:
            return []
        with open(self.path, "rb") as fh:
            raw = fh.read(self._offset)
        return [json.loads(line) for line in raw.split(b"\n") if line.strip()]
