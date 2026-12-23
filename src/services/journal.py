"""Append-only files: how lines are linked, written, and set aside when a crash cut one short."""
import hashlib
import json
import os

GENESIS = "0" * 64


def chain_hash(event: dict) -> str:
    """sha256 over the canonical event without its own hash: links every line to the one before."""
    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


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
