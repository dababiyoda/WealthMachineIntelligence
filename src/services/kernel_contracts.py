"""Compatibility names for Kernel-owned translations. No forked semantics.

Canonical: uniimente-kernel adapters/daleobanks_opportunity.py and
adapters/wealthmachine_assessment.py; semantic owner Kernel contracts/adapters.
Supported: canonical/wire 1.0 and 1.1. Consumer shim expires when callers import
the boundary dependency directly; remove after schema/translation conformance.
Missing dependency or observation time fails closed. Old code remains in Git.

It also builds the Kernel records WMI emits at its boundary: a VentureAssessment
per governor verdict, a DecisionRecord per mission decision and an OutcomeRecord
per real collection. Each is validated against the installed Kernel schema.
"""
import hashlib
import json
import uuid
from functools import lru_cache
from importlib.resources import files

from adapters.daleobanks_opportunity import AdapterError as ContractRefusal
from adapters.daleobanks_opportunity import enrich as wire_packet_to_kernel
from adapters.daleobanks_opportunity import to_wire as kernel_packet_to_wire
from adapters.wealthmachine_assessment import adapt as _assessment
from adapters.wealthmachine_assessment import to_wire as kernel_assessment_to_wire
from jsonschema import Draft202012Validator, FormatChecker

from src.services.uat_policy import POLICY_VERSION

KERNEL_SCHEMA_VERSION = "1.1"
# Pins for the vendored copies in contracts/kernel/; executable truth is the
# installed dependency. The first two are historical 1.1 copies. The rest are
# byte-identical to the pinned Kernel commit in pyproject.toml.
PINNED_SCHEMA_HASHES = {
    "opportunity-packet": "aaa3970164b14bb7dcca6c9dde10017f5c376c4db40f0292ad4356e0442e4c64",
    "venture-assessment": "c0ad6578fb8ded2319bb03f37c6d99c38514068c5565dbfde0ae2577219f46a7",
    "evidence": "9fbda9f16482870e2a713b028df9a6cc0f28cb4097b84f3f68f09af1eeed0deb",
    "outcome": "ba91e056d386fbbd0de9ff505a7c4e342aec49e5c7691ffc3eac088b173aa796",
    "capability-grant": "eb7fb4a01308f016fb1c15f907dfd6f3237eccf4f419ff8c3b633c9bbe179a3d",
    "event": "2a9041136e48df76d42b2de45d8b25c3a0744031904365cb1fc7f4689bfb4c41",
    "decision": "bd73f3f57ab8ea35975db2792b82021bac007225d97b08008ccacfa14f1dafc5",
    "venture-cell-charter": "bab42435afc2a8d000d69468da7eaa1d4106cc0c2336c11fc659f76ed584d2aa",
}
KERNEL_IDENTICAL = tuple(n for n in PINNED_SCHEMA_HASHES
                         if n not in ("opportunity-packet", "venture-assessment"))

WMI = "spiffe://uniimente.internal/organ/wealthmachine"
LEGAL_PRINCIPAL = "alfonso_lopez"       # Kernel authority/legal-principals.yaml
NAMESPACE = uuid.UUID("5b1e7d2c-3a8f-4c61-9e0b-7f2d4a6c8e10")
KERNEL_VERDICT = {"GO": "go", "REWORK": "needs_more_evidence", "HOLD_FOR_COUNSEL": "defer",
                  "KILL": "kill"}


def wire_assessment_to_kernel(wire):
    return _assessment(wire, transport_identity="wealthmachine")


def sha_ref(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def packet_id(run: str, idea: str) -> str:
    """The id of an idea's OpportunityPacket: the same wherever it is computed."""
    return str(uuid.uuid5(NAMESPACE, f"{run}:{idea}"))


def schema_validator(schema: dict) -> Draft202012Validator:
    """A validator that refuses to run if a format it needs cannot be checked."""
    Draft202012Validator.check_schema(schema)
    checker = FormatChecker()

    def formats(node):
        if isinstance(node, dict):
            if isinstance(node.get("format"), str):
                yield node["format"]
            for value in node.values():
                yield from formats(value)
        elif isinstance(node, list):
            for value in node:
                yield from formats(value)
    missing = set(formats(schema)) - set(checker.checkers)
    if missing:
        raise ContractRefusal(f"schema format checks unavailable: {sorted(missing)}")
    return Draft202012Validator(schema, format_checker=checker)


@lru_cache
def _kernel_validator(name: str) -> Draft202012Validator:
    if name not in PINNED_SCHEMA_HASHES:
        raise ContractRefusal(f"unregistered Kernel contract {name!r}")
    return schema_validator(json.loads(
        files("contracts").joinpath(f"{name}.schema.json").read_text(encoding="utf-8")))


def validate_kernel(payload: dict, name: str) -> dict:
    json.dumps(payload, allow_nan=False)
    errors = sorted(_kernel_validator(name).iter_errors(payload), key=lambda e: str(list(e.path)))
    if errors:
        raise ContractRefusal(f"{name}: {errors[0].message}")
    return payload


def governor_assessment(opp: dict, verdict: dict, assessed_at: str) -> dict:
    """One governor verdict as a Kernel VentureAssessment.

    Only what the dossier holds is stated. A case nobody argued says so; no
    argument and no confidence figure is invented."""
    name, decision = verdict["name"], verdict["decision"]
    evidence = [e for e in opp.get("evidence", []) if isinstance(e, dict) and e.get("url")]
    claims = [str(e["claim"]) for e in evidence if e.get("claim")]
    red = opp.get("red_team", [])
    against = [f"{r.get('lens', 'unnamed')} ({'refuted' if r.get('refuted') else 'survived'}, "
               f"severity {r.get('severity', 'unstated')}): {r.get('argument') or 'no argument recorded'}"
               for r in red]
    projected = verdict["projected_net_30d_usd"]
    cases = {
        "bull": "; ".join(claims) or f"No claim text recorded; {len(evidence)} source(s) cited.",
        "bear": "; ".join(against) or "No red-team review is recorded in this dossier.",
        "do_nothing": ("Computed, not argued by any agent: doing nothing costs $0 and forgoes a "
                       f"model-estimated ${projected:,.0f} net over 30 days."),
    }
    if decision != "GO" and any(r.get("refuted") and r.get("severity") in ("high", "critical")
                                for r in red):
        cases["capping_cases"] = ["bear"]
    pid = opp.get("packet_id") or packet_id("dossier", name)
    return validate_kernel({
        "assessment_id": str(uuid.uuid5(NAMESPACE, f"assessment:{pid}:{assessed_at}")),
        "packet_id": pid, "schema_version": KERNEL_SCHEMA_VERSION, "assessed_by": WMI,
        "assessed_at": assessed_at, "verdict": KERNEL_VERDICT[decision],
        "adversarial_cases": cases, "structured_reasons": [str(r) for r in verdict["reasons"]],
        "requires_human_approval": True, "execution_authority": False}, "venture-assessment")


def decision_record(event: dict, *, outcome: str, options: tuple, evidence: list[str]) -> dict:
    """A ledger `decide` event as a Kernel DecisionRecord, chained to the event before it."""
    a = event["args"]
    return validate_kernel({
        "decision_id": str(uuid.uuid5(NAMESPACE, f"decision:{event['hash']}")),
        "decided_at": event["at"], "decider": WMI, "legal_principal": LEGAL_PRINCIPAL,
        "objective": outcome, "question": f"What should WMI do next with {a['mission_id']}?",
        "options_considered": list(options), "chosen": a["verb"], "rationale": a["rationale"],
        "evidence_refs": sorted({sha_ref(str(e)) for e in evidence}),
        "policy_version": POLICY_VERSION, "reversibility": "reversible",
        "authority_chain": [WMI], "expected_outcome": outcome,
        "ledger_prev_hash": f"sha256:{event['prev_hash']}"}, "decision")


def collection_outcome(event: dict) -> dict:
    """A real collection as a Kernel OutcomeRecord. WMI has not checked the bank,
    so it is marked self_reported; only outside verification can raise that."""
    a = event["args"]
    return validate_kernel({
        "outcome_id": str(uuid.uuid5(NAMESPACE, f"outcome:{event['hash']}")),
        "action_ref": str(uuid.uuid5(NAMESPACE, f"mission:{a['mission_id']}")),
        "recorded_at": event["at"], "recorded_by": WMI,
        "external_observation": f"${float(a['amount_usd']):,.2f} reported collected on {a['mission_id']}",
        "result_class": "positive", "expected_vs_actual": "no expected amount was recorded",
        "metrics": {"amount_usd": float(a["amount_usd"])},
        "evidence_refs": [sha_ref(str(a["evidence_ref"]))],
        "validation_status": "self_reported"}, "outcome")
