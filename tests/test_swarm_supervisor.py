"""Supervisor: crash, restart, budget, outage, kill switch, single instance, SIGTERM.

In-process tests drive Supervisor.tick(); subprocess tests run the real entry
point (`python -m src.swarm.supervisor`) with the scripted client factory in
tests/swarm_fixtures.py and kill it for real.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.services.uat_store import UATStore
from src.swarm import ModelError, RuntimeConfig, ScriptedClient
from src.swarm.supervisor import (
    EXIT_INCOMPLETE,
    EXIT_LOCKED,
    EXIT_OK,
    EXIT_RESOURCES,
    InstanceLock,
    Supervisor,
    main,
)
from tests.test_swarm_runtime import script

ROOT = Path(__file__).resolve().parents[1]


def _sup(tmp_path, clients, **cfg):
    return Supervisor(ledger_path=str(tmp_path / "ledger.jsonl"), state_dir=str(tmp_path / "out"),
                      focus="clinics", clients_factory=lambda: clients,
                      config=RuntimeConfig(out_dir=str(tmp_path / "out"), **cfg), min_free_mb=1)


def _status(tmp_path):
    return UATStore(str(tmp_path / "ledger.jsonl")).execute("status", {})


class Crash(Exception):
    pass


@pytest.mark.uat_eval("EVAL-IDEMP-001")
def test_crash_mid_cycle_then_restart_resumes_same_run_without_repaying(tmp_path):
    calls = []
    healthy = script(dead=("Dead Idea",))
    crash = {"armed": True}

    def respond(system, task):
        role = system.split("ROLE: ", 1)[1].split(" ", 1)[0]
        if crash["armed"] and role == "Logos" and "Dead Idea" in task:
            crash["armed"] = False
            raise Crash("simulated process death in the second mission")
        calls.append((role, task[:40]))
        return healthy(system, task)

    client = ScriptedClient("local", respond)
    with pytest.raises(Crash):
        _sup(tmp_path, [client]).tick()
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    run_id = st["run_id"]
    assert st["status"] == "crashed"
    assert _status(tmp_path)["result"]["missions"][f"{run_id}:dead-idea"]["state"] == "RUNNING"
    first = list(calls)

    # restart: a new supervisor (and store) reading the same files
    assert _sup(tmp_path, [client]).tick() == EXIT_OK
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st["run_id"] == run_id and st["resumed"] and st["status"] == "complete"
    assert st["resuming_interrupted_missions"] == [f"{run_id}:dead-idea"]
    resumed = calls[len(first):]
    assert not any(r == "Prometheus" for r, _ in resumed)            # scout not repaid
    assert not any("Audit Prep Kits" in t for _, t in resumed)        # finished mission not repaid
    missions = _status(tmp_path)["result"]["missions"]
    assert missions[f"{run_id}:audit-prep-kits"]["decision"] == "VALIDATE"
    assert missions[f"{run_id}:dead-idea"]["decision"] is not None   # finished, not left RUNNING
    assert missions[f"{run_id}:grant-briefs"]["decision"] == "VALIDATE"


def test_budget_exhausted_stops_cleanly_then_resumes_after_reset(tmp_path):
    client = ScriptedClient("local", script(), cost_usd=1.0)
    assert _sup(tmp_path, [client], cycle_budget_usd=10.0).tick() == EXIT_INCOMPLETE
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st["status"] == "incomplete" and "budget" in st["last_event"]
    first_calls = len(client.calls)
    assert first_calls == 10
    assert _sup(tmp_path, [client], cycle_budget_usd=10.0).tick() == EXIT_OK
    st2 = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st2["run_id"] == st["run_id"] and st2["status"] == "complete"
    assert client.calls[first_calls:].count("Prometheus") == 0
    assert len(client.calls) - first_calls == 8                       # only the third mission


def test_model_outage_during_scout_is_incomplete_not_a_crash(tmp_path):
    def down(system, task):
        raise ModelError("local model server unavailable: connection refused")
    assert _sup(tmp_path, [ScriptedClient("local", down)]).tick() == EXIT_INCOMPLETE
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st["status"] == "incomplete" and "unavailable" in st["last_event"]
    client = ScriptedClient("local", script())
    assert _sup(tmp_path, [client]).tick() == EXIT_OK                 # server back: same run id
    assert json.loads((tmp_path / "out" / "supervisor-state.json").read_text())["run_id"] == st["run_id"]


def test_restart_reads_identical_status(tmp_path):
    _sup(tmp_path, [ScriptedClient("local", script(dead=("Dead Idea",)))]).tick()
    before = _status(tmp_path)
    out = subprocess.run([sys.executable, "-m", "src.swarm", "--db", str(tmp_path / "ledger.jsonl"),
                          "status"], cwd=ROOT, capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == before                           # a new process agrees


@pytest.mark.uat_eval("EVAL-KILL-001")
def test_kill_switch_respected(tmp_path, monkeypatch):
    client = ScriptedClient("local", script())
    monkeypatch.setenv("UAT_SWARM_PAUSED", "1")
    assert _sup(tmp_path, [client]).tick() == EXIT_OK
    assert client.calls == [] and not (tmp_path / "ledger.jsonl").exists()


def test_resource_guard_refuses_low_disk(tmp_path):
    sup = _sup(tmp_path, [ScriptedClient("local", script())])
    sup.min_free_mb = 1e12
    assert sup.tick() == EXIT_RESOURCES
    assert "refused" in json.loads((tmp_path / "out" / "supervisor-state.json").read_text())["last_event"]


def test_heartbeat_and_rss_recorded(tmp_path):
    _sup(tmp_path, [ScriptedClient("local", script())]).tick()
    hb = json.loads((tmp_path / "out" / "supervisor-heartbeat.json").read_text())
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert hb["phase"] == "cycle_end" and hb["model_calls"] > 0 and hb["peak_rss_kb"] > 0
    assert st["history"][-1]["peak_rss_kb"] > 0 and st["execution_authority"] is False


def test_second_instance_refused(tmp_path, capsys):
    held = InstanceLock(str(tmp_path / "out" / "supervisor.lock"))
    assert held.acquire()
    try:
        code = main(["--focus", "f", "--once", "--db", str(tmp_path / "l.jsonl"),
                     "--state-dir", str(tmp_path / "out"),
                     "--client-factory", "tests.swarm_fixtures:scripted"])
        assert code == EXIT_LOCKED
        assert "another supervisor" in capsys.readouterr().out
    finally:
        held.release()


def _child(tmp_path, *extra, env=None):
    e = dict(os.environ, UAT_FIXTURE_LOG=str(tmp_path / "calls.log"), PYTHONPATH=str(ROOT),
             **(env or {}))
    e.pop("UAT_SWARM_PAUSED", None)
    return subprocess.Popen([sys.executable, "-m", "src.swarm.supervisor", "--focus", "clinics",
                             "--db", str(tmp_path / "ledger.jsonl"), "--state-dir",
                             str(tmp_path / "out"), "--min-free-mb", "1",
                             "--client-factory", "tests.swarm_fixtures:scripted", *extra],
                            cwd=ROOT, env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)


def test_hard_kill_then_restart_in_a_real_process(tmp_path):
    env = {"UAT_FIXTURE_CRASH_AT": "12", "UAT_FIXTURE_CRASH_MARK": str(tmp_path / "crashed")}
    p = _child(tmp_path, "--once", env=env)
    p.communicate(timeout=60)
    assert p.returncode == 9                                          # os._exit: no cleanup ran
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st["status"] == "running"                                  # left as the dead process saw it
    calls_before = (tmp_path / "calls.log").read_text().splitlines()
    p = _child(tmp_path, "--once", env=env)
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, err
    st2 = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st2["run_id"] == st["run_id"] and st2["status"] == "complete"
    calls = (tmp_path / "calls.log").read_text().splitlines()
    assert calls.count("Prometheus") == 1                             # scout paid once in total
    assert len(st2["resuming_interrupted_missions"]) == 1             # the cut-off mission is finished
    assert len(calls) - len(calls_before) > 8                         # untouched mission + the cut-off one
    ours = {k: m for k, m in _status(tmp_path)["result"]["missions"].items()
            if k.startswith(st2["run_id"] + ":")}
    assert ours and all(m["decision"] for m in ours.values())


def test_sigterm_exits_cleanly_with_state_saved(tmp_path):
    p = _child(tmp_path, "--interval", "3600", env={"UAT_FIXTURE_SLEEP": "0.3"})
    log = tmp_path / "calls.log"
    deadline = time.time() + 30
    while time.time() < deadline and (not log.exists() or len(log.read_text().splitlines()) < 3):
        time.sleep(0.1)
    p.send_signal(signal.SIGTERM)
    out, err = p.communicate(timeout=30)
    assert p.returncode == 0, err
    st = json.loads((tmp_path / "out" / "supervisor-state.json").read_text())
    assert st["status"] == "incomplete" and "stop requested" in st["last_event"]
    assert "exited cleanly" in st["last_signal"]
    # the lock is free again: a new instance can take over and resume the same run
    p = _child(tmp_path, "--once")
    p.communicate(timeout=60)
    assert p.returncode == 0
    assert json.loads((tmp_path / "out" / "supervisor-state.json").read_text())["run_id"] == st["run_id"]


@pytest.mark.parametrize("state", ["PROPOSED", "SCOPED", "AUTHORIZED", "READY"])
def test_a_mission_cut_off_before_it_started_is_finished_not_shelved(tmp_path, state):
    order = ["PROPOSED", "SCOPED", "AUTHORIZED", "READY"]
    sup = _sup(tmp_path, [ScriptedClient("claude", script())])
    store = UATStore(sup.ledger_path)
    store.execute("open_mission", {
        "mission_id": "r1:audit-prep-kits", "venture_id": "audit-prep-kits", "owner": "Logos",
        "reviewer": "Veritas", "bounded_outcome": "x", "active_bottleneck": "x",
        "acceptance_criteria": "x", "deadline": "2027-01-01T00:00:00+00:00"})
    for step in order[1:order.index(state) + 1]:
        store.execute("transition", {"mission_id": "r1:audit-prep-kits", "state": step, "by": "Logos"})
    assert sup.recover(store, "r1") == ["r1:audit-prep-kits"]
    sup.save(run_id="r1", status="crashed", attempts=1)
    assert sup.tick() == 0
    assert UATStore(sup.ledger_path).record.missions["r1:audit-prep-kits"].decision == "VALIDATE"
