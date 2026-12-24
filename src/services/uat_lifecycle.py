"""The venture lifecycle, enforced: one gate at a time, on evidence strong enough.

`spec/uat/v1/venture-lifecycle.json` is the state machine. A mission
(uat_missions.py) is one unit of work inside a gate; a venture is what moves
between gates. A forward move needs all of:

  * an allowed transition: no gate is skipped
  * posture `active`: a held, paused or quarantined venture stays put
  * evidence judged for that venture and that state, still inside its review
    date, at or above the gate's floor (E1 to form an opportunity, E2 for the
    problem, E3 for the buyer, E4 for money, E5 for repeatability)
  * a grade the ledger can support. Anyone can write "E4"; `UATStore` caps the
    claim at what is on record for the venture (see `UATStore._evidence_ceiling`)
  * a verifier who is not the requester and, from gate 2, comes from a
    different model lineage or from outside
  * from `controlled_pilot` on, the founder's approval as a verified Kernel
    decision. That check is not wired here, so WMI refuses these gates.

Nothing here executes, spends or contacts anyone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Callable

from src.services.kernel_contracts import schema_validator
from src.services.uat_refusal import Refusal

SPEC = Path(__file__).resolve().parents[2] / "spec" / "uat" / "v1"
GRADES = ("E0", "E1", "E2", "E3", "E4", "E5")
# Floor to ENTER a state, by its gate. Gates the spec leaves open inherit the one before.
GATE_FLOOR = {0: "E1", 1: "E1", 2: "E2", 3: "E3", 4: "E3", 5: "E4", 6: "E4", 7: "E4",
              8: "E4", 9: "E5", 10: "E5", 11: "E5"}
FOUNDER_GATE = 7                         # controlled_pilot: real customers, data and money


class LifecycleRefusal(Refusal):
    """The venture may not move, and why. Fails closed."""


@lru_cache
def machine() -> dict:
    spec = json.loads((SPEC / "venture-lifecycle.json").read_text(encoding="utf-8"))
    return {"initial": spec["initial_state"], "gate": {s["id"]: s["gate"] for s in spec["states"]},
            "postures": tuple(spec["active_postures"]),
            "forward": {tuple(t) for t in spec["forward_transitions"]}}


@lru_cache
def _ref_validator():
    return schema_validator(json.loads(
        (SPEC / "schemas" / "gate-evidence-ref.schema.json").read_text(encoding="utf-8")))


def _grade(g: str) -> int:
    return GRADES.index(g)


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass
class VentureRecord:
    venture_id: str
    state: str
    posture: str = "active"
    posture_by: str | None = None
    history: list = field(default_factory=list)


class LifecycleLedger:
    execution_authority = False          # hardcoded: a gate passed is not a launch

    def __init__(self, founder_approval: Callable[[str, str, str | None], bool] | None = None) -> None:
        self.ventures: dict[str, VentureRecord] = {}
        self._founder_approval = founder_approval

    def _get(self, venture_id: str) -> VentureRecord:
        if venture_id not in self.ventures:
            raise LifecycleRefusal("out_of_scope", f"unknown venture {venture_id}")
        return self.ventures[venture_id]

    def open(self, venture_id: str, source: str, by: str, at: datetime) -> VentureRecord:
        """Record a signal. A retired venture may be reopened, with its history kept."""
        if not venture_id or not source:
            raise LifecycleRefusal("malformed", "a signal needs a venture id and its source")
        old = self.ventures.get(venture_id)
        if old is not None and old.state != "retired":
            raise LifecycleRefusal("precondition_failed",
                                   f"venture {venture_id} already exists at {old.state}")
        v = VentureRecord(venture_id, machine()["initial"], history=old.history if old else [])
        v.history.append({"event": "reopened" if old else "opened", "source": source, "by": by,
                          "at": at.isoformat()})
        self.ventures[venture_id] = v
        return v

    def request_transition(self, venture_id: str, to_state: str, evidence_refs: list[dict],
                           requester: str, verifier: str, at: datetime, *, ceiling: str,
                           independent: bool, decision_ref: str | None = None) -> VentureRecord:
        v, m = self._get(venture_id), machine()
        if to_state == "retired":
            raise LifecycleRefusal("precondition_failed",
                                   "use retire(): stopping a venture never waits for proof")
        if (v.state, to_state) not in m["forward"]:
            raise LifecycleRefusal("precondition_failed",
                                   f"{v.state} -> {to_state} is not an allowed transition; "
                                   "no gate may be skipped")
        if v.posture != "active":
            raise LifecycleRefusal("venture_not_active", f"{venture_id} is {v.posture}; release that first")
        if not requester or not verifier or requester == verifier:
            raise LifecycleRefusal("self_approval", "the verifier must be someone other than the requester")
        gate = m["gate"][to_state]
        if gate >= 2 and not independent:
            raise LifecycleRefusal("conflict_of_interest_not_resolved",
                                   f"gate {gate} needs a verifier from another model lineage "
                                   "or from outside")
        floor, best = GATE_FLOOR[gate], "E0"
        for ref in evidence_refs:
            error = next(iter(_ref_validator().iter_errors(ref)), None)
            if error is not None:
                raise LifecycleRefusal("malformed", f"invalid gate evidence reference: {error.message}")
            if ref["venture_id"] != venture_id or ref["scope"] != to_state:
                raise LifecycleRefusal("missing_gate_evidence",
                                       f"evidence {ref['packet_id']} was judged for "
                                       f"{ref['venture_id']}/{ref['scope']}, not {venture_id}/{to_state}")
            if _time(ref["review_at"]) <= at:
                raise LifecycleRefusal("missing_gate_evidence",
                                       f"evidence {ref['packet_id']} is past its review date")
            if _grade(ref["evidence_grade"]) > _grade(ceiling):
                raise LifecycleRefusal("missing_gate_evidence",
                                       f"evidence {ref['packet_id']} claims {ref['evidence_grade']} "
                                       f"but the ledger supports at most {ceiling} for {venture_id}")
            best = max(best, ref["evidence_grade"], key=_grade)
        if _grade(best) < _grade(floor):
            raise LifecycleRefusal("missing_gate_evidence",
                                   f"{to_state} (gate {gate}) needs {floor} evidence; best is {best}")
        if gate >= FOUNDER_GATE and not (
                self._founder_approval and self._founder_approval(venture_id, to_state, decision_ref)):
            raise LifecycleRefusal("missing_designated_human_approval_for_R3_or_R4",
                                   f"{to_state} needs the founder's approval as a verified Kernel "
                                   "decision; WMI cannot verify or grant that")
        v.history.append({"event": "transition", "from": v.state, "to": to_state,
                          "evidence": [dict(r) for r in evidence_refs], "requester": requester,
                          "verifier": verifier, "at": at.isoformat()})
        v.state = to_state
        return v

    def set_posture(self, venture_id: str, posture: str, by: str, reason: str,
                    at: datetime) -> VentureRecord:
        v = self._get(venture_id)
        if posture not in machine()["postures"]:
            raise LifecycleRefusal("malformed", f"unknown posture {posture!r}")
        if not by or not reason:
            raise LifecycleRefusal("malformed", "a posture change needs an actor and a reason")
        if posture == "active" and by == v.posture_by:
            raise LifecycleRefusal("self_approval", f"{by} set {v.posture} and cannot release its own hold")
        v.history.append({"event": "posture", "from": v.posture, "to": posture, "by": by,
                          "reason": reason, "at": at.isoformat()})
        v.posture, v.posture_by = posture, None if posture == "active" else by
        return v

    def retire(self, venture_id: str, by: str, reason: str, at: datetime,
               reconciliation_ref: str = "") -> VentureRecord:
        """Kill is not erase: the history stays, and the idea can come back."""
        v = self._get(venture_id)
        if v.state == "retired":
            raise LifecycleRefusal("precondition_failed", f"{venture_id} is already retired")
        if not by or not reason:
            raise LifecycleRefusal("malformed", "retirement needs an actor and a reason")
        if machine()["gate"][v.state] >= FOUNDER_GATE and not reconciliation_ref:
            raise LifecycleRefusal("precondition_failed",
                                   "customers, data and credentials must be reconciled first")
        v.history.append({"event": "transition", "from": v.state, "to": "retired", "by": by,
                          "reason": reason, "reconciliation": reconciliation_ref, "at": at.isoformat()})
        v.state = "retired"
        return v
