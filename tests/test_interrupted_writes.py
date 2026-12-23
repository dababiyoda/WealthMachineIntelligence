"""A crash, a full disk or a shortened file never costs the record, and never forges it."""
import json
import os
from pathlib import Path

import pytest

from src.services import uat_store
from src.services.uat_store import UATStore
from src.swarm.capabilities import CapabilityRegistry
from src.swarm.feedback import Knowledge

AGENT = {"slot": "Concord", "lineage": "claude"}


def agent(name):
    return {**AGENT, "agent_id": name}


def ledger(tmp_path, n=2):
    path = str(tmp_path / "l.jsonl")
    s = UATStore(path)
    for i in range(n):
        s.execute("register_agent", agent(f"a{i}"))
    return path, s


def test_a_crash_at_any_byte_of_an_append_loses_only_that_append(tmp_path):
    path, _ = ledger(tmp_path)
    raw = Path(path).read_bytes()
    first = raw.index(b"\n") + 1
    for cut in range(first + 1, len(raw)):                      # every way the last line can be cut short
        with open(path, "wb") as fh:
            fh.write(raw[:cut])
        s = UATStore(path)
        assert set(s.swarm.agents) == {"a0"}
        assert os.path.getsize(path) == cut                     # opening only reads
        if cut % 40 == 0:
            s.execute("register_agent", agent("later"))
            assert set(UATStore(path).swarm.agents) == {"a0", "later"}
            with open(path + ".torn", "rb") as torn:
                assert torn.read().endswith(raw[first:cut] + b"\n")


def test_a_finished_line_that_was_edited_is_still_corruption(tmp_path):
    path, _ = ledger(tmp_path)
    raw = Path(path).read_bytes()
    with open(path, "wb") as fh:
        fh.write(raw.replace(b'"a1"', b'"zz"'))
    with pytest.raises(RuntimeError, match="corrupt"):
        UATStore(path)


def test_after_a_failed_write_the_store_refuses_until_reopened(tmp_path, monkeypatch):
    path, s = ledger(tmp_path)

    def full(_fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(uat_store.os, "fsync", full)
    with pytest.raises(OSError):
        s.execute("register_agent", agent("uncertain"))
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="reopen"):
        s.execute("register_agent", agent("after"))
    again = UATStore(path)                                      # the file, not memory, says what happened
    again.execute("register_agent", agent("after"))
    assert "after" in UATStore(path).swarm.agents


def test_events_removed_under_an_open_store_are_noticed(tmp_path):
    path, s = ledger(tmp_path)
    raw = Path(path).read_bytes()
    with open(path, "wb") as fh:
        fh.write(raw[:raw.index(b"\n") + 1])
    with pytest.raises(RuntimeError, match="removed"):
        s.execute("register_agent", agent("next"))


def test_the_knowledge_journal_survives_an_interrupted_append(tmp_path):
    def seed(i):
        return {"kind": "seed", "refinement_id": i}
    k = Knowledge(str(tmp_path))
    k._append([seed("one")])
    with open(k.path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(seed("two"))[:-3])
    again = Knowledge(str(tmp_path))
    assert set(again.seeds) == {"one"}
    again._append([seed("three")])
    assert set(Knowledge(str(tmp_path)).seeds) == {"one", "three"}


def test_a_half_written_capability_does_not_cost_the_others(tmp_path):
    path = str(tmp_path / "capabilities.jsonl")
    keep = CapabilityRegistry(path).retain("a", "objection_log", "x", tags=["t"], mission_id="m")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"op": "retain", "capab')
    new = CapabilityRegistry(path).retain("b", "objection_log", "y", tags=["t"], mission_id="m")
    assert set(CapabilityRegistry(path).capabilities) == {keep["capability_id"], new["capability_id"]}
