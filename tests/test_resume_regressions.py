"""Faults an independent review proved on 2026-12-23. Each one happened before it was fixed."""
import os

import pytest

from src.services.uat_store import UATStore
from src.swarm import RuntimeConfig, ScriptedClient, SwarmRuntime
from src.swarm.capabilities import CapabilityRegistry
from src.swarm.feedback import Knowledge
from tests.test_swarm_runtime import SRC, script


class Died(BaseException):
    pass


def ideas(*names, **kw):
    base = kw.pop("base", None) or script(**kw)

    def respond(system, task):
        if "ROLE: Prometheus" not in system:
            return base(system, task)
        return {"opportunities": [{"name": n, "one_liner": n, "buyer": "c", "recurring_paid_problem": "p",
                                   "edge": "e", "why_now": "n", "evidence": SRC} for n in names]}
    return respond


def cycle(tmp_path, respond, run="c1", **cfg):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    rt = SwarmRuntime(store, [ScriptedClient("claude", respond)], RuntimeConfig(out_dir=str(tmp_path / "out"), **cfg))
    return store, rt.run_cycle(run, "f")


def die_at(monkeypatch, when, tmp_path, respond, **kw):
    real = UATStore.execute

    def execute(self, op, args):
        if when(op, args):
            raise Died
        return real(self, op, args)
    with monkeypatch.context() as m:
        m.setattr(UATStore, "execute", execute)
        with pytest.raises(Died):
            cycle(tmp_path, respond, **kw)


@pytest.mark.parametrize("a, b", [
    ("Warranty claim filing and audits for small dental clinics", "Warranty claim filing and audits for small dental labs"),
    ("Warranty claim filing and audits for small independent dental clinics", "Warranty claim filing and audits for small independent dental labs")])
def test_two_ideas_with_the_same_long_start_keep_their_own_verdicts(a, b, tmp_path, monkeypatch):
    respond, run = ideas(a, b, dead=("dental clinics",)), "cycle-20261223-120000"
    die_at(monkeypatch, lambda op, x: op == "open_mission" and x["mission_id"].startswith("rehearsal"), tmp_path, respond, run=run)
    store, out = cycle(tmp_path, respond, run)
    decided = {k: m.decision for k, m in store.record.missions.items() if not k.startswith("rehearsal")}
    assert sorted(decided.values()) == ["KILL", "VALIDATE"]
    assert out["ranked_go"] == [k for k, v in decided.items() if v == "VALIDATE"]


def test_an_idea_named_twice_is_one_mission(tmp_path):
    _, out = cycle(tmp_path, ideas("Audit Prep Kits", "Audit Prep Kits"))
    assert out["missions"] == out["ranked_go"] == ["c1:audit-prep-kits"]


def test_a_refuted_claim_is_recognised_by_the_name_of_the_idea(tmp_path):
    store, _ = cycle(tmp_path, ideas("Provider Enrollment Due Date Tracker"))
    assert store.record.missions["c1:provider-enrollment-due-date-tracker"].decision == "RECONFIGURE"


def test_a_resume_does_not_restore_a_hold_a_person_released(tmp_path):
    def held(system, task):
        if "ROLE: Aegis" in system and "Audit" in task and "Offer:" in task:
            return {"flags": [{"issue": "licence", "blocking": True, "requires_counsel": True, "source_url": "", "scope": "venture"}], "notes": ""}
        return script()(system, task)
    respond = ideas("Audit Prep Kits", "Grant Briefs", base=held)
    store, out = cycle(tmp_path, respond, max_model_calls=12)
    assert out["stopped"] and store.lifecycle.ventures["audit-prep-kits"].posture == "held"
    store.execute("set_posture", {"venture_id": "audit-prep-kits", "posture": "active", "by": "external:counsel",
                                  "reason": "cleared"})
    store, _ = cycle(tmp_path, respond)
    assert store.lifecycle.ventures["audit-prep-kits"].posture == "active"


def test_a_rehearsal_killed_while_collecting_is_reported(tmp_path, monkeypatch):
    die_at(monkeypatch, lambda op, x: op == "record_collection", tmp_path, ideas("Audit Prep Kits"))
    _, out = cycle(tmp_path, ideas("Audit Prep Kits"))
    assert [r["interrupted"] for r in out["rehearsals"]] == ["DELIVERED"]


def test_rerunning_a_finished_cycle_keeps_the_founders_queue(tmp_path):
    _, first = cycle(tmp_path, ideas("Audit Prep Kits"))
    with open(first["brief_path"]) as fh:
        brief = fh.read()
    _, again = cycle(tmp_path, ideas("Audit Prep Kits"))
    with open(again["brief_path"]) as fh:
        assert fh.read() == brief and "[contact]" in brief
    assert again["ranked_go"] == first["ranked_go"] and again["spent_usd"] == 0


def test_the_scout_is_credited_once_even_if_the_run_died_after_it(tmp_path, monkeypatch):
    die_at(monkeypatch, lambda op, _x: op == "open_mission", tmp_path, ideas("Audit Prep Kits"))
    store, _ = cycle(tmp_path, ideas("Audit Prep Kits"))
    assert [o.stage for o in store.swarm.outcomes].count("scout") == 1


def test_a_failed_write_leaves_no_trace_and_stops_that_journal(tmp_path, monkeypatch):
    def full(_fd):
        raise OSError(28, "No space left on device")
    store = UATStore(str(tmp_path / "l.jsonl"))
    registry = CapabilityRegistry(str(tmp_path / "c.jsonl"))
    known = Knowledge(str(tmp_path))
    fact = {"kind": "negative", "idea": "x", "reasons": []}
    agent = {"agent_id": "a", "slot": "Logos", "lineage": "x"}
    writes = [(str(tmp_path / "l.jsonl"), lambda: store.execute("register_agent", agent)),
              (known.path, lambda: known._append([fact])),
              (str(tmp_path / "c.jsonl"), lambda: registry._append({"op": "retain", "capability": {"capability_id": "a"}}))]
    for path, write in writes:
        with monkeypatch.context() as m:
            m.setattr("src.services.journal.os.fsync", full)
            with pytest.raises(OSError):
                write()
        assert os.path.getsize(path) == 0
        with pytest.raises(RuntimeError, match="reopen"):
            write()
