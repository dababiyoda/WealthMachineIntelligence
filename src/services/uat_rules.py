"""Rules judged once, at the moment a request is made.

The books (missions, ventures, agents) hold what a state change means, and replay it. The
rules here hold what WMI is willing to accept today. A replay does not judge again: the
ledger keeps what was accepted under the rules of its day, so tightening a rule never
makes an honest ledger unreadable.

A rule is `rule(store, args)`. It raises a `Refusal` or returns nothing.
"""
from __future__ import annotations

from .uat_refusal import Refusal


def known_actor(store, a: dict) -> None:
    """Somebody has to have done it: a registered agent, a roster role or a named outside party.
    The name is asserted, not authenticated; that needs the Kernel."""
    if not a.get("by"):
        raise Refusal("missing_or_expired_identity", "say who this is: 'by' is missing")
    store.known(a["by"], outside=True)


def decider_is_not_the_owner(store, a: dict) -> None:
    if a["by"] == store.mission(a["mission_id"]).owner:
        raise Refusal("self_approval", f"{a['by']} did the work and cannot also decide on it")


def venture_is_active(store, a: dict) -> None:
    venture = store.lifecycle.ventures.get(store.mission(a["mission_id"]).venture_id)
    if venture is not None and venture.posture != "active":
        raise Refusal("venture_not_active", f"{venture.venture_id} is {venture.posture}; release that first")


def effect_was_authorized_and_checked(store, a: dict) -> None:
    """"Confirmed" is a claim about the world. It needs an authorization still waiting for its result,
    what was observed, and an observer other than whoever authorized it."""
    if a["status"] != "confirmed":
        return
    waiting: list[dict] = []
    for h in store.mission(a["mission_id"]).history:
        if h.get("action") == a["action"] and h["event"] == "authorized":
            waiting.append(h)
        elif h.get("action") == a["action"] and h["event"] == "effect" and h["status"] != "unknown" and waiting:
            waiting.pop(0)
    if not waiting:
        raise Refusal("precondition_failed", f"no authorized '{a['action']}' on this mission is waiting for a result")
    if not a.get("postcondition"):
        raise Refusal("missing_gate_evidence", "a confirmed effect needs what was observed afterwards")
    if a["by"] == waiting[0].get("by"):
        raise Refusal("self_approval", f"{a['by']} authorized it; somebody else has to confirm it happened")


RULES = {
    "decide": (known_actor, decider_is_not_the_owner),
    "authorize_effect": (known_actor, venture_is_active),
    "record_effect_result": (known_actor, effect_was_authorized_and_checked),
    "record_collection": (known_actor,),
}
