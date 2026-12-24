"""Every refusal guard in the UAT control layer, exercised once.

These paths are the authority boundary: a bot that is not on the roster,
a reviewer approving its own work, a stale artifact, a promise recorded as
cash, a corrupt ledger. Each must refuse before anything is written.
"""
import json

import pytest

from src.services import uat_governor, uat_store
from src.services.uat_governor import GovernorRefusal, Policy, govern
from src.services.uat_missions import ControlRecord, MissionRefusal, validate_roster
from src.services.uat_refusal import Refusal
from src.services.uat_store import UATStore
from src.services.uat_swarm import Agent, Outcome, SwarmLedger, SwarmRefusal, utc
from tests.test_uat_missions import NOW, _contract, _running

OPP = {"name": "x", "network_edge": False, "red_team": [], "legal": {"flags": []}, "actions": [],
       "evidence": [{"url": "https://a.example/1"}, {"url": "https://b.example/2"}],
       "offer": {"price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7},
       "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 1}}


# -- governor --------------------------------------------------------------------

def test_policy_problems_are_all_named():
    problems = Policy(loss_cap_usd=-1, timebox_days=0, min_gross_margin=1.0, min_sources=0).validate()
    assert len(problems) == 4
    with pytest.raises(GovernorRefusal, match="invalid policy"):
        govern({"policy": {"timebox_days": 0}, "opportunities": []})
    with pytest.raises(GovernorRefusal, match="opportunities"):
        govern({"opportunities": "none"})


def test_malformed_numbers_and_non_institution_blockers():
    opp = dict(OPP, offer="not a dict",
               legal={"flags": [{"blocking": False, "issue": "advisory"},
                                {"blocking": True, "scope": "offer", "issue": "needs licence"}]})
    d = govern({"opportunities": [opp]})["decisions"][0]
    assert d["decision"] != "GO" and any("needs licence" in r for r in d["reasons"])


def test_governor_cli(tmp_path, capsys):
    with pytest.raises(SystemExit) as usage:
        uat_governor.main(["prog"])
    assert usage.value.code == 2
    good = tmp_path / "d.json"
    good.write_text(json.dumps({"opportunities": [OPP]}))
    assert uat_governor.main(["prog", str(good)]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"policy": {"timebox_days": 0}, "opportunities": []}))
    assert uat_governor.main(["prog", str(bad)]) == 1
    assert '"refused"' in capsys.readouterr().out
    # wider limits come from the operator's command line, never from the dossier
    good.write_text(json.dumps({"policy": {"loss_cap_usd": 500}, "opportunities": [OPP]}))
    assert uat_governor.main(["prog", str(good)]) == 1
    assert "may not relax" in json.loads(capsys.readouterr().out)["refused"]
    assert uat_governor.main(["prog", str(good), "--loss-cap-usd", "500"]) == 0


# -- mission record --------------------------------------------------------------

def test_roster_and_group_problems():
    problems = validate_roster({"G": ("Ghost", ["Concord", "Concord", "Nobody"])})
    assert any("duplicate" in p for p in problems)
    assert any("not a member" in p for p in problems)
    assert any("unknown bots" in p for p in problems)


@pytest.mark.parametrize("kw,match", [
    ({"owner": "Nobody"}, "not on the roster"),
    ({"reviewer": "Concord"}, "own mission"),
])
def test_open_refusals(kw, match):
    with pytest.raises(MissionRefusal, match=match):
        ControlRecord().open(**_contract(**kw))


def test_lifecycle_refusals():
    rec = ControlRecord()
    with pytest.raises(MissionRefusal, match="unknown mission"):
        rec.transition("nope", "SCOPED", by="Concord")
    m = _running(rec)
    with pytest.raises(MissionRefusal, match="does not own"):
        rec.transition(m.mission_id, "REVIEW", by="Aegis")
    with pytest.raises(MissionRefusal, match="use review"):
        rec.transition(m.mission_id, "ACCEPTED", by="Concord")
    with pytest.raises(MissionRefusal, match="stale version"):
        rec.claim(m.mission_id, "Concord", artifact_version=3)
    with pytest.raises(MissionRefusal, match="must hold the claim"):
        rec.save_artifact(m.mission_id, "Concord", "a.md")
    with pytest.raises(MissionRefusal, match="effect status"):
        rec.record_effect_result(m.mission_id, "send", "maybe")


def test_handoff_refusals():
    rec = ControlRecord()
    m = _running(rec)
    rec.claim(m.mission_id, "Concord", 0)
    rec.save_artifact(m.mission_id, "Concord", "a.md")
    base = dict(mission_id=m.mission_id, artifact_ref="a.md", artifact_version=1,
                from_bot="Concord", to_bot="Daedalus", outcome="o", acceptance_criterion="c",
                requested_action="build", acceptance_test="t", deadline="d", known_risks="r")
    with pytest.raises(MissionRefusal, match="does not own"):
        rec.handoff(dict(base, from_bot="Aegis"))
    with pytest.raises(MissionRefusal, match="not on the roster"):
        rec.handoff(dict(base, to_bot="Nobody"))
    with pytest.raises(MissionRefusal, match="no handoff pending"):
        rec.respond_handoff(m.mission_id, "Daedalus", accept=True)
    rec.handoff(dict(base, to_bot="Veritas"))
    with pytest.raises(MissionRefusal, match="reviewer cannot become the owner"):
        rec.respond_handoff(m.mission_id, "Veritas", accept=True)


def test_review_decision_and_money_refusals():
    rec = ControlRecord()
    m = _running(rec)
    with pytest.raises(MissionRefusal, match="not the assigned reviewer"):
        rec.review(m.mission_id, "Aegis", claims=[], criteria_met=True)
    with pytest.raises(MissionRefusal, match="must be one of"):
        rec.decide(m.mission_id, "MAYBE", "Alfonso", "r")
    with pytest.raises(MissionRefusal, match="rationale"):
        rec.decide(m.mission_id, "PARK", "Alfonso", "")
    for amount in (0, -5, float("nan"), float("inf"), 0.001, True, "10"):
        with pytest.raises(Refusal, match="positive|finite|whole cents"):
            rec.record_collection(m.mission_id, amount, "ref", synthetic=True)
    with pytest.raises(MissionRefusal, match="no evidence"):
        rec.record_collection(m.mission_id, 10, "", synthetic=True)
    with pytest.raises(MissionRefusal, match="cannot record real cash"):
        rec.record_collection(m.mission_id, 10, "ref", synthetic=False)
    real = _running(rec, mission_id="M-REAL", synthetic=False)
    with pytest.raises(MissionRefusal, match="never enter a real mission"):
        rec.record_collection(real.mission_id, 10, "ref", synthetic=True)


# -- swarm ledger ----------------------------------------------------------------

def test_swarm_refusals():
    led = SwarmLedger()
    a = Agent("concord-grok", "Concord", "grok", "Alfonso")
    led.register(a)
    with pytest.raises(SwarmRefusal, match="already registered"):
        led.register(a)
    with pytest.raises(SwarmRefusal, match="unknown agent"):
        led.record(Outcome(agent_id="ghost", mission_id="M", stage="s", accepted=True,
                           grade="internal", reviewer_id="check:x", at=utc(2026, 10, 1)))
    with pytest.raises(SwarmRefusal, match="unknown grade"):
        led.record(Outcome(agent_id="concord-grok", mission_id="M", stage="s", accepted=True,
                           grade="glowing", reviewer_id="check:x", at=utc(2026, 10, 1)))
    with pytest.raises(Refusal, match="negative"):
        led.contribution_plan("M", -1)


# -- durable store ---------------------------------------------------------------

def test_store_refuses_unknown_ops_and_corrupt_ledgers(tmp_path):
    path = tmp_path / "l.jsonl"
    store = UATStore(str(path))
    with pytest.raises(ValueError, match="unknown op"):
        store.execute("launch", {})
    store.execute("open_mission", _contract())
    with pytest.raises(MissionRefusal):                        # refused writes leave no line
        store.execute("open_mission", _contract())
    assert len(path.read_text().splitlines()) == 1
    path.write_text(path.read_text() * 2)                      # a duplicated event
    with pytest.raises(RuntimeError, match="corrupt at line 2"):
        UATStore(str(path))


def test_store_cli_refuses_without_writing(tmp_path, capsys):
    db = str(tmp_path / "l.jsonl")
    assert uat_store.main(["--db", db, "status"]) == 0
    assert uat_store.main(["--db", db, "decide", '{"mission_id": "nope"}']) == 1
    assert '"refused"' in capsys.readouterr().out
    assert (tmp_path / "l.jsonl").read_text() == ""            # the refusal wrote no event


def test_every_store_op_round_trips_through_the_ledger(tmp_path):
    """Hand-offs, grants, effects, collections and reads all replay from disk."""
    path = str(tmp_path / "l.jsonl")
    store = UATStore(path, clock=lambda: NOW)
    ex = store.execute
    for a in (("concord-grok", "Concord", "grok", "Alfonso"), ("veritas-claude", "Veritas", "claude", "UAT")):
        ex("register_agent", dict(zip(("agent_id", "slot", "lineage", "principal"), a)))
    ex("open_mission", _contract())
    m = "M-SYN-001"
    for state in ("SCOPED", "AUTHORIZED", "READY", "RUNNING"):
        ex("transition", {"mission_id": m, "state": state, "by": "Concord"})
    ex("claim", {"mission_id": m, "bot": "Concord", "artifact_version": 0})
    ex("save_artifact", {"mission_id": m, "bot": "Concord", "artifact_ref": "a.md"})
    ex("handoff", {"mission_id": m, "artifact_ref": "a.md", "artifact_version": 1,
                   "from_bot": "Concord", "to_bot": "Daedalus", "outcome": "o",
                   "requested_action": "build", "acceptance_criterion": "c"})
    ex("respond_handoff", {"mission_id": m, "bot": "Daedalus", "accept": False, "reason": "no price"})
    ex("authorize_effect", {"mission_id": m, "action": "draft", "by": "Concord"})
    with pytest.raises(MissionRefusal, match="absent permission"):
        ex("authorize_effect", {"mission_id": m, "action": "send", "by": "Concord"})
    ex("record_effect_result", {"mission_id": m, "action": "draft", "status": "confirmed", "by": "Veritas",
                                "postcondition": "the file is there and its hash matches"})
    ex("record_collection", {"mission_id": m, "by": "Aurelius", "amount_usd": 25, "evidence_ref": "stripe:test",
                             "synthetic": True})
    ex("record_outcome", {"agent_id": "concord-grok", "mission_id": m, "stage": "offer",
                          "accepted": True, "grade": "independent", "reviewer_id": "veritas-claude"})
    reread = UATStore(path)                                    # everything replays from disk
    assert reread.record.missions[m].spent_usd == 0
    now = {"now": NOW.isoformat()}
    assert reread.execute("route", {"mission_id": m, "stage": "offer", "slot": "Concord", **now})["ok"]
    assert reread.execute("tier", {"agent_id": "concord-grok", "stage": "offer", **now})["ok"]
    assert "Concord" in reread.execute("slot_review", now)["result"]
    plan = reread.execute("contribution_plan", {"mission_id": m, "distributable_usd": 100})["result"]
    assert plan["execution_authority"] is False and sum(plan["shares"].values()) == 100


def test_producer_holding_the_claim_cannot_accept():
    rec = ControlRecord()
    m = _running(rec, reviewer="Veritas")
    rec.claim(m.mission_id, "Veritas", 0)                      # reviewer took the producer claim
    with pytest.raises(MissionRefusal, match="own work"):
        rec.review(m.mission_id, "Veritas", claims=[], criteria_met=True)
