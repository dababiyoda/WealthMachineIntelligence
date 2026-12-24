"""Durable UAT ledger: the control record and swarm ledger, on disk.

Every accepted operation is appended to one JSON-lines event log and
replayed on open, so the record survives restarts and any agent with a
shell (a Claude agent, a script behind a Grok bot, a person) can use the
same truth:

    python -m src.services.uat_store --db runs/uat/ledger.jsonl <op> '<json>'

A refused operation is never written here: it is applied to the in-memory
record first and persisted only if it succeeds. It is recorded beside the
ledger, with who asked and why not (uat_refusal.py). `journal.py` does the
writing, so concurrent writers serialize instead of interleaving. Read-only
ops are not logged.

Each event also says who asked, for which venture, in which run, and which
earlier event it follows from. Those names are asserted, not authenticated.

Nothing here sends, spends, signs or publishes: execution_authority is
False in every result.

`kernel_records` reads the ledger back as Kernel DecisionRecords and
OutcomeRecords. They are computed from the events, never stored beside them,
so there is one truth and nothing to keep in step.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime
from typing import Callable

from adapters.contract_validation import strict_json

from .journal import CLOCK_SKEW, Journal, utc_now
from .journal import chain_hash as _event_hash  # noqa: F401  (the tests forge events with it)
from .journal import parse_time as _dt
from .kernel_contracts import collection_outcome, decision_record
from .uat_lifecycle import GRADES, LifecycleLedger, LifecycleRefusal
from .uat_missions import DECISIONS, ROSTER, ControlRecord, Mission, MissionRefusal
from .uat_policy import ACTION_CLASS
from .uat_refusal import Denials, Refusal, actor_in
from .uat_rules import RULES
from .uat_stops import Stops
from .uat_swarm import Agent, SwarmLedger, WorkAcceptance

REQUEST_VERSION = 1


def _open_mission(s: UATStore, a: dict) -> Mission:
    if a.get("grant"):
        raise MissionRefusal("missing_capability", "WMI cannot mint authority: grants arrive through the "
                             "Kernel ConsequenceGate, which is not wired here. Open the mission without a grant.")
    return s.record.open(**a)


def _lifecycle_transition(s: UATStore, a: dict):
    who, verifier = s.known(a["requester"]), s.known(a["verifier"], outside=True)
    return s.lifecycle.request_transition(
        a["venture_id"], a["to_state"], a["evidence_refs"], who, verifier, _dt(a["at"]),
        ceiling=s._evidence_ceiling(a["venture_id"]), independent=s._independent(who, verifier),
        decision_ref=a.get("decision_ref"))


@dataclass(frozen=True)
class Op:
    """One thing the ledger can be asked to record."""

    run: Callable                        # (store, args) -> result: what it means, now and on replay
    needs: tuple | None = None           # arguments it cannot do without; None: it checks them itself
    may: tuple = ()                      # arguments it also understands; any other is refused
    clock: str = ""                      # the argument the ledger's clock fills in
    while_stopped: Callable = lambda a: False    # it only narrows, or records what already happened


# The ledger's clock sets the time of whatever is judged against, or records, a moment. The event keeps
# it so a replay agrees: a caller who could name the time could bring expired evidence back to life.
WRITE_OPS = {
    "register_agent": Op(lambda s, a: s.swarm.register(Agent(**a)), ("agent_id", "slot", "lineage"), ("principal",)),
    "open_mission": Op(_open_mission),
    "transition": Op(lambda s, a: s.record.transition(a["mission_id"], a["state"], by=a["by"], reason=a.get("reason", "")),
                     ("mission_id", "state", "by"), ("reason",),
                     while_stopped=lambda a: a["state"] in ("BLOCKED", "INCIDENT")),
    "claim": Op(lambda s, a: s.record.claim(a["mission_id"], a["bot"], a["artifact_version"]),
                ("mission_id", "bot", "artifact_version")),
    "save_artifact": Op(lambda s, a: s.record.save_artifact(a["mission_id"], a["bot"], a["artifact_ref"]),
                        ("mission_id", "bot", "artifact_ref")),
    "handoff": Op(lambda s, a: s.record.handoff(a)),
    "respond_handoff": Op(lambda s, a: s.record.respond_handoff(a["mission_id"], a["bot"], a["accept"], a.get("reason", "")),
                          ("mission_id", "bot", "accept"), ("reason",)),
    "review": Op(lambda s, a: s.record.review(a["mission_id"], a["reviewer"], claims=a.get("claims", []),
                                              criteria_met=a["criteria_met"], repair=a.get("repair", "")),
                 ("mission_id", "reviewer", "criteria_met"), ("claims", "repair")),
    "decide": Op(lambda s, a: s.record.decide(a["mission_id"], a["verb"], a["by"], a["rationale"]),
                 ("mission_id", "verb", "by", "rationale")),
    "authorize_effect": Op(lambda s, a: s.record.authorize_effect(
        a["mission_id"], a["action"], amount_usd=a.get("amount_usd", 0), now=_dt(a["now"]), by=a.get("by", "")),
        ("mission_id", "action"), ("by", "amount_usd"), clock="now"),
    "record_effect_result": Op(lambda s, a: s.record.record_effect_result(
        a["mission_id"], a["action"], a["status"], by=a.get("by", ""), postcondition=a.get("postcondition", "")),
        ("mission_id", "action", "status"), ("by", "postcondition"), while_stopped=lambda a: True),
    "record_collection": Op(lambda s, a: s.record.record_collection(
        a["mission_id"], a["amount_usd"], a.get("evidence_ref", ""), synthetic=bool(a["synthetic"])),
        ("mission_id", "amount_usd", "synthetic"), ("by", "evidence_ref"), while_stopped=lambda a: True),
    "record_outcome": Op(lambda s, a: s.swarm.record(WorkAcceptance(**{**a, "at": _dt(a["at"])})),
                         ("agent_id", "mission_id", "stage", "accepted", "grade", "reviewer_id"),
                         ("synthetic", "cost_usd", "founder_minutes"), clock="at"),
    "open_venture": Op(lambda s, a: s.lifecycle.open(a["venture_id"], a["source"], s.known(a["by"]), _dt(a["at"])),
                       ("venture_id", "source", "by"), clock="at"),
    "lifecycle_transition": Op(_lifecycle_transition,
                               ("venture_id", "to_state", "evidence_refs", "requester", "verifier"),
                               ("decision_ref",), clock="at"),
    "set_posture": Op(lambda s, a: s.lifecycle.set_posture(a["venture_id"], a["posture"], s.known(a["by"], outside=True),
                                                           a["reason"], _dt(a["at"])),
                      ("venture_id", "posture", "by", "reason"), clock="at",
                      while_stopped=lambda a: a["posture"] != "active"),
    "retire_venture": Op(lambda s, a: s.lifecycle.retire(a["venture_id"], s.known(a["by"]), a["reason"], _dt(a["at"]),
                                                         a.get("reconciliation_ref", "")),
                         ("venture_id", "by", "reason"), ("reconciliation_ref",), clock="at", while_stopped=lambda a: True),
}
READ_OPS = ("status", "route", "tier", "slot_review", "contribution_plan", "kernel_records", "denials", "stops")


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
        self.now = clock or utc_now
        self.stops = Stops(os.path.join(os.path.dirname(os.path.abspath(path)), "stops"))
        self.correlation = ""                # the run these requests belong to
        self._refused: Denials | None = None
        self._open()

    def _open(self) -> None:
        self.record = ControlRecord()
        self.swarm = SwarmLedger()
        self.lifecycle = LifecycleLedger()   # no Kernel approval check wired: gates >= 7 refuse
        self._applied = 0
        self._latest: dict[str, int] = {}    # mission or venture -> the newest event about it
        self._journal = Journal(self.path, self._apply, self.now)

    @property
    def head(self) -> str:
        return self._journal.head

    def _apply(self, op: str, a: dict):
        result = WRITE_OPS[op].run(self, a)
        self._latest[self._target(a)] = self._applied
        self._applied += 1
        return result

    # -- what the ledger itself can vouch for ------------------------------------
    def known(self, actor: str, outside: bool = False) -> str:
        if actor in ROSTER or actor in self.swarm.agents or (
                outside and isinstance(actor, str) and actor.removeprefix("external:") not in ("", actor)):
            return actor
        raise LifecycleRefusal("missing_or_expired_identity", f"{actor!r} is not a registered agent or roster role")

    def mission(self, mission_id: str) -> Mission:
        return self.record._get(mission_id)

    @staticmethod
    def _target(a: dict) -> str:
        return str(a.get("mission_id") or a.get("venture_id") or a.get("agent_id") or "")

    def _venture_of(self, a: dict) -> str:
        m = self.record.missions.get(a.get("mission_id"))
        return str(a.get("venture_id") or (m.venture_id if m else ""))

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
        for event in self._journal.events():
            a = event["args"]
            if event["op"] == "review":
                evidence[a["mission_id"]] = [e for c in a.get("claims", []) for e in c.get("evidence", [])]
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
        if op == "denials":
            return self._denials().recent
        if op == "stops":
            return self.stops.report()
        if op == "route":
            return self.swarm.route(a["mission_id"], a["stage"], a["slot"], now, a.get("active"))
        if op == "tier":
            return self.swarm.tier(a["agent_id"], a["stage"], now)
        if op == "slot_review":
            return self.swarm.slot_review(now)
        if op == "contribution_plan":
            return self.swarm.contribution_plan(a["mission_id"], float(a["distributable_usd"]))
        raise ValueError(f"unknown read op {op!r}")

    # -- what is judged before it is applied -----------------------------------------
    def _judge(self, op: str, a: dict, moment: datetime) -> dict:
        """Complete the request, or refuse it. Runs once, now; a replay does not judge again."""
        kind = WRITE_OPS[op]
        if kind.needs is not None:
            missing = [k for k in kind.needs if k not in a]
            extra = sorted(set(a) - {*kind.needs, *kind.may, kind.clock})
            if missing or extra:
                raise Refusal("malformed", f"{op}: missing {missing}, not understood {extra}")
        if not kind.while_stopped(a):
            who = actor_in(a)
            role = self.swarm.agents[who].slot if who in self.swarm.agents else who
            action = ACTION_CLASS.get(a.get("action")) if op == "authorize_effect" else None
            self.stops.check(venture=self._venture_of(a), agents=(who, role),
                             spends=action == "financial" or bool(op == "authorize_effect" and a.get("amount_usd")),
                             publishes=action == "external_contact")
        if kind.clock:
            given = a.get(kind.clock)
            if given is not None and abs(_dt(given) - moment) > CLOCK_SKEW:
                raise MissionRefusal("malformed",
                                     f"the ledger keeps the time: {kind.clock}={given} is not now; leave it out")
            a = {**a, kind.clock: moment.isoformat()}
        for rule in RULES.get(op, ()):
            rule(self, a)
        return a

    def _envelope(self, a: dict) -> dict:
        """Who asked, about what, and what it follows from. Asserted by the caller, not authenticated."""
        before = self._latest.get(self._target(a))
        return {"actor": {"id": actor_in(a), "identity": "asserted"}, "venture": self._venture_of(a) or None,
                "correlation_id": self.correlation or None, "request_version": REQUEST_VERSION,
                "causation_id": None if before is None else self._journal.hashes[before]}

    def _denials(self) -> Denials:
        if self._refused is None:
            self._refused = Denials(self.path + ".denials.jsonl", self.now)
        return self._refused

    # -- public ---------------------------------------------------------------
    def execute(self, op: str, args: dict) -> dict:
        if op in READ_OPS:
            return {"ok": True, "result": _plain(self._read(op, args)), "execution_authority": False}
        try:
            return {"ok": True, "result": self._write(op, args), "execution_authority": False}
        except Refusal as exc:
            try:
                asked = self._denials().record(exc, op, args, self.head, self._target(args))
                exc.unrecorded = ""
            except (OSError, RuntimeError, ValueError) as problem:      # it stands all the same
                asked, exc.unrecorded = 1, f"this refusal could not be recorded: {problem}"
            exc.asked = asked                # more than once, with the ledger unchanged: stop asking
            raise

    def _write(self, op: str, args: dict):
        if op not in WRITE_OPS:
            raise Refusal("malformed", f"unknown op {op!r}; write ops {tuple(WRITE_OPS)}, read ops {READ_OPS}")
        try:
            args = json.loads(json.dumps(_plain(args), allow_nan=False))    # judged as it will be stored
            return _plain(self._journal.write(op, args, lambda a, now: self._judge(op, a, now), self._envelope))
        except Refusal:
            raise
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            if not self._journal.lost:
                self._open()                 # whatever a half-understood request changed is forgotten
            raise Refusal("malformed", f"{op}: {type(exc).__name__}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="uat_store", description=__doc__.splitlines()[0])
    p.add_argument("--db", default="runs/uat/ledger.jsonl")
    p.add_argument("op", choices=(*WRITE_OPS, *READ_OPS))
    p.add_argument("args", nargs="?", default="{}", help="JSON object of arguments")
    ns = p.parse_args(argv)
    try:
        out = UATStore(ns.db).execute(ns.op, strict_json(ns.args))
    except Refusal as exc:
        print(json.dumps(exc.answer()))
        return 1
    except (ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "refused": str(exc), "execution_authority": False}))
        return 1
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
