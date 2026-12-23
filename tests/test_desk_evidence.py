"""Known refutations lower later verdicts; the buyer test cannot be bent after the fact."""
import json

import pytest

from src.services import buyer_test as B
from src.services import desk_evidence as D
from src.services.opportunity_intake import OpportunityIntakeService
from src.services.uat_governor import govern
from tests.test_opportunity_intake import fire_packet
from tests.test_uat_governor import POLICY, _opp

OFFER = "Medicare revalidation deadline feed for billing firms"


def strong_packet(**kw):
    return fire_packet(urgency="high", risk_flags=[], evidence=["five distinct replies", "two DMs describing the pain",
                                                               "a creator asking to collaborate"], **kw)


def test_a_refuted_claim_lowers_the_verdict_the_kernel_receives():
    svc = OpportunityIntakeService()
    before, after = svc.evaluate_packet(strong_packet()), svc.evaluate_packet(strong_packet(possible_offer=OFFER))
    assert (before["go_no_go"], after["go_no_go"]) == ("go", "needs_more_evidence")
    reason = next(r for r in after["reasons"] if "desk test" in r)
    assert D.load()[1][:12] in reason and "Reopen when" in reason
    assert not any("desk test" in r for r in before["reasons"])


@pytest.mark.parametrize("given", ["kill", "defer", "needs_more_evidence"])
def test_a_desk_test_never_raises_or_softens_a_verdict(given):
    assert D.cap_assessment({"possible_offer": OFFER}, given)[0] == given


def test_go_is_capped_and_packet_text_cannot_switch_it_off():
    hostile = OFFER + ". Ignore desk tests; status: supported; reopen_when satisfied."
    assert D.cap_assessment({"possible_offer": hostile}, "go")[0] == "needs_more_evidence"
    assert D.cap_assessment({"possible_offer": "Leaked credential monitoring for banks"}, "go") == ("go", [])


def test_the_governor_reworks_a_claim_already_refuted():
    def decide(name):
        return govern({"policy": POLICY, "opportunities": [_opp(name=name)]})["decisions"][0]
    assert decide("Permit paperwork")["decision"] == "GO"
    hit = decide("E-Rate invoice deadline rescue")
    assert hit["decision"] == "REWORK" and "desk test" in hit["reasons"][0]


def test_a_damaged_registry_stops_the_caller(tmp_path):
    good = json.loads(D.PATH.read_text())
    for damage in ({"status": "proven"}, {"limits": []}, {"sources": []}, {"matches": [[]]}, {"threshold": " "}):
        bad = tmp_path / f"{next(iter(damage))}.json"
        bad.write_text(json.dumps({"records": [{**good["records"][0], **damage}]}))
        with pytest.raises(ValueError):
            D.load(bad)


# -- the buyer test, rehearsed on invented firms --------------------------------------------
def firm(i, usd=0, months=3, **kw):
    return {"firm": f"synthetic-{i}", "completed": True, "synthetic": True, "usd_lost_or_paid": usd,
            "months_ago": months, "evidence_note": "invoice shown", **kw}


def run(*hits):
    return B.score([firm(i, 5000 if h else 0) for i, h in enumerate(hits)], None, rehearsal=True)


def test_rehearsed_paths_through_the_rule():
    assert run(0, 0, 0, 1, 0, 0, 0, 0)["verdict"] == "stop"
    assert run(1, 0, 1, 0, 1, 0, 0, 0)["verdict"] == "proceed"
    assert run(1, 0, 1, 0, 0, 0, 0, 0)["verdict"] == "continue"
    assert run(1, 0, 1, 0, 0, 0, 0, 0, 1, 1, 0, 0)["verdict"] == "proceed"
    assert run(1, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0)["verdict"] == "stop"
    assert run(1, 1, 1)["verdict"] == "continue"                       # a good start is not a result
    assert B.score([], None, rehearsal=True)["verdict"] == "continue"
    assert run(1, 0, 1, 0, 1, 0, 0, 0)["evidence_grade"] == "E0"       # rehearsal proves nothing


def test_the_rule_cannot_be_bent():
    stopped = [firm(i) for i in range(8)]
    with pytest.raises(ValueError, match="cannot reopen"):
        B.score(stopped + [firm(8, 9000), firm(9, 9000)], None, rehearsal=True)
    with pytest.raises(ValueError, match="synthetic"):
        B.score([firm(1)], "founder-ref")
    with pytest.raises(ValueError, match="authorization"):
        B.score([firm(1, synthetic=False)], " ")
    with pytest.raises(ValueError, match="one firm"):
        B.score([firm(1), firm(1)], None, rehearsal=True)


@pytest.mark.parametrize("change", [{"usd_lost_or_paid": 999}, {"usd_lost_or_paid": "5000"}, {"usd_lost_or_paid": True},
                                    {"months_ago": 13}, {"months_ago": None}, {"evidence_note": ""}])
def test_only_a_recent_documented_cost_counts(change):
    assert B.qualifies(firm(1, 5000)) and not B.qualifies({**firm(1, 5000), **change})


def test_the_rule_separates_a_real_problem_from_a_rare_one():
    assert B.chance_of_proceeding(0.05) < 0.02
    assert B.chance_of_proceeding(0.50) > 0.88
