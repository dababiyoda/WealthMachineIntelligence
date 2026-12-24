"""Durable UAT ledger: the control record and swarm ledger, on disk.

Every accepted operation is appended to one JSON-lines event log and
replayed on open, so the record survives restarts and any agent with a
shell (a Claude agent, a script behind a Grok bot, a person) can use the
same truth:

    python -m src.services.uat_store --db runs/uat/ledger.jsonl <op> '<json>'

Refused operations are never written: an operation is applied to the
in-memory record first and persisted only if it succeeds. Appends hold an
exclusive file lock and fsync, so concurrent writers serialize instead of
interleaving. Read-only ops are not logged.

Nothing here sends, spends, signs or publishes: execution_authority is
False in every result.

`kernel_records` reads the ledger back as Kernel DecisionRecords and
OutcomeRecords. They are computed from the events, never stored beside them,
so there is one truth and nothing to keep in step.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from dataclasses import asdict, is_dataclass
from datetime import datetime, timedelta, timezone

from .journal import GENESIS, append_lines, cut_unfinished_line
from .journal import chain_hash as _event_hash
from .kernel_contracts import collection_outcome, decision_record
from .uat_lifecycle import GRADES, LifecycleLedger, LifecycleRefusal
from .uat_missions import DECISIONS, ROSTER, ControlRecord, MissionRefusal
from .uat_swarm import Agent, SwarmLedger, SwarmRefusal, WorkAcceptance

WRITE_OPS = ("register_agent", "open_mission", "transition", "claim", "save_artifact",
             "handoff", "respond_handoff", "review", "decide", "authorize_effect",
             "record_effect_result", "record_collection", "record_outcome",
             "open_venture", "lifecycle_transition", "set_posture", "retire_venture")
READ_OPS = ("status", "route", "tier", "slot_review", "contribution_plan", "kernel_records")
# Judged against, or recording, a moment. The ledger's clock sets it, and the event keeps it so a
# replay agrees: a caller who could name the time could bring expired evidence back to life.
_CLOCKED = {"open_venture": "at", "lifecycle_transition": "at", "set_posture": "at",
            "retire_venture": "at", "record_outcome": "at", "authorize_effect": "now"}
CLOCK_SKEW = timedelta(minutes=5)
REFUSALS = (MissionRefusal, SwarmRefusal, LifecycleRefusal)


def _dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _plain(obj):
    if is_dataclass(obj):
        return {k: _plain(v) for k, v in asdict(obj).items()}
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_plain(v) for v in obj]
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


class UATStore:
    def __init__(self, path: str, clock=None) -> None:
        self.path = path
        self.now = clock or (lambda: datetime.now(timezone.utc))
        self.record = ControlRecord()
        self.swarm = SwarmLedger()
        self.lifecycle = LifecycleLedger()   # no Kernel approval check wired: gates >= 7 refuse
        self.head = GENESIS
        self._replaying = True
        self._offset = 0
        self._last_at = None                 # when the newest event was written
        self._lost = ""                      # why this store may no longer write
        if os.path.exists(path):
            with open(path, "rb") as fh:
                raw = fh.read()
                # An unfinished last line was never acknowledged: a crash, or a writer still at it.
                self._offset = raw.rfind(b"\n") + 1
                for n, line in enumerate(raw[:self._offset].decode("utf-8").splitlines(), 1):
                    if line.strip():
                        event = json.loads(line)
                        if event.get("prev_hash") != self.head or event.get("hash") != _event_hash(event):
                            raise RuntimeError(f"ledger corrupt at line {n}: hash chain broken "
                                               "(edited, reordered or deleted event)")
                        self._keep_time(event, f"ledger corrupt at line {n}")
                        self.head = event["hash"]
                        try:
                            self._apply(event["op"], event["args"])
                        except REFUSALS as exc:
                            raise RuntimeError(f"ledger corrupt at line {n}: {exc}") from exc
        self._replaying = False

    def _catch_up(self) -> None:
        """Apply, after verifying, any events appended since this store last read the file.

        The caller holds the write lock, so an unfinished last line has no living writer:
        it is set aside in `<ledger>.torn` and cut off."""
        size = os.path.getsize(self.path) if os.path.exists(self.path) else 0
        if size < self._offset:
            raise RuntimeError("ledger is shorter than when it was read: events were removed")
        if size == self._offset:
            return
        cut_unfinished_line(self.path, self._offset)
        with open(self.path, "rb") as fh:
            fh.seek(self._offset)
            tail = fh.read()
        for line in tail.decode("utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("prev_hash") != self.head or event.get("hash") != _event_hash(event):
                raise RuntimeError("ledger hash chain broken by a concurrent writer; reopen the store")
            self._keep_time(event, "ledger written out of order")
            self._apply(event["op"], event["args"])
            self.head = event["hash"]
        self._offset += len(tail)

    # -- time -----------------------------------------------------------------
    def _keep_time(self, event: dict, problem: str) -> None:
        """Events are written in order. One dated well before its predecessor was held back,
        forged, or stamped by a broken clock."""
        at = _dt(event["at"])
        if self._last_at and at < self._last_at - CLOCK_SKEW:
            raise RuntimeError(f"{problem}: time runs backwards, {event['at']} after "
                               f"{self._last_at.isoformat()}")
        self._last_at = max(at, self._last_at or at)

    def _stamped(self, op: str, args: dict, moment: datetime) -> dict:
        key = _CLOCKED.get(op)
        if key is None:
            return args
        given = args.get(key)
        if given is not None and abs(_dt(given) - moment) > CLOCK_SKEW:
            raise MissionRefusal(f"the ledger keeps the time: {key}={given} is not now; leave it out")
        return dict(args, **{key: moment.isoformat()})

    # -- dispatch -------------------------------------------------------------
    def _apply(self, op: str, a: dict):
        r, s = self.record, self.swarm
        if op == "register_agent":
            return s.register(Agent(**a))
        if op == "open_mission":
            if a.get("grant"):
                raise MissionRefusal("WMI cannot mint authority: grants arrive through the Kernel "
                                     "ConsequenceGate, which is not wired here. Open the mission "
                                     "without a grant.")
            return r.open(**a)
        if op == "transition":
            return r.transition(a["mission_id"], a["state"], by=a["by"], reason=a.get("reason", ""))
        if op == "claim":
            return r.claim(a["mission_id"], a["bot"], a["artifact_version"])
        if op == "save_artifact":
            return r.save_artifact(a["mission_id"], a["bot"], a["artifact_ref"])
        if op == "handoff":
            return r.handoff(a)
        if op == "respond_handoff":
            return r.respond_handoff(a["mission_id"], a["bot"], a["accept"], a.get("reason", ""))
        if op == "review":
            return r.review(a["mission_id"], a["reviewer"], claims=a.get("claims", []),
                            criteria_met=a["criteria_met"], repair=a.get("repair", ""))
        if op == "decide":
            return r.decide(a["mission_id"], a["verb"], a["by"], a["rationale"])
        if op == "authorize_effect":
            return r.authorize_effect(a["mission_id"], a["action"],
                                      amount_usd=float(a.get("amount_usd", 0)), now=_dt(a["now"]))
        if op == "record_effect_result":
            return r.record_effect_result(a["mission_id"], a["action"], a["status"])
        if op == "record_collection":
            return r.record_collection(a["mission_id"], float(a["amount_usd"]),
                                       a.get("evidence_ref", ""), synthetic=bool(a["synthetic"]))
        if op == "record_outcome":
            a = dict(a, at=_dt(a["at"]))
            return s.record(WorkAcceptance(**a))
        if op == "open_venture":
            return self.lifecycle.open(a["venture_id"], a["source"], self._known(a["by"]), _dt(a["at"]))
        if op == "lifecycle_transition":
            who, verifier = self._known(a["requester"]), self._known(a["verifier"], outside=True)
            return self.lifecycle.request_transition(
                a["venture_id"], a["to_state"], a["evidence_refs"], who, verifier, _dt(a["at"]),
                ceiling=self._evidence_ceiling(a["venture_id"]),
                independent=self._independent(who, verifier), decision_ref=a.get("decision_ref"))
        if op == "set_posture":
            return self.lifecycle.set_posture(a["venture_id"], a["posture"],
                                              self._known(a["by"], outside=True),
                                              a["reason"], _dt(a["at"]))
        if op == "retire_venture":
            return self.lifecycle.retire(a["venture_id"], self._known(a["by"]), a["reason"],
                                         _dt(a["at"]), a.get("reconciliation_ref", ""))
        raise ValueError(f"unknown write op {op!r}")

    # -- what the ledger itself can vouch for ------------------------------------
    def _known(self, actor: str, outside: bool = False) -> str:
        if actor in ROSTER or actor in self.swarm.agents or (outside and actor.startswith("external:")):
            return actor
        raise LifecycleRefusal(f"{actor!r} is not a registered agent or roster role")

    def _independent(self, requester: str, verifier: str) -> bool:
        if verifier.startswith("external:"):
            return True
        a, b = self.swarm.agents.get(requester), self.swarm.agents.get(verifier)
        return a is not None and b is not None and a.lineage != b.lineage

    def _evidence_ceiling(self, venture_id: str) -> str:
        """The strongest grade the ledger supports for a venture: E5 needs two separately
        evidenced real collections, E4 one, E3 work accepted by an outside party. Below
        that a claim rests on its verifier. Synthetic work supports nothing."""
        ids = {m.mission_id for m in self.record.missions.values()
               if m.venture_id == venture_id and not m.synthetic}
        paid = {c["evidence_ref"] for c in self.record.collections
                if c["mission_id"] in ids and not c["synthetic"]}
        if paid:
            return GRADES[5] if len(paid) > 1 else GRADES[4]
        if any(o.mission_id in ids and o.accepted and self.swarm.effective_grade(o) == "external"
               for o in self.swarm.outcomes):
            return GRADES[3]
        return GRADES[2]

    def _kernel_records(self) -> dict:
        decisions, outcomes, evidence = [], [], {}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as fh:
                for event in (json.loads(line) for line in fh if line.strip()):
                    a = event["args"]
                    if event["op"] == "review":
                        evidence[a["mission_id"]] = [e for c in a.get("claims", [])
                                                     for e in c.get("evidence", [])]
                    elif event["op"] == "decide":
                        decisions.append(decision_record(
                            event, outcome=self.record.missions[a["mission_id"]].bounded_outcome,
                            options=DECISIONS, evidence=evidence.get(a["mission_id"], [])))
                    elif event["op"] == "record_collection" and not a["synthetic"]:
                        outcomes.append(collection_outcome(event))
        return {"decisions": decisions, "outcomes": outcomes}

    def _read(self, op: str, a: dict):
        now = _dt(a["now"]) if a.get("now") else self.now()
        if op == "status":
            return {"missions": {m.mission_id: {"state": m.state, "owner": m.owner,
                                                "decision": m.decision, "synthetic": m.synthetic}
                                 for m in self.record.missions.values()},
                    "ventures": {v.venture_id: {"state": v.state, "posture": v.posture}
                                 for v in self.lifecycle.ventures.values()},
                    "agents": sorted(self.swarm.agents), **self.record.totals()}
        if op == "kernel_records":
            return self._kernel_records()
        if op == "route":
            return self.swarm.route(a["mission_id"], a["stage"], a["slot"], now, a.get("active"))
        if op == "tier":
            return self.swarm.tier(a["agent_id"], a["stage"], now)
        if op == "slot_review":
            return self.swarm.slot_review(now)
        if op == "contribution_plan":
            return self.swarm.contribution_plan(a["mission_id"], float(a["distributable_usd"]))
        raise ValueError(f"unknown read op {op!r}")

    # -- public ---------------------------------------------------------------
    def execute(self, op: str, args: dict) -> dict:
        if op in READ_OPS:
            return {"ok": True, "result": _plain(self._read(op, args)), "execution_authority": False}
        if op not in WRITE_OPS:
            raise ValueError(f"unknown op {op!r}; write ops {WRITE_OPS}, read ops {READ_OPS}")
        if os.getenv("UAT_SWARM_PAUSED", "").strip() not in ("", "0", "false"):
            raise MissionRefusal("UAT_SWARM_PAUSED is set; the ledger accepts no writes")
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "ab", buffering=0) as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                if self._lost:
                    raise RuntimeError(f"an earlier write failed ({self._lost}); reopen the store")
                self._catch_up()                     # another writer may have appended
                moment = self.now()
                self._keep_time({"at": moment.isoformat()}, "this machine's clock is behind the ledger")
                args = self._stamped(op, args, moment)
                result = self._apply(op, args)       # refuses before anything is written
                event = {"op": op, "args": _plain(args), "at": moment.isoformat(),
                         "prev_hash": self.head}
                event["hash"] = _event_hash(event)
                try:
                    append_lines(fh, [json.dumps(event, sort_keys=True)])
                except OSError as exc:
                    # Memory now holds an operation the file may not. Only a replay can tell.
                    self._lost = str(exc)
                    raise
                self.head = event["hash"]
                self._offset = os.fstat(fh.fileno()).st_size
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        return {"ok": True, "result": _plain(result), "execution_authority": False}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="uat_store", description=__doc__.splitlines()[0])
    p.add_argument("--db", default="runs/uat/ledger.jsonl")
    p.add_argument("op", choices=WRITE_OPS + READ_OPS)
    p.add_argument("args", nargs="?", default="{}", help="JSON object of arguments")
    ns = p.parse_args(argv)
    try:
        out = UATStore(ns.db).execute(ns.op, json.loads(ns.args))
    except (ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "refused": str(exc), "execution_authority": False}))
        return 1
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
