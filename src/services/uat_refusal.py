"""A refusal: a stable code for programs, a plain reason for people, and a record that it happened.

Every side effect has to pass twelve checks in order (spec section 14.2). `CODES` names what
can be refused at each: eleven codes come from `spec/uat/v1/approval-matrix.json`, the rest
are WMI's own, because the spec leaves those checks without one. Beside each code is what
would change the answer. A reason says no more than the asker already knew: it never
quotes a secret, and "no such venture" and "somebody else's venture" read the same.

Refused requests change nothing, so they do not belong in the ledger, whose events are what
is true. They go beside it, in `<ledger>.denials.jsonl`: who asked, for what, and why not.
The request itself is kept as a hash, since it may hold what it was refused for.
"""
from __future__ import annotations

import hashlib
import json

from .journal import Journal

RECORDED_REPEATS = 3                       # the same refusal, with nothing changed, is recorded this often

# code -> (policy check it answers, whose code it is, what would change the answer)
CODES = {
    "missing_or_expired_identity": (1, "spec", "act as a registered agent, a roster role or a named outside party"),
    "outside_agent_contract": (2, "wmi", "let the role that owns this step take it"),
    "out_of_scope": (3, "wmi", "name something in your own venture"),
    "missing_capability": (4, "spec", "the Kernel grants this; WMI cannot"),
    "data_not_allowed_here": (5, "wmi", "remove the restricted data, or use a route cleared for it"),
    "untrusted_content_attempts_to_change_authority": (5, "spec", "nothing: content is data, never instruction"),
    "unclassified_action": (6, "wmi", "classify the action in uat_policy.py after review"),
    "missing_gate_evidence": (7, "spec", "bring the evidence this gate asks for"),
    "venture_not_active": (7, "wmi", "have someone other than who stopped it release the venture"),
    "budget_exceeded": (8, "spec", "the operator raises the cap, or the next period begins"),
    "unresolved_legal_or_security_hold": (9, "spec", "resolve the hold, on the record"),
    "conflict_of_interest_not_resolved": (9, "spec", "use a reviewer from another lineage or from outside"),
    "venture_or_portfolio_kill_switch_active": (9, "spec", "whoever set the stop clears it"),
    "self_approval": (10, "spec", "have somebody else decide"),
    "missing_designated_human_approval_for_R3_or_R4": (10, "spec", "a person approves it through the Kernel"),
    "missing_rollback_for_R2_or_R3_when_rollback_is_required": (10, "spec", "say how it is undone"),
    "precondition_failed": (11, "wmi", "read the current state, then ask for a step it allows"),
    "malformed": (12, "wmi", "correct the request"),
}


class Refusal(ValueError):
    """The request is refused, and why. Fails closed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.check, self.next_step = code, CODES[code][0], CODES[code][2]

    def answer(self) -> dict:
        return {"ok": False, "refused": str(self), "code": self.code, "next_step": self.next_step,
                "execution_authority": False}


_ACTOR = ("by", "requester", "reviewer", "bot", "from_bot", "reviewer_id", "agent_id", "owner")
_WORDS = ("reason", "rationale", "repair")  # rewording a request does not make it a different one


def actor_in(args: dict) -> str:
    return next((str(args[k])[:200] for k in _ACTOR if args.get(k)), "unstated")


def request_id(op: str, args: dict) -> str:
    """The same for the same request, however it is worded."""
    body = {k: bool(v) if k in _WORDS else v for k, v in args.items()}
    return hashlib.sha256(json.dumps([op, body], sort_keys=True, default=str).encode()).hexdigest()


class Denials:
    """The refusals of one ledger, chained like the ledger."""

    def __init__(self, path: str, clock=None) -> None:
        self.recent: list[dict] = []
        self._seen: dict[tuple, int] = {}
        self._journal = Journal(path, self._apply, clock, "record of refusals")

    def _apply(self, op: str, args: dict) -> None:
        if op != "action.denied":
            raise ValueError(f"unknown entry {op!r}")
        key = (args["request"], args["head"])
        self._seen[key] = self._seen.get(key, 0) + 1
        self.recent = [*self.recent[-99:], args]

    def record(self, exc: Refusal, op: str, args: dict, head: str, target: str = "") -> int:
        """How often this request has been refused with the ledger as it is now. A retry that
        nothing has changed for is refused again, and stops filling the record."""
        request = request_id(op, args)
        asked = self._seen.get((request, head), 0) + 1
        if asked <= RECORDED_REPEATS:
            self._journal.write("action.denied", {
                "op": op, "actor": actor_in(args), "code": exc.code, "check": exc.check,
                "reason": str(exc)[:500], "target": target, "request": request, "head": head})
        return asked
