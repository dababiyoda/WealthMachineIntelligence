"""WealthMachine records the assessment the Kernel asked for, in its own durable state (UNIIMENTE E.G5).

A separate Kernel observer reconciles this record with the Kernel's venture.assess receipt, so each test checks
one thing the record must bind, or one way WealthMachine must say no."""

import json

import pytest
from events.bridge_state import OperationConflict
from provenance.ledger import EvidenceLedger, sha256_json

from src.services.kernel_assessment_record import (
    EFFECT,
    LIMITATIONS,
    OPERATION,
    KernelRequestRefused,
    assess_for_kernel,
)
from src.services.opportunity_intake import OpportunityIntakeService
from tests.test_opportunity_intake import fire_packet

ANCHOR = "sha256:" + "c" * 64
PRINCIPAL = "alfonso_lopez"
WHEN = "2026-12-15T00:00:00+00:00"


def packet(**overrides):
    return fire_packet(**{"evidence": ["e1", "e2"], "created_at": WHEN, **overrides})


def corr(**overrides):
    base = {"mission_id": "mission:7f1c", "grant_id": "grant-0a9b", "requested_operation": OPERATION,
            "authorized_effect": EFFECT, "authority_ref": "sha256:" + "d" * 64, "capability": "venture.assess",
            "consequence_class": "internal_write", "target": "deliver:ventures", "action_id": "assess-venture"}
    base.update(overrides)
    return base


def run(tmp_path, pkt=None, correlation=None, service=None):
    return assess_for_kernel(pkt if pkt is not None else packet(),
                             correlation if correlation is not None else corr(),
                             state_path=str(tmp_path / "state.jsonl"), constitution_hash=ANCHOR,
                             legal_principal=PRINCIPAL, service=service)


def completed(tmp_path):
    ledger = EvidenceLedger(ANCHOR, str(tmp_path / "state.jsonl"), read_only=True)
    try:
        assert ledger.verify_chain()[0] is True
        return [r.payload for r in ledger.by_type("event")
                if r.payload.get("type") == "bridge.operation.completed"]
    finally:
        ledger.close()


def test_the_record_binds_mission_grant_effect_packet_assessment_and_evidence(tmp_path):
    sent = packet()
    out = run(tmp_path, sent)
    record, assessment = out["record"], out["assessment"]
    assert out["replayed"] is False
    assert record["mission_id"] == "mission:7f1c" and record["grant_id"] == record["attempt_id"] == "grant-0a9b"
    assert record["requested_operation"] == OPERATION and record["decision_basis"] == "sha256:" + "d" * 64
    assert record["authorized_effect"] == {"effect": EFFECT, "capability": "venture.assess",
                                           "consequence_class": "internal_write", "target": "deliver:ventures"}
    assert record["organ"] == "wealthmachine" and record["workload"].endswith("/organ/wealthmachine")
    assert record["packet_digest"] == sha256_json(sent) and record["packet_id"] == sent["id"]
    assert record["assessment_digest"] == sha256_json(assessment) and record["assessment_id"] == assessment["id"]
    assert record["decision"] == assessment["go_no_go"] and record["requires_human_approval"] is True
    assert record["evidence"]["considered_count"] == 2 and record["evidence"]["assertions_verified"] is False
    assert record["proof_of_demand"] is False and record["authority_created"] is False
    assert record["limitations"] == list(LIMITATIONS)
    assert record["verification_status"] == "not_verified_by_organ"
    # The record is in WealthMachine's own durable state, owned by the wealthmachine workload, chain intact.
    done, = completed(tmp_path)
    assert done["payload"]["result"]["record"] == record
    assert done["payload"]["result_digest"] == sha256_json(done["payload"]["result"])
    assert done["source"].endswith("/adapter/wealthmachine") and done["actor"] == record["workload"]


def test_evidence_the_engine_never_reads_is_recorded_as_not_considered(tmp_path):
    out = run(tmp_path, packet(evidence=[f"e{i}" for i in range(8)]))
    assert out["record"]["evidence"]["considered_count"] == 5
    assert out["record"]["evidence"]["not_considered_count"] == 3


def test_the_same_grant_returns_the_retained_assessment_and_never_runs_the_engine_twice(tmp_path):
    first = run(tmp_path)
    calls = []

    class Counting(OpportunityIntakeService):
        def evaluate_packet(self, payload):
            calls.append(1)
            return super().evaluate_packet(payload)

    again = run(tmp_path, service=Counting())
    assert again["replayed"] is True and calls == []
    assert again["assessment"] == first["assessment"] and again["record"] == first["record"]
    assert len(completed(tmp_path)) == 1


def test_the_same_grant_for_a_different_packet_is_a_conflict_not_a_second_assessment(tmp_path):
    run(tmp_path)
    with pytest.raises(OperationConflict):
        run(tmp_path, packet(evidence=["other"]))
    assert len(completed(tmp_path)) == 1


@pytest.mark.parametrize("change", [{"requested_operation": "venture.execute"},
                                    {"authorized_effect": "external_contact"},
                                    {"authorized_effect": "spend"}])
def test_wealthmachine_refuses_any_operation_or_effect_wider_than_a_recommendation_and_records_why(tmp_path,
                                                                                                    change):
    calls = []

    class Counting(OpportunityIntakeService):
        def evaluate_packet(self, payload):
            calls.append(1)
            return super().evaluate_packet(payload)

    with pytest.raises(KernelRequestRefused):
        run(tmp_path, correlation=corr(**change), service=Counting())
    assert calls == []
    done, = completed(tmp_path)
    record = done["payload"]["result"]["record"]
    assert record["outcome"] == "refused" and done["payload"]["result"]["assessment"] is None
    # asked again, it says no again from its record, still without running the engine
    with pytest.raises(KernelRequestRefused):
        run(tmp_path, correlation=corr(**change), service=Counting())
    assert calls == []


@pytest.mark.parametrize("bad", [{"execution_authority": True}, {"authorized": "yes"},
                                 {"grant_id": "bad grant\n"}, {"grant_id": ""}, {"surprise": "x"}])
def test_a_correlation_claiming_authority_or_malformed_is_refused_and_recorded(tmp_path, bad):
    with pytest.raises(KernelRequestRefused):
        run(tmp_path, correlation=corr(**bad))
    ledger = EvidenceLedger(ANCHOR, str(tmp_path / "state.jsonl"), read_only=True)
    try:
        refusals = [r.payload for r in ledger.by_type("event") if r.payload.get("type") == "bridge.kernel.refused"]
    finally:
        ledger.close()
    assert len(refusals) == 1 and refusals[0]["payload"]["outcome"] == "refused"


def test_an_invalid_packet_is_a_recorded_refusal(tmp_path):
    with pytest.raises(KernelRequestRefused):
        run(tmp_path, packet(urgency="extreme"))
    done, = completed(tmp_path)
    assert done["payload"]["result"]["record"]["outcome"] == "refused"


def test_an_engine_crash_leaves_the_claim_for_reconciliation_and_no_blind_retry(tmp_path):
    class Crashing(OpportunityIntakeService):
        def evaluate_packet(self, payload):
            raise RuntimeError("engine died mid-assessment")

    with pytest.raises(RuntimeError):
        run(tmp_path, service=Crashing())
    with pytest.raises(OperationConflict, match="reconciliation_required"):
        run(tmp_path)
    assert completed(tmp_path) == []


def test_the_record_is_json_and_names_no_authority_field(tmp_path):
    record = run(tmp_path)["record"]
    json.dumps(record)
    assert not {"authorize", "authorized", "authorization", "execution_authority"} & set(record)
