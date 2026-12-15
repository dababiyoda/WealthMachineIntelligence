"""WealthMachine's receiving leg for decision supersessions (Kernel contract ``decision-supersession``).

When a pilot decision WealthMachine's recommendation rests on is revised, the Kernel sends one signed
``decision.supersede`` message. This module applies it to WealthMachine's own durable inbox (the Kernel-owned
``adapters.supersession_inbox``, pinned through ``uniimente-kernel-boundaries``) and answers with a signed
acknowledgment. It owns three things:

- the **recommendation** for the decision lineage: revised when the verdict changed, otherwise it stands;
- the **investment assumptions** derived from the decision's economics (expected fee revenue, buyer net,
  remaining eligible cases): each revision invalidates the previous set and records the new one;
- the **venture cell** dependents: outreach steps and delivery preparation, cancelled or suspended unless the
  current decision is a go, and even then only held for the founder.

A recommendation is not financial authority and an outreach step is not permission to contact anyone: the
message says so and the inbox refuses one that claims otherwise. ``may_proceed`` is the gate a venture cell
consults before preparing or sending anything; it withholds when the basis is superseded or unknown.
"""
from __future__ import annotations

import json
import os
import sys

from adapters import supersession_inbox as si

OWNER = "wealthmachine"
VENTURE_CELL_KINDS = ("outreach", "delivery_prep")


def assumptions(decision: dict) -> dict:
    e = decision.get("economics") or {}
    go = decision["verdict"] == "PROPOSE"
    return {"expected_fee_revenue_cents": e.get("fee_cents", 0) if go else 0,
            "expected_buyer_net_cents": e.get("buyer_net_cents"),
            "remaining_eligible_cases": e.get("eligible"),
            "cash_collected_cents": e.get("cash_collected_cents", 0)}


def apply(body: dict, inbox: si.SupersessionInbox) -> list:
    lineage, decision = body["lineage"], body["decision"]
    prior = inbox.current(lineage)
    results = []
    for dep in body["dependents"]:
        if dep["kind"] == "recommendation":
            results.append({"id": dep["id"], "kind": "recommendation", "disposition": dep["disposition"],
                            "verdict": decision["verdict"],
                            "revised_from": (body.get("superseded") or {}).get("verdict")})
        elif dep["kind"] in VENTURE_CELL_KINDS:
            results.append({"id": dep["id"], "kind": dep["kind"], "disposition": dep["disposition"],
                            "may_proceed": dep["disposition"] == "stands"})
        else:
            raise si.SupersessionError(f"WealthMachine does not own dependents of kind {dep['kind']!r}")
    invalidated = None
    if prior is not None:
        invalidated = next((r["values"] for r in prior["results"] if r["kind"] == "assumptions"), None)
    results.append({"id": f"assumptions:{lineage}", "kind": "assumptions",
                    "disposition": "revised" if prior is not None else "stands",
                    "values": assumptions(decision), "invalidated": invalidated})
    return results


def open_inbox() -> si.SupersessionInbox:
    return si.SupersessionInbox(os.environ["UNIIMENTE_SUPERSESSION_STATE"], os.environ["UNIIMENTE_CONSTITUTION_HASH"],
                                owner=OWNER, legal_principal=os.environ.get("UNIIMENTE_LEGAL_PRINCIPAL", ""))


def recommendation(inbox: si.SupersessionInbox, lineage: str) -> dict | None:
    current = inbox.current(lineage)
    if current is None:
        return None
    return next(r for r in current["results"] if r["kind"] == "recommendation")


def may_proceed(inbox: si.SupersessionInbox, step_id: str, lineage: str, basis: str) -> tuple[bool, str]:
    """The venture cell's gate: proceed only on a current basis whose disposition lets the step stand."""
    status = inbox.basis_status(lineage, basis)
    if status != "current":
        return False, f"decision basis {status}; withheld until the current decision is known"
    row = inbox.disposition_of(step_id)
    if row is None:
        return False, "no disposition recorded for this step; withheld"
    if row["disposition"] != "stands":
        return False, f"step {row['disposition']}"
    return True, "basis current and the step stands; contact still needs the founder's own approval"


def serve_stdin() -> None:
    """One message in (``{"headers", "body"}`` on stdin), one signed acknowledgment out (stdout)."""
    msg = json.loads(sys.stdin.read())
    inbox = open_inbox()
    try:
        ack = inbox.receive(msg["headers"], msg["body"].encode(), lambda body: apply(body, inbox))
    finally:
        inbox.close()
    print(json.dumps(ack))
