"""UAT's side of the RailScout loop: receive refinements, remember, improve.

docs/RAILSCOUT_LOOP_CONTRACT.md, messages 2-4. This module:

  * reads RailScout's acknowledgments and reports undelivered messages;
  * verifies each refinement (type, a source message UAT really sent, the
    source hash, a Kernel-valid packet), deduplicates it and acknowledges it;
  * keeps an append-only knowledge journal: mechanisms, negative evidence,
    strengthened seeds and which run consumed them;
  * answers the two questions the next cycle asks: which seeds to review,
    and which scouted ideas would only repay a known mistake.

A refinement informs; it never decides. Seeds go through the full pipeline
and the deterministic governor like any scouted idea.
"""

from __future__ import annotations

import fcntl
import glob
import hashlib
import json
import os
import re
from datetime import datetime, timezone

from adapters.contract_validation import validate_contract

from src.services.journal import append_lines, cut_unfinished_line

REFINEMENT_TYPE = "railscout.refinement.v1"
MAX_FILE_BYTES = 1024 * 1024


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def sha256(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:60] or "unnamed"


def _domains(evidence: list) -> set:
    return {re.sub(r"^www\.", "", (e.get("url") or "").split("/")[2].lower())
            for e in evidence if (e.get("url") or "").count("/") >= 2}


def _write_atomic(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_json(path: str):
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise ValueError("file exceeds 1 MiB")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class Knowledge:
    """Append-only, replayed journal: what UAT has learned across cycles."""

    def __init__(self, out_dir: str) -> None:
        self.out_dir = out_dir
        self.path = os.path.join(out_dir, "knowledge", "journal.jsonl")
        self.refinements: dict[str, dict] = {}
        self.mechanisms: dict[str, dict] = {}
        self.negative: dict[str, dict] = {}       # idea slug -> latest rejection
        self.seeds: dict[str, dict] = {}          # refinement id -> seed record
        self._lost = ""                           # set when a write failed: memory and file may differ
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    if not line.strip() or not line.endswith("\n"):
                        continue                          # an unfinished append was never acknowledged
                    try:
                        self._apply(json.loads(line))
                    except (ValueError, KeyError) as exc:
                        raise RuntimeError(f"knowledge journal corrupt at line {n}: {exc}") from exc

    def _apply(self, e: dict) -> None:
        kind = e["kind"]
        if kind == "refinement":
            self.refinements[e["refinement_id"]] = e
        elif kind == "mechanism":
            self.mechanisms.setdefault(e["mechanism_id"], e)
        elif kind == "negative":
            self.negative[e["idea"]] = e
        elif kind == "seed":
            self.seeds[e["refinement_id"]] = dict(e, used_by=None)
        elif kind == "seed_used":
            self.seeds[e["refinement_id"]]["used_by"] = e["run"]
        else:
            raise ValueError(f"unknown kind {kind!r}")

    def _append(self, events: list[dict]) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "ab", buffering=0) as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                if self._lost:
                    raise RuntimeError(f"an earlier write failed ({self._lost}); reopen the journal")
                cut_unfinished_line(self.path)
                for e in events:
                    self._apply(e)                 # validate before writing
                try:
                    append_lines(fh, [json.dumps(e, sort_keys=True) for e in events])
                except OSError as exc:
                    self._lost = str(exc)
                    raise
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    # -- what the next cycle asks ------------------------------------------------
    def pending_seeds(self) -> list[dict]:
        return [s for s in self.seeds.values() if s["used_by"] is None]

    def mark_seeds_used(self, refinement_ids: list[str], run: str) -> None:
        self._append([{"kind": "seed_used", "refinement_id": r, "run": run}
                      for r in refinement_ids if self.seeds.get(r, {}).get("used_by") is None])

    def remember_rejections(self, kept: list[dict]) -> None:
        """Record this cycle's REJECTED ideas so a later cycle does not repay them."""
        events = []
        for k in kept:
            if k["disposition"] != "REJECTED":
                continue
            msg = _read_json(k["path"])
            if self.negative.get(msg["idea"], {}).get("message_id") == msg["message_id"]:
                continue                                  # already recorded (a resumed run)
            events.append({"kind": "negative", "idea": msg["idea"], "message_id": msg["message_id"],
                           "run": msg["provenance"]["run"],
                           "reasons": msg["reasons"], "reconsider_when": msg["reconsider_when"],
                           "evidence_urls": sorted(e["url"] for e in msg["opportunity"]["evidence"])})
        if events:
            self._append(events)

    def known_dead_end(self, opp: dict, run: str | None = None) -> dict | None:
        """A scouted idea that only repeats a recorded rejection, with no new evidence.

        The reconsideration test is deliberately simple and checkable: any
        source the rejected version did not have reopens the idea.
        """
        prior = self.negative.get(slug(opp.get("name", "")))
        if prior is None or (run is not None and prior.get("run") == slug(run)):
            return None                                   # none, or this run's own verdict
        new = {e.get("url") for e in opp.get("evidence", []) if e.get("url")} - set(prior["evidence_urls"])
        return None if new else prior


def _sent_messages(out_dir: str) -> dict[str, str]:
    """message id -> path, for every disposition message UAT has written."""
    sent = {}
    for index in glob.glob(os.path.join(out_dir, "railscout-outbox", "*", "index.json")):
        for k in _read_json(index):
            sent[k["message_id"]] = k["path"]
    return sent


def delivery_status(out_dir: str, ack_dir: str) -> dict:
    """Which outbox messages RailScout has acknowledged; the rest await redelivery."""
    sent = _sent_messages(out_dir)
    acked, problems = set(), []
    for mid, path in sent.items():
        ack_path = os.path.join(ack_dir, f"{mid}.json")
        if not os.path.exists(ack_path):
            continue
        ack = _read_json(ack_path)
        if ack.get("sha256") != sha256(_read_json(path)):
            problems.append({"message_id": mid, "problem": "ack hash does not match the sent message"})
        elif ack.get("status") in ("accepted", "duplicate"):
            acked.add(mid)
        else:
            problems.append({"message_id": mid, "problem": f"{ack.get('status')}: {ack.get('reason')}"})
    return {"sent": len(sent), "acknowledged": len(acked),
            "awaiting": sorted(set(sent) - acked), "problems": problems}


def consume_returns(out_dir: str, returns_dir: str, now: datetime | None = None) -> dict:
    """Verify, deduplicate, acknowledge and learn from RailScout refinements."""
    now = now or datetime.now(timezone.utc)
    knowledge = Knowledge(out_dir)
    sent = _sent_messages(out_dir)
    ack_dir = os.path.join(out_dir, "railscout-return-acks")
    report = {"accepted": [], "duplicate": [], "rejected": []}
    for path in sorted(glob.glob(os.path.join(returns_dir, "*.json"))):
        try:
            ref = _read_json(path)
        except (OSError, ValueError) as exc:
            report["rejected"].append({"file": os.path.basename(path), "reason": str(exc)})
            continue
        rid = str(ref.get("refinement_id", ""))
        status, reason = _verify(ref, sent, knowledge)
        _write_atomic(os.path.join(ack_dir, f"{slug(rid) if not rid else rid}.json"),
                      {"refinement_id": rid, "sha256": sha256(ref), "status": status,
                       "reason": reason, "received_at": now.isoformat()})
        if status != "accepted":
            report[status].append({"refinement_id": rid, "reason": reason})
            continue
        events = [{"kind": "refinement", "refinement_id": rid, "sha256": sha256(ref),
                   "source_message_id": ref["source_message_id"],
                   "validated": bool(ref.get("validation", {}).get("passed")),
                   "addressed": (ref.get("improvement") or {}).get("addressed_blockers", [])}]
        events += [{"kind": "mechanism", "refinement_id": rid, **m}
                   for m in ref.get("mechanisms", []) if m.get("mechanism_id")]
        seed = ref.get("strengthened_opportunity")
        if seed and ref.get("validation", {}).get("passed"):
            seed = dict(seed, lineage=dict(seed.get("lineage") or {}, refinement_id=rid,
                                           parent_message_id=ref["source_message_id"]))
            events.append({"kind": "seed", "refinement_id": rid, "opportunity": seed})
        knowledge._append(events)
        report["accepted"].append({"refinement_id": rid, "seeded": bool(seed)})
    return report


def _verify(ref: dict, sent: dict, knowledge: Knowledge) -> tuple[str, str]:
    rid = ref.get("refinement_id")
    if ref.get("message_type") != REFINEMENT_TYPE or not rid:
        return "rejected", "not a railscout.refinement.v1 message"
    if ref.get("execution_authority") is not False:
        return "rejected", "a refinement may not claim execution authority"
    if rid in knowledge.refinements:
        same = knowledge.refinements[rid]["sha256"] == sha256(ref)
        return ("duplicate", "already consumed") if same else ("rejected", "conflict: same id, new content")
    src = ref.get("source_message_id")
    if src not in sent:
        return "rejected", "source message was never sent by this UAT"
    if ref.get("source_sha256") != sha256(_read_json(sent[src])):
        return "rejected", "source hash does not match the message UAT sent"
    packet = ref.get("strengthened_packet")
    if packet is not None:
        try:
            validate_contract(packet, "opportunity-packet")
        except Exception as exc:                     # the Kernel validator's own error types
            return "rejected", f"strengthened packet is not Kernel-valid: {exc}"
    seed = ref.get("strengthened_opportunity")
    if seed is not None:
        if not isinstance(seed, dict) or not seed.get("name"):
            return "rejected", "strengthened opportunity has no name"
        if len(_domains(seed.get("evidence", []))) < 2 and ref.get("validation", {}).get("passed"):
            return "rejected", "validation claims a pass with fewer than two source domains"
    return "accepted", ""
