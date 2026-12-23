"""Faults nobody scripted, at moments nobody chose. What must hold regardless?

Each seed runs one cycle through the real runtime, ledger and governor while the
process dies between or inside writes, the disk fills, the model goes away or
answers in the wrong shape, and a second process takes over. Synthetic throughout.
"""
import json
import os
import random

import pytest

from src.services.uat_store import UATStore
from src.swarm import ModelError, RuntimeConfig, ScriptedClient, SwarmRuntime
from tests.test_swarm_runtime import script


class Died(BaseException):
    """The process is gone: nothing after this line runs, not even cleanup that catches Exception."""


def _cycle(base):
    store = UATStore(str(base / "ledger.jsonl"))
    return lambda client: SwarmRuntime(store, [client], RuntimeConfig(out_dir=str(base / "out"))).run_cycle("c1", "focus")


def _verdicts(base):
    return {k: (m.state, m.decision) for k, m in UATStore(str(base / "ledger.jsonl")).record.missions.items()}


def _survive(base, seed, monkeypatch):
    rng, answer, real, seen = random.Random(seed), script(dead=("Dead Idea",)), os.fsync, []
    calm = [False]

    def model(system, task):
        roll = 1 if calm[0] else rng.random()
        if roll < .08:
            seen.append("outage")
            raise ModelError("model unavailable")
        if roll < .14:
            seen.append("died thinking")
            raise Died
        return answer(system, task)

    def fsync(fd):
        roll = 1 if calm[0] else rng.random()
        if roll < .03:
            seen.append("died writing")
            size = os.fstat(fd).st_size
            os.ftruncate(fd, max(size - rng.randint(0, 60), 0) if rng.random() < .5 else size)
            raise Died
        if roll < .05:
            seen.append("disk full")
            raise OSError(28, "No space left on device")
        return real(fd)
    monkeypatch.setattr(os, "fsync", fsync)
    for attempt in range(40):
        calm[0] = attempt == 39 or attempt > 25
        try:
            out = _cycle(base)(ScriptedClient("claude", model))
            assert out["execution_authority"] is False
            break
        except (Died, OSError, ModelError):
            continue                                            # a new process starts over from disk
    monkeypatch.undo()
    return seen


@pytest.mark.parametrize("seed", range(40))
def test_no_fault_changes_the_outcome_or_the_record(seed, tmp_path, monkeypatch):
    _cycle(tmp_path / "calm")(ScriptedClient("claude", script(dead=("Dead Idea",))))
    base = tmp_path / "storm"
    faults = _survive(base, seed, monkeypatch)
    want = _verdicts(tmp_path / "calm")
    for mission, got in _verdicts(base).items():
        # An outage may block a mission, openly. Nothing may leave one unfinished and unmentioned.
        blocked = got == ("BLOCKED", None) and "outage" in faults
        assert got == want[mission] or blocked or mission.startswith("rehearsal:"), (mission, got, faults)
    assert {k for k in want if not k.startswith("rehearsal:")} <= set(_verdicts(base)), faults
    events = [json.loads(line) for line in (base / "ledger.jsonl").read_text(encoding="utf-8").splitlines(True)
              if line.endswith("\n")]                              # an unacknowledged tail is not a record
    decided = [e["args"]["mission_id"] for e in events if e["op"] == "decide"]
    assert len(decided) == len(set(decided)), faults              # decided once each, never twice
    outcomes = [(e["args"]["mission_id"], e["args"]["stage"]) for e in events if e["op"] == "record_outcome"
                and not e["args"]["mission_id"].endswith(":scout")]
    assert len(outcomes) == len(set(outcomes)), faults            # and nobody is credited twice
    retired = [e for e in events if e["op"] == "retire_venture"]
    assert len(retired) == ("c1:dead-idea" in decided), faults
    assert not [e for e in events if e["op"] == "authorize_effect"]
    assert all(e["args"]["synthetic"] is True for e in events if e["op"] == "record_collection")
    kept = list((base / "out").rglob("*.json"))
    assert all(json.loads(p.read_text(encoding="utf-8")) is not None for p in kept)   # no half-written file
