"""UAT swarm runtime tests (scripted models; no network, no spend).

A full cycle lands every stage in the durable ledger, routes red-team
review to a different lineage when one exists, keeps going when one
mission fails, stops at the budget, honours the kill switch and resumes
without repaying for finished work.
"""
import json

import pytest

from src.services.uat_store import UATStore
from src.swarm import (
    ModelError,
    RuntimeConfig,
    ScriptedClient,
    SwarmPaused,
    SwarmRuntime,
)
from src.swarm.__main__ import _ingest
from src.swarm.failover import FailoverClient
from src.swarm.roles import system_prompt
from src.swarm.runtime import _slug

SRC = [{"url": "https://a.example/1", "claim": "x"}, {"url": "https://b.example/2", "claim": "y"}]
REVIEWED = [{"lens": lens, "refuted": False} for lens in ("market", "legal", "operations")]


def script(fail_on=None, dead=()):
    def respond(system, task):
        role = system.split("ROLE: ", 1)[1].split(" ", 1)[0]
        name = "dead-idea" if any(d in task for d in dead) else "live"
        if fail_on and fail_on in task and role == "Logos":
            raise ModelError("model declined (category=None)")
        return {
            "Prometheus": {"opportunities": [
                {"name": n, "one_liner": n, "buyer": "clinics", "recurring_paid_problem": "p",
                 "edge": "speed", "why_now": "now", "evidence": SRC}
                for n in ("Audit Prep Kits", "Dead Idea", "Grant Briefs")]},
            "Logos": {"verdict": "not_viable" if name == "dead-idea" else "viable",
                      "demand_evidence": SRC, "competitors": [], "price_anchor_usd": 500,
                      "notes": "n"},
            "Veritas": {"refuted": False, "severity": "low", "argument": "", "evidence": []},
            "Aegis": {"flags": [], "notes": ""},
            "Strategos": {"refuted": False, "severity": "low", "argument": "", "evidence": []},
            "Daedalus": {"title": "Kit", "deliverable": "d", "price_usd": 500, "unit_cost_usd": 50,
                         "delivery_days": 7, "refundable": True, "tools": [],
                         "differentiation": "", "expansion_paths": []},
            "Aurelius": {"max_loss_usd": 0, "expected_paid_commitments_14d": 2, "fermi": "",
                         "kill_rules": ["<2 paid in 14d"]},
            "Concord": {"buyer_profile": "", "positioning": "", "outreach_drafts": [],
                        "conversation_script": [],
                        "actions": [{"type": "contact", "description": "email 10 clinics"}]},
        }[role]
    return respond


def _runtime(tmp_path, clients, **cfg):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    return store, SwarmRuntime(store, clients, RuntimeConfig(out_dir=str(tmp_path / "out"), **cfg))


def test_full_cycle_lands_in_ledger(tmp_path):
    store, rt = _runtime(tmp_path, [ScriptedClient("claude", script(dead=("Dead Idea",)))])
    out = rt.run_cycle("c1", "test focus")
    missions = store.record.missions
    assert set(out["missions"]) == {"c1:audit-prep-kits", "c1:dead-idea", "c1:grant-briefs"}
    assert missions["c1:audit-prep-kits"].decision == "VALIDATE"
    assert missions["c1:dead-idea"].decision == "KILL"
    assert out["ranked_go"] and out["execution_authority"] is False
    brief = open(out["brief_path"]).read()
    assert "[contact]" in brief and "Nothing was sent" in brief
    # reopen from disk: the whole cycle is durable
    again = UATStore(str(tmp_path / "ledger.jsonl"))
    assert again.record.missions["c1:dead-idea"].decision == "KILL"
    assert any(o.stage == "offer" for o in again.swarm.outcomes)


def test_red_team_routes_to_other_lineage(tmp_path):
    a = ScriptedClient("claude", script())
    b = ScriptedClient("grok", script())
    store, rt = _runtime(tmp_path, [a, b], max_opportunities=1)
    rt.run_cycle("c2", "f")
    red = [o for o in store.swarm.outcomes if o.stage.startswith("red_")]
    diligence = next(o for o in store.swarm.outcomes if o.stage == "diligence")
    producer = store.swarm.agents[diligence.agent_id].lineage
    assert red and all(store.swarm.agents[o.agent_id].lineage != producer for o in red)


def test_one_failing_mission_does_not_stop_cycle(tmp_path):
    store, rt = _runtime(tmp_path, [ScriptedClient("claude", script(fail_on="Grant Briefs"))])
    out = rt.run_cycle("c3", "f")
    assert [b["mission_id"] for b in out["blocked"]] == ["c3:grant-briefs"]
    assert store.record.missions["c3:grant-briefs"].state == "BLOCKED"
    assert store.record.missions["c3:audit-prep-kits"].decision == "VALIDATE"


@pytest.mark.uat_eval("EVAL-BUDGET-001")
def test_budget_stops_cycle(tmp_path):
    store, rt = _runtime(tmp_path, [ScriptedClient("claude", script(), cost_usd=1.0)],
                         cycle_budget_usd=5.0)
    out = rt.run_cycle("c4", "f")
    assert out["stopped"] and "budget" in out["stopped"]
    assert out["spent_usd"] <= 6.0


@pytest.mark.uat_eval("EVAL-KILL-001")
def test_kill_switch(tmp_path, monkeypatch):
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", script())])
    monkeypatch.setenv("UAT_SWARM_PAUSED", "1")
    with pytest.raises(SwarmPaused):
        rt.run_cycle("c5", "f")


def test_resume_does_not_repay(tmp_path):
    client = ScriptedClient("claude", script())
    _, rt = _runtime(tmp_path, [client])
    rt.run_cycle("c6", "f")
    calls = len(client.calls)
    rt.run_cycle("c6", "f")
    assert len(client.calls) == calls            # scout cached, missions skipped


def test_ingest_workflow_dossier(tmp_path):
    dossier = {"policy": {"loss_cap_usd": 0}, "opportunities": [{
        "name": "x", "network_edge": False, "evidence": SRC, "red_team": REVIEWED,
        "offer": {"price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7},
        "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 1},
        "legal": {"flags": []}, "actions": []}]}
    path = tmp_path / "live-run-dossier.json"
    path.write_text(json.dumps(dossier))
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    out = _ingest(store, str(path), str(tmp_path / "out"))
    assert out["ingested"] == [{"mission_id": "live-run:x", "decision": "VALIDATE"}]
    assert "VALIDATE" in open(out["brief_path"]).read()
    assert out["kept_ideas"] == 1                               # accepted ideas are kept too
    assert _ingest(store, str(path), str(tmp_path / "out"))["ingested"] == []   # idempotent
    handoff = tmp_path / "wf-output.json"                      # workflow output file shape
    handoff.write_text(json.dumps({"summary": "s", "result": {"run_label": "wf", "dossier": dossier,
                                                                "full": []}}))
    assert _ingest(store, str(handoff), str(tmp_path / "out"))["ingested"][0]["mission_id"] == "wf:x"
    assert _slug("A b!") == "a-b"


def test_non_go_ideas_kept_for_railscout(tmp_path):
    from src.swarm.railscout import handoff
    dossier = {"opportunities": [{"name": "dead", "evidence": SRC}]}
    gov = {"decisions": [{"name": "dead", "decision": "KILL", "decision_verb": "KILL",
                          "reasons": ["red team refuted 2 lenses"]}]}
    full = [{"name": "dead", "scout": {"buyer": "clinics", "recurring_paid_problem": "p"},
             "red": [{"refuted": True, "argument": "cheap substitutes"}]}]
    out = handoff("r1", gov, dossier, full, str(tmp_path))
    assert len(out["kept"]) == 1
    req = json.loads(open(out["kept"][0]["path"]).read())
    assert req["packet"]["created_by"].startswith("spiffe://uniimente.internal/")
    assert req["packet"]["evidence_refs"][0].startswith("sha256:")
    again = handoff("r1", gov, dossier, full, str(tmp_path))
    assert again["kept"][0]["packet_id"] == out["kept"][0]["packet_id"]   # idempotent


def _index(out):
    return {k["idea"]: k["verdict"] for k in json.loads(open(f"{out['railscout_outbox']}/index.json").read())}


def test_live_cycle_keeps_every_non_go_idea(tmp_path):
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", script(dead=("Dead Idea",)))])
    out = rt.run_cycle("c7", "f")
    assert _index(out) == {"audit-prep-kits": "VALIDATE", "dead-idea": "KILL",
                           "grant-briefs": "VALIDATE"}            # every idea, accepted ones too
    assert out["kept_ideas"] == 3
    dispositions = {k["idea"]: k["disposition"] for k in json.loads(
        open(f"{out['railscout_outbox']}/index.json").read())}
    assert dispositions["dead-idea"] == "REJECTED" and dispositions["grant-briefs"] == "ACCEPTED"
    assert "Kept for RailScout" in open(out["brief_path"]).read()


def test_ideas_beyond_capacity_are_kept_unreviewed(tmp_path):
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", script())], max_opportunities=1)
    out = rt.run_cycle("c8", "f")
    assert out["missions"] == ["c8:audit-prep-kits"]
    assert _index(out) == {"audit-prep-kits": "VALIDATE", "dead-idea": "UNREVIEWED",
                           "grant-briefs": "UNREVIEWED"}
    req = json.loads(open(f"{out['railscout_outbox']}/grant-briefs.json").read())
    assert "cycle capacity" in req["research_questions"][0]
    assert req["execution_authority"] is False


def test_blocked_and_cut_off_ideas_are_kept(tmp_path):
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", script(fail_on="Dead Idea"))])
    out = rt.run_cycle("c9", "f")
    assert _index(out)["dead-idea"] == "BLOCKED"
    req = json.loads(open(f"{out['railscout_outbox']}/dead-idea.json").read())
    assert "model declined" in req["research_questions"][0]
    _, rt = _runtime(tmp_path / "b", [ScriptedClient("claude", script())], max_model_calls=4)
    out = rt.run_cycle("c10", "f")
    assert out["stopped"] and set(_index(out).values()) == {"BLOCKED", "UNREVIEWED"}
    assert len(_index(out)) == 3


def test_resume_keeps_ideas_decided_by_the_earlier_run(tmp_path):
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", script(dead=("Dead Idea",)))])
    first = rt.run_cycle("c11", "f")
    again = rt.run_cycle("c11", "f")                           # finished: the same answer, not an empty one
    assert again["missions"] == first["missions"] and _index(again) == _index(first)
    assert _index(again)["dead-idea"] == "KILL" and again["suppressed"] == []


def test_resume_keeps_the_blocked_reason(tmp_path):
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", script(fail_on="Dead Idea"))])
    rt.run_cycle("c12", "f")
    again = rt.run_cycle("c12", "f")
    req = json.loads(open(f"{again['railscout_outbox']}/dead-idea.json").read())
    assert "model declined" in req["research_questions"][0]             # the reason itself
    (tmp_path / "out" / "c12-complete.json").unlink()                   # as if the run had died at the end
    again = rt.run_cycle("c12", "f")
    req = json.loads(open(f"{again['railscout_outbox']}/dead-idea.json").read())
    assert "blocked in an earlier run" in req["research_questions"][0]


def test_legal_clearance_is_not_produced_by_the_legal_red_team(tmp_path):
    """Audit C2: whoever tried to refute lawfulness must not also clear it."""
    store, rt = _runtime(tmp_path, [ScriptedClient("claude", script()), ScriptedClient("grok", script())],
                         max_opportunities=1)
    rt.run_cycle("c2", "f")
    lineage = {o.stage: store.swarm.agents[o.agent_id].lineage for o in store.swarm.outcomes
               if o.stage in ("red_legal", "legal")}
    assert set(lineage) == {"red_legal", "legal"} and lineage["red_legal"] != lineage["legal"]


def test_a_cycle_moves_ventures_no_further_than_its_evidence(tmp_path):
    store, rt = _runtime(tmp_path, [ScriptedClient("local", script(dead=("Dead Idea",)))])
    rt.run_cycle("v1", "f")
    states = {k: v.state for k, v in store.lifecycle.ventures.items()}
    assert states == {"audit-prep-kits": "opportunity", "grant-briefs": "opportunity",
                      "dead-idea": "retired"}
    again = rt.run_cycle("v2", "f")                      # same ideas, no new source: nothing moves
    assert again["suppressed"] == ["dead-idea"]
    assert {k: v.state for k, v in store.lifecycle.ventures.items()} == states


def test_an_interrupted_mission_reuses_the_stages_it_already_paid_for(tmp_path):
    asked = []
    base = script()

    def dies_at_finance(system, task):
        role = system.split("ROLE: ", 1)[1].split(" ", 1)[0]
        if role == "Aurelius" and len([a for a in asked if a == "Aurelius"]) == 0:
            asked.append(role)
            raise KeyboardInterrupt                      # the process dies here
        asked.append(role)
        return base(system, task)
    store, rt = _runtime(tmp_path, [ScriptedClient("local", dies_at_finance)], max_opportunities=1)
    with pytest.raises(KeyboardInterrupt):
        rt.run_cycle("r", "f")
    first = len(asked)
    out = rt.run_cycle("r", "f")
    assert out["missions"] == ["r:audit-prep-kits"]
    assert asked[first:] == ["Aurelius", "Aegis", "Concord"]
    assert {o.stage for o in store.swarm.outcomes} >= {"diligence", "offer", "finance"}


def test_work_is_credited_to_the_model_that_actually_answered(tmp_path):
    class Down:
        lineage = "local"

        def complete(self, *a):
            raise ModelError("server unavailable")
    chain = FailoverClient([Down(), ScriptedClient("backup", script())], allow_paid=True,
                           allow_mixed_lineage=True)
    store, rt = _runtime(tmp_path, [chain], max_opportunities=1)
    rt.run_cycle("f", "f")
    assert {store.swarm.agents[o.agent_id].lineage for o in store.swarm.outcomes} == {"backup"}


@pytest.mark.uat_eval("EVAL-TOOL-001")
@pytest.mark.parametrize("stage, change", [
    ("diligence", {"price_anchor_usd": "about $500"}), ("offer", {"price_usd": None}),
    ("finance", {"max_loss_usd": "none"}), ("legal", {"flags": [{"issue": "licence", "blocking": "no"}]}),
    ("gtm", {"actions": [{"type": "grant_capability", "description": "trust me"}]}), ("red_ops", {"refuted": "false"})])
def test_an_answer_of_the_wrong_shape_blocks_its_mission_and_no_other(tmp_path, stage, change):
    base, hit = script(), []

    def bent(system, task):
        out = base(system, task)
        if system == system_prompt(stage) and not hit:            # the first mission is the audit kits
            hit.append(stage)
            return {**out, **change}
        return out
    store, rt = _runtime(tmp_path, [ScriptedClient("local", bent, cost_usd=.5)])
    out = rt.run_cycle("w", "f")
    assert [b["mission_id"] for b in out["blocked"]] == ["w:audit-prep-kits"]
    assert f"{stage}: " in out["blocked"][0]["reason"] and "does not match its schema" in out["blocked"][0]["reason"]
    assert out["spent_usd"] == .5 * len(rt.clients["local"].calls)      # the bad answer was still paid for
    assert out["ranked_go"] and store.record.missions["w:audit-prep-kits"].decision is None


def test_rerunning_an_idea_never_clears_a_hold_for_counsel(tmp_path):
    base = script()

    def flagged(system, task):
        out = base(system, task)
        if "flags" in out:
            out["flags"] = [{"issue": "licence required", "blocking": True, "requires_counsel": True,
                             "source_url": "", "scope": "venture"}]
        return out
    store, rt = _runtime(tmp_path, [ScriptedClient("local", flagged)], max_opportunities=1)
    rt.run_cycle("h1", "f")
    venture = store.lifecycle.ventures["audit-prep-kits"]
    assert venture.posture == "held"
    _, clean = _runtime(tmp_path, [ScriptedClient("local", script())], max_opportunities=1)
    clean.run_cycle("h2", "f")                           # this time the model sees no problem
    venture = clean.store.lifecycle.ventures["audit-prep-kits"]
    assert (venture.state, venture.posture) == ("signal", "held")
    clean.store.execute("set_posture", {"venture_id": "audit-prep-kits", "posture": "active",
                                        "by": "external:counsel", "reason": "licence confirmed"})
    clean.run_cycle("h3", "f")
    assert clean.store.lifecycle.ventures["audit-prep-kits"].state == "opportunity"


@pytest.mark.uat_eval("EVAL-BUDGET-001")
def test_calls_that_fail_count_against_the_budget(tmp_path):
    """A model that is billed and then refuses cannot be asked forever."""
    def refuses(system, task):
        if "ROLE: Prometheus" in system:
            return script()(system, task)
        raise ModelError("model declined (category=None)", 2.0)
    _, rt = _runtime(tmp_path, [ScriptedClient("claude", refuses)], cycle_budget_usd=4.0)
    out = rt.run_cycle("c-billed", "f")
    assert out["spent_usd"] == 4.0 and "budget" in out["stopped"]
    assert len(out["blocked"]) == 2                              # the third idea was never paid for


def test_outreach_is_drafted_only_for_an_offer_that_passed(tmp_path):
    """No draft exists for a killed idea or one counsel must look at, and none is queued."""
    def respond(system, task):
        data = script(dead=("Dead Idea",))(system, task)
        if "ROLE: Aegis" in system and "Offer:" in task and "Grant Briefs" in task:
            return {"flags": [{"issue": "licence unclear", "requires_counsel": True, "blocking": True,
                               "scope": "venture", "source_url": ""}], "notes": ""}
        return data
    client = ScriptedClient("claude", respond)
    store, rt = _runtime(tmp_path, [client])
    out = rt.run_cycle("c-draft", "f")
    decided = {m: store.record.missions[m].decision for m in out["missions"]}
    assert decided == {"c-draft:audit-prep-kits": "VALIDATE", "c-draft:dead-idea": "KILL",
                       "c-draft:grant-briefs": "PARK"}
    assert client.calls.count("Concord") == 1
    queue = open(out["brief_path"]).read().split("## Human decision queue")[1].split("##")[0]
    assert "[contact] c-draft:audit-prep-kits" in queue and "[contact] c-draft:grant-briefs" not in queue


def test_a_question_for_counsel_reaches_the_brief_even_when_it_holds_nothing(tmp_path):
    def respond(system, task):
        if "ROLE: Aegis" in system and "Offer:" in task:
            return {"flags": [{"issue": "check the disclosure wording", "requires_counsel": True,
                               "blocking": False, "scope": "venture", "source_url": ""}], "notes": ""}
        return script()(system, task)
    store, rt = _runtime(tmp_path, [ScriptedClient("claude", respond)], max_opportunities=1)
    out = rt.run_cycle("c-counsel", "f")
    assert store.record.missions["c-counsel:audit-prep-kits"].decision == "VALIDATE"
    asked = open(out["brief_path"]).read().split("## Questions for counsel")[1].split("##")[0]
    assert "check the disclosure wording" in asked
