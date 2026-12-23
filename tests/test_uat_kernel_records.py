"""What leaves WMI is a Kernel record: valid, honest about its limits, and without authority."""
import json

import pytest

from src.services import kernel_contracts as kc
from src.services.uat_governor import GO, HOLD, KILL, REWORK, govern
from src.services.uat_lifecycle import SPEC
from src.services.uat_store import UATStore
from src.swarm import RuntimeConfig, ScriptedClient, SwarmRuntime
from tests.test_swarm_runtime import script
from tests.test_uat_governor import POLICY, _opp
from tests.test_uat_missions import NOW, _contract

VENDORED = SPEC.parents[2] / "contracts" / "kernel"
CASES = {
    GO: ({}, "go"),
    REWORK: ({"finance": {"max_loss_usd": 5000}}, "needs_more_evidence"),
    HOLD: ({"legal": {"flags": [{"issue": "licence", "blocking": True}]}}, "defer"),
    KILL: ({"red_team": [{"lens": "market", "refuted": True, "severity": "critical",
                          "argument": "already free"}]}, "kill"),
}


@pytest.mark.parametrize("decision", sorted(CASES))
def test_every_governor_verdict_is_a_valid_kernel_assessment(decision):
    change, verdict = CASES[decision]
    d = govern({"policy": POLICY, "opportunities": [_opp(**change)]}, NOW)["decisions"][0]
    a = d["kernel_assessment"]
    assert d["decision"] == decision and a["verdict"] == verdict
    kc.schema_validator(json.loads((VENDORED / "venture-assessment.schema.json").read_text())).validate(a)
    assert a["requires_human_approval"] is True and a["execution_authority"] is False
    assert a["structured_reasons"] == d["reasons"]


def test_an_assessment_invents_nothing():
    a = govern({"policy": POLICY, "opportunities": [_opp(red_team=[])]}, NOW)["decisions"][0]["kernel_assessment"]
    cases = a["adversarial_cases"]
    assert cases["bull"] == "No claim text recorded; 2 source(s) cited."
    assert cases["bear"].startswith("No red-team review")
    assert cases["do_nothing"].startswith("Computed, not argued")
    assert "evidence_state" not in a and "opportunity_score" not in a      # no made-up confidence


def test_a_critical_refutation_is_carried_as_the_capping_case():
    a = govern({"policy": POLICY, "opportunities": [_opp(**CASES[KILL][0])]}, NOW)["decisions"][0]
    cases = a["kernel_assessment"]["adversarial_cases"]
    assert cases["capping_cases"] == ["bear"] and "already free" in cases["bear"]


def test_assessment_points_at_the_packet_railscout_receives(tmp_path):
    rt = SwarmRuntime(UATStore(str(tmp_path / "l.jsonl")), [ScriptedClient("local", script(dead=("Dead Idea",)))],
                      RuntimeConfig(out_dir=str(tmp_path / "o")))
    rt.run_cycle("Run 7", "focus")
    for name in ("audit-prep-kits", "dead-idea"):
        verdict = json.loads((tmp_path / "o" / f"run-7-{name}" / "governor.json").read_text())
        sent = json.loads((tmp_path / "o" / "railscout-outbox" / "run-7" / f"{name}.json").read_text())
        assert verdict["kernel_assessment"]["packet_id"] == sent["packet_id"]


def _decided(tmp_path, synthetic):
    s = UATStore(str(tmp_path / "l.jsonl"))
    s.execute("open_mission", _contract(mission_id="M", synthetic=synthetic))
    for state in ("SCOPED", "AUTHORIZED", "READY", "RUNNING", "REVIEW"):
        s.execute("transition", {"mission_id": "M", "state": state, "by": "Concord"})
    s.execute("review", {"mission_id": "M", "reviewer": "Veritas", "criteria_met": True,
                         "claims": [{"claim": "c", "evidence": ["https://a.example/1"]}]})
    s.execute("record_collection", {"mission_id": "M", "amount_usd": 500, "evidence_ref": "bank:1",
                                    "synthetic": synthetic})
    s.execute("decide", {"mission_id": "M", "verb": "VALIDATE", "by": "Hegemony", "rationale": "r"})
    return s


def test_the_ledger_reads_back_as_kernel_decisions_and_outcomes(tmp_path):
    s = _decided(tmp_path, synthetic=False)
    out = s.execute("kernel_records", {})["result"]
    [decision], [outcome] = out["decisions"], out["outcomes"]
    events = [json.loads(line) for line in open(s.path)]
    assert decision["chosen"] == "VALIDATE"
    assert decision["ledger_prev_hash"] == "sha256:" + events[-2]["hash"]
    assert decision["evidence_refs"] == [kc.sha_ref("https://a.example/1")]
    assert outcome["metrics"]["amount_usd"] == 500
    assert outcome["validation_status"] == "self_reported"           # WMI has not checked the bank
    assert UATStore(s.path).execute("kernel_records", {})["result"] == out
    assert len(events) == sum(1 for _ in open(s.path))               # reading wrote nothing


def test_rehearsal_money_never_becomes_a_kernel_outcome(tmp_path):
    assert _decided(tmp_path, synthetic=True).execute("kernel_records", {})["result"]["outcomes"] == []


def test_an_invalid_record_is_refused_not_emitted():
    with pytest.raises(kc.ContractRefusal, match="outcome"):
        kc.validate_kernel({"outcome_id": "x"}, "outcome")
    with pytest.raises(kc.ContractRefusal, match="unregistered"):
        kc.validate_kernel({}, "invented-contract")
