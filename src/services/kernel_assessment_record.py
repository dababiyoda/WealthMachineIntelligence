"""WealthMachine's own record of an assessment the Kernel asked for (UNIIMENTE acceptance E.G5).

GREG runs ``OpportunityIntakeService.evaluate_packet`` in WealthMachine's interpreter on the ``venture.assess``
path and keeps its own receipt. Until now WealthMachine kept nothing on that path, so the Kernel's receipt was
the only account of what the engine did. ``assess_for_kernel`` is the receiving interface: it claims the
operation in WealthMachine's durable bridge state (the Kernel-owned ``events.bridge_state.BridgeState``, the same
store the HTTP route and the organ exchange use, ``owner='wealthmachine'``), runs the assessment, and completes
the claim with a record a separate observer can reconcile with the Kernel receipt:

* the Kernel mission, the requested operation, the decision the Kernel cites (``authority_ref``), the Gate grant
  (which is also the attempt identity: one single-action grant per dispatch) and the exact effect it authorized;
* the organ and workload identity;
* the packet and assessment digests (``provenance.ledger.sha256_json``), the decision and score;
* the evidence the engine actually considered (only the first five items feed it) and what it left out;
* the limitations of this assessment, stated from the code: it is a recommendation, not proof of demand.

Organ-local governance narrows, never enlarges: WealthMachine performs only a recommendation, so a request for
any other operation or effect is refused and the refusal is recorded. The Kernel references are recorded, never
trusted; a field that claims authority is refused. A repeated request for the same grant returns the retained
record instead of running the engine twice; a claim left running by a crash stays ``reconciliation_required``
and is never retried blindly.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Mapping, Optional

from events.bridge_state import BridgeState, OperationConflict
from provenance.ledger import sha256_json

from src.services.opportunity_intake import _MAX_SIGNALS, OpportunityIntakeService

RECORD_SCHEMA = "wealthmachine.kernel-assessment-record/1"
OPERATION = "venture.assess"
EFFECT = "recommendation_only"
ORGAN = "wealthmachine"
WORKLOAD = "spiffe://uniimente.internal/organ/wealthmachine"
REQUIRED = ("mission_id", "grant_id", "requested_operation", "authorized_effect")
OPTIONAL = ("authority_ref", "capability", "consequence_class", "target", "action_id")
AUTHORITY_FIELDS = frozenset({"authorize", "authorized", "authorization", "execution_authority"})
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@+=-]{0,255}")

LIMITATIONS = (
    "an assessment is a recommendation that requires human approval; it executes nothing",
    "a verified assessment is not proof of demand: no buyer, payment or validation step was performed",
    "the engine's market inputs (demand index, growth rate, competition index) are derived from the packet's "
    "urgency and fixed constants, not from observed market data",
    f"only the first {_MAX_SIGNALS} evidence items feed the engine; the assertions in them are not verified here",
)


class KernelRequestRefused(ValueError):
    """WealthMachine said no. The refusal is in its durable state before this is raised."""


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _correlation(raw: Any) -> Dict[str, str]:
    """The Kernel's references, checked as data. Raises KernelRequestRefused with the reason."""
    if not isinstance(raw, Mapping):
        raise KernelRequestRefused("the Kernel request carries no correlation")
    claimed = sorted(AUTHORITY_FIELDS & set(raw))
    if claimed:
        raise KernelRequestRefused(f"the request claims authority ({', '.join(claimed)}); only the Kernel grant "
                                   f"authorizes, and it is referenced, not carried")
    unknown = sorted(set(raw) - set(REQUIRED) - set(OPTIONAL))
    if unknown:
        raise KernelRequestRefused(f"unknown correlation fields: {unknown}")
    out = {}
    for key in REQUIRED + OPTIONAL:
        if key not in raw:
            if key in REQUIRED:
                raise KernelRequestRefused(f"the correlation lacks {key}")
            continue
        value = raw[key]
        if not (isinstance(value, str) and _REFERENCE.fullmatch(value)):
            raise KernelRequestRefused(f"the correlation field {key} is not a well-formed reference")
        out[key] = value
    return out


def _narrow(corr: Dict[str, str]) -> Optional[str]:
    """Why WealthMachine refuses what the Kernel asked, or None. It performs one thing: a recommendation."""
    if corr["requested_operation"] != OPERATION:
        return f"WealthMachine performs {OPERATION} only, not {corr['requested_operation']}"
    if corr["authorized_effect"] != EFFECT:
        return (f"WealthMachine's effect is {EFFECT}; it will not act under an authorization for "
                f"{corr['authorized_effect']}")
    return None


def _evidence(packet: Mapping[str, Any]) -> Dict[str, Any]:
    items = packet.get("evidence") if isinstance(packet, Mapping) else None
    items = items if isinstance(items, list) else []
    used = items[:_MAX_SIGNALS]
    return {"considered": [{"index": i, "sha256": _digest(json.dumps(item, sort_keys=True, default=str))}
                           for i, item in enumerate(used)],
            "considered_count": len(used), "not_considered_count": len(items) - len(used),
            "assertions_verified": False}


def _base(corr: Dict[str, str], packet: Any) -> Dict[str, Any]:
    return {"schema": RECORD_SCHEMA, "organ": ORGAN, "workload": WORKLOAD,
            "mission_id": corr["mission_id"], "requested_operation": corr["requested_operation"],
            "decision_basis": corr.get("authority_ref", ""), "grant_id": corr["grant_id"],
            "attempt_id": corr["grant_id"], "action_id": corr.get("action_id", ""),
            "authorized_effect": {"effect": corr["authorized_effect"], "capability": corr.get("capability", ""),
                                  "consequence_class": corr.get("consequence_class", ""),
                                  "target": corr.get("target", "")},
            "packet_id": packet.get("id") if isinstance(packet, Mapping) else None,
            "packet_digest": sha256_json(packet), "authority_created": False}


def assess_for_kernel(packet: Any, correlation: Any, *, state_path: str, constitution_hash: str,
                      legal_principal: str, service: Optional[OpportunityIntakeService] = None) -> Dict[str, Any]:
    """Assess ``packet`` for the Kernel request in ``correlation`` and record it in WealthMachine's own state.

    Returns ``{"assessment", "record", "replayed"}``. Raises KernelRequestRefused (recorded first) when
    WealthMachine says no, and OperationConflict when the same grant is reused for a different request or a
    previous claim for it never completed (``reconciliation_required``)."""
    state = BridgeState(state_path, constitution_hash, owner=ORGAN, legal_principal=legal_principal)
    try:
        try:
            corr = _correlation(correlation)
        except KernelRequestRefused as exc:
            # Nothing to key a claim on: record the refusal as a bare event and say no.
            state._record("kernel.refused", {"schema": RECORD_SCHEMA, "outcome": "refused", "reason": str(exc),
                                             "packet_digest": sha256_json(packet), "authority_created": False})
            raise
        identity, claim = state.begin(caller="kernel", operation=OPERATION, key=corr["grant_id"],
                                      body_digest=sha256_json({"packet": packet, "correlation": corr}))
        if claim["state"] == "completed":
            result = claim["result"]
            if result["record"]["outcome"] == "refused":
                raise KernelRequestRefused(result["record"]["reason"])
            return {"assessment": result["assessment"], "record": result["record"], "replayed": True}
        if claim["state"] != "claimed":
            raise OperationConflict(f"operation for grant {corr['grant_id']} is {claim['state']}; it is reconciled "
                                    f"before anything runs again")
        refusal = _narrow(corr)
        if refusal is None:
            try:
                assessment = (service or OpportunityIntakeService()).evaluate_packet(packet)
            except ValueError as exc:
                refusal = f"the packet is not a valid OpportunityPacket: {exc}"
            except Exception:
                # Unknown: the engine may have done part of its work. The claim stays running, so the next
                # request for this grant sees reconciliation_required instead of a blind retry.
                state.abandon(identity)
                raise
        if refusal is not None:
            record = {**_base(corr, packet), "outcome": "refused", "reason": refusal,
                      "verification_status": "not_applicable", "reconciliation_status": "pending_kernel"}
            state.finish(identity, {"record": record, "assessment": None})
            raise KernelRequestRefused(refusal)
        record = {**_base(corr, packet), "outcome": "assessment_performed",
                  "assessment_id": assessment["id"], "assessment_digest": sha256_json(assessment),
                  "decision": assessment["go_no_go"], "opportunity_score": assessment["opportunity_score"],
                  "risk_level": assessment["risk_level"],
                  "requires_human_approval": assessment["requires_human_approval"],
                  "evidence": _evidence(packet), "limitations": list(LIMITATIONS), "proof_of_demand": False,
                  # WealthMachine performed the assessment; it does not verify itself. The Kernel appraiser
                  # re-runs it and a separate observer reconciles this record with the Kernel receipt.
                  "verification_status": "not_verified_by_organ", "reconciliation_status": "pending_kernel"}
        state.finish(identity, {"record": record, "assessment": assessment})
        return {"assessment": assessment, "record": record, "replayed": False}
    finally:
        state.close()


__all__ = ["EFFECT", "KernelRequestRefused", "LIMITATIONS", "OPERATION", "RECORD_SCHEMA", "assess_for_kernel"]
