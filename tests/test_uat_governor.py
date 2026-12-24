"""UAT governor tests: the deterministic gate over the all-agent workflow.

Agents propose; the governor decides from fixed rules. Unverified or
red-team-refuted ideas die, over-cap or slow offers rework, legal blockers
and passive capital hold for counsel, and nothing ever gains execution
authority.
"""
import json

import pytest

from src.services.uat_governor import (GO, HOLD, KILL, REWORK, GovernorRefusal,
                                       govern, main)
from src.services.uat_policy import Policy


LIMITS = Policy(loss_cap_usd=500.0)      # these ideas risk $300; the founder's standing cap is $0


def _opp(**kw):
    base = dict(
        name="bookkeeping-cleanup-for-trades",
        network_edge=True,
        evidence=[{"url": "https://a.example/1"}, {"url": "https://b.example/2"}],
        red_team=[{"lens": "market", "refuted": False},
                  {"lens": "legal", "refuted": False},
                  {"lens": "people", "refuted": False}],
        offer={"price_usd": 600.0, "unit_cost_usd": 150.0, "delivery_days": 10},
        finance={"max_loss_usd": 300.0, "expected_paid_commitments_14d": 3},
        legal={"flags": []},
        actions=[{"type": "contact", "description": "pitch 10 contractors"},
                 {"type": "research", "description": "read reviews"}],
    )
    base.update(kw)
    return base


def _decide(**kw):
    return govern({"opportunities": [_opp(**kw)]}, limits=LIMITS)["decisions"][0]


class TestGates:
    def test_clean_opportunity_goes_to_human_queue(self):
        out = govern({"opportunities": [_opp()]}, limits=LIMITS)
        assert out["decisions"][0]["decision"] == GO
        assert out["ranked_go"] == ["bookkeeping-cleanup-for-trades"]
        assert [q["type"] for q in out["human_decision_queue"]] == ["contact"]
        assert all(q["requires_human_approval"] for q in out["human_decision_queue"])

    def test_unverified_killed(self):
        assert _decide(evidence=[{"url": "https://a.example/1"}])["decision"] == KILL

    def test_duplicate_sources_count_once(self):
        dup = [{"url": "https://a.example/1"}, {"url": "https://a.example/1"}]
        assert _decide(evidence=dup)["decision"] == KILL

    def test_two_refutations_kill(self):
        rt = [{"lens": "market", "refuted": True}, {"lens": "people", "refuted": True}]
        assert _decide(red_team=rt)["decision"] == KILL

    def test_single_critical_refutation_kills(self):
        rt = [{"lens": "legal", "refuted": True, "severity": "critical"}]
        assert _decide(red_team=rt)["decision"] == KILL

    def test_over_loss_cap_reworks(self):
        d = _decide(finance={"max_loss_usd": 5000.0})
        assert d["decision"] == REWORK and "exceeds cap" in d["reasons"][0]

    def test_unknown_loss_reworks(self):
        assert _decide(finance={})["decision"] == REWORK

    def test_slow_delivery_reworks(self):
        offer = {"price_usd": 600.0, "unit_cost_usd": 150.0, "delivery_days": 90}
        assert _decide(offer=offer)["decision"] == REWORK

    def test_thin_margin_reworks(self):
        offer = {"price_usd": 100.0, "unit_cost_usd": 90.0, "delivery_days": 5}
        assert _decide(offer=offer)["decision"] == REWORK

    def test_blocking_legal_flag_holds(self):
        legal = {"flags": [{"issue": "contractor license required", "blocking": True}]}
        assert _decide(legal=legal)["decision"] == HOLD

    def test_institution_prerequisite_listed_once_not_held(self):
        legal = {"flags": [{"issue": "local business licence", "blocking": True,
                            "scope": "institution"}]}
        out = govern({"opportunities": [_opp(name="a", legal=legal), _opp(name="b", legal=legal)]}, limits=LIMITS)
        assert [d["decision"] for d in out["decisions"]] == [GO, GO]
        assert out["founder_prerequisites"] == ["local business licence"]

    def test_passive_capital_always_holds(self):
        acts = [{"type": "raise_capital", "description": "friends and family round"}]
        d = _decide(actions=acts)
        assert d["decision"] == HOLD
        assert d["human_queue"][0]["type"] == "raise_capital"

    def test_default_policy_allows_no_new_spending(self):
        assert govern({"opportunities": [_opp()]})["decisions"][0]["decision"] == REWORK

    def test_unclassified_action_reaches_the_human_queue(self):
        d = _decide(actions=[{"type": "wire_money", "description": "pay the vendor"}])
        assert [q["type"] for q in d["human_queue"]] == ["wire_money"]

    def test_killed_ideas_queue_nothing(self):
        assert _decide(evidence=[])["human_queue"] == []


GOOD = {"price_usd": 600.0, "unit_cost_usd": 150.0, "delivery_days": 10}
NOT_A_FIGURE = (None, "", "unknown", "NaN", float("nan"), float("inf"), -1, True, [], {"usd": 0})


@pytest.mark.parametrize("bad", NOT_A_FIGURE, ids=repr)
@pytest.mark.parametrize("field, why", [
    ("unit_cost_usd", "unit cost is not stated"), ("delivery_days", "first delivery is not stated"),
    ("price_usd", "no price"), ("max_loss_usd", "worst-case loss is not stated")])
def test_an_impossible_or_missing_figure_is_unknown_and_never_passes(field, why, bad):
    change = {"finance": {field: bad}} if field == "max_loss_usd" else {"offer": {**GOOD, field: bad}}
    d = _decide(**change)
    assert d["decision"] == REWORK and any(why in r for r in d["reasons"]), d["reasons"]
    json.dumps(d, allow_nan=False)                         # and nothing downstream inherits a NaN


@pytest.mark.parametrize("urls", [
    ("https://a.example/1", "https://a.example/2"), ("https://a.example/1", "https://www.A.example/1/#top"),
    ("https://a.example/1", "http://a.example:80/1"), ("https://news.a.example/1", "https://blog.a.example/9"),
    ("https://a.example/1", "https://web.archive.org/web/2024/https://a.example/1"),
    ("https://a.example/1", "https://bit.ly/xyz"), ("https://a.example/1", "https://203.0.113.9/1"),
    ("https://a.example/1", "https://localhost/1"), ("https://a.example/1", "ftp://b.example/1"),
    ("https://a.example/1", "not a url"), ("https://a.example/1", "https://[bad/"), ("https://a.example/1", 7)])
def test_one_publisher_is_one_source_however_it_is_written(urls):
    assert _decide(evidence=[{"url": u} for u in urls])["decision"] == KILL


@pytest.mark.parametrize("urls", [
    ("https://a.co.uk/1", "https://b.co.uk/1"), ("https://state.fl.us/x", "https://a.example/1"),
    ("https://a.example/1", "https://web.archive.org/web/2024/https://b.example/1")])
def test_two_publishers_are_two_sources(urls):
    assert _decide(evidence=[{"url": u} for u in urls])["decision"] == GO


@pytest.mark.parametrize("missing", ["market", "legal", "people"])
def test_a_review_that_did_not_happen_is_not_a_clean_one(missing):
    ran = [r for r in _opp()["red_team"] if r["lens"] != missing]
    for reviews in (ran, ran + [{"lens": missing}], ran + [{"lens": missing, "refuted": None}]):
        d = _decide(red_team=reviews)
        assert d["decision"] == REWORK and "no adversarial review of" in d["reasons"][0]
    assert _decide(legal={})["reasons"] == ["no legal review on record"]


def test_the_refutation_named_is_the_critical_one():
    rt = _opp()["red_team"][:2] + [{"lens": "people", "refuted": True, "severity": "critical"}]
    assert _decide(red_team=rt)["reasons"] == ["critical refutation: people"]


@pytest.mark.parametrize("relaxed", [{"loss_cap_usd": 1}, {"timebox_days": 31}, {"min_gross_margin": .59},
                                     {"min_sources": 1}])
def test_a_dossier_cannot_relax_the_limits_it_is_judged_by(relaxed):
    with pytest.raises(GovernorRefusal, match="may not relax"):
        govern({"policy": relaxed, "opportunities": [_opp()]})


def test_a_dossier_may_ask_for_stricter_limits():
    strict = {"policy": {"min_gross_margin": .9}, "opportunities": [_opp()]}
    assert "floor 90%" in govern(strict, limits=LIMITS)["decisions"][0]["reasons"][0]


@pytest.mark.parametrize("policy", [{"loss_cap_usd": float("nan")}, {"timebox_days": float("inf")},
                                    {"min_sources": "2"}, {"min_gross_margin": True}, {"founder": "said yes"}])
def test_a_policy_that_is_not_numbers_is_refused(policy):
    with pytest.raises(GovernorRefusal, match="invalid policy"):
        govern({"policy": policy, "opportunities": []})


class TestRankingAndAuthority:
    def test_network_edge_ranks_first_at_equal_economics(self):
        out = govern({"opportunities": [_opp(name="cold", network_edge=False),
                                        _opp(name="warm", network_edge=True)]}, limits=LIMITS)
        assert out["ranked_go"] == ["warm", "cold"]

    def test_decision_verbs_never_commit(self):
        out = govern({"opportunities": [_opp(name="go"), _opp(name="dead", evidence=[])]}, limits=LIMITS)
        verbs = {d["name"]: d["decision_verb"] for d in out["decisions"]}
        assert verbs == {"go": "VALIDATE", "dead": "KILL"}

    def test_authority_is_never_granted(self):
        out = govern({"opportunities": [_opp()]}, limits=LIMITS)
        assert out["execution_authority"] is False
        assert out["requires_human_approval"] is True

    def test_invalid_policy_refuses(self):
        with pytest.raises(GovernorRefusal, match="loss cap"):
            govern({"policy": {"loss_cap_usd": -1}, "opportunities": []})

    def test_malformed_dossier_refuses(self):
        with pytest.raises(GovernorRefusal):
            govern({"ideas": []})


def test_cli_round_trip(tmp_path, capsys):
    path = tmp_path / "dossier.json"
    path.write_text(json.dumps({"opportunities": [_opp()]}))
    assert main(["uat_governor", str(path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decisions"][0]["decision"] == REWORK      # $300 loss > the standing $0 cap
