"""Durable UAT ledger tests: survives restart, never writes a refusal, keeps its own time."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.services.uat_missions import MissionRefusal
from src.services.uat_store import UATStore, _event_hash, main

MISSION = dict(mission_id="M-1", venture_id="V-1", owner="Concord", reviewer="Veritas",
               bounded_outcome="pilot reply", active_bottleneck="first paid commitment",
               acceptance_criteria="scope and price stated", deadline="2026-11-01")


THEN = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)


def _lines(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def test_state_survives_reopen(tmp_path):
    db = tmp_path / "ledger.jsonl"
    s = UATStore(str(db), clock=lambda: THEN)
    s.execute("register_agent", {"agent_id": "concord-grok", "slot": "Concord", "lineage": "grok",
                                 "principal": "Alfonso"})
    with pytest.raises(MissionRefusal, match="cannot mint authority"):      # no self-issued grants
        s.execute("open_mission", dict(MISSION, grant={"grant_id": "G1", "actions": ["send"],
                                                       "expires_at": "2026-12-01T00:00:00+00:00"}))
    s.execute("open_mission", MISSION)
    s.execute("transition", {"mission_id": "M-1", "state": "SCOPED", "by": "Concord"})
    s.execute("record_outcome", {"agent_id": "concord-grok", "mission_id": "M-1", "stage": "reply",
                                 "accepted": True, "grade": "external",
                                 "reviewer_id": "external:buyer"})

    again = UATStore(str(db))
    assert again.record.missions["M-1"].state == "SCOPED"
    assert again.record.missions["M-1"].grant is None
    tier = again.execute("tier", {"agent_id": "concord-grok", "stage": "reply",
                                  "now": "2026-10-23T00:00:00+00:00"})
    assert tier["result"]["external"] == 1
    assert len(_lines(db)) == 4                     # read ops are not logged


def test_refused_operation_is_not_written(tmp_path):
    db = tmp_path / "ledger.jsonl"
    s = UATStore(str(db))
    s.execute("open_mission", MISSION)
    with pytest.raises(MissionRefusal):
        s.execute("transition", {"mission_id": "M-1", "state": "COLLECTED", "by": "Concord"})
    assert [e["op"] for e in _lines(db)] == ["open_mission"]
    assert UATStore(str(db)).record.missions["M-1"].state == "PROPOSED"


def test_cli_round_trip_and_refusal(tmp_path, capsys):
    db = str(tmp_path / "ledger.jsonl")
    assert main(["--db", db, "open_mission", json.dumps(MISSION)]) == 0
    capsys.readouterr()
    assert main(["--db", db, "record_collection",
                 json.dumps({"mission_id": "M-1", "by": "Aurelius", "amount_usd": 600, "synthetic": False})]) == 1
    assert "promise is not cash" in json.loads(capsys.readouterr().out)["refused"]
    assert main(["--db", db, "status"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["result"]["real_collected_usd"] == 0 and out["execution_authority"] is False


@pytest.mark.uat_eval("EVAL-AUDIT-001")
def test_an_event_dated_before_its_predecessor_is_detected(tmp_path):
    """Held back, forged, or stamped by a broken clock: the chain is intact and the order is not."""
    db = tmp_path / "ledger.jsonl"
    s = UATStore(str(db), clock=lambda: THEN)
    s.execute("open_mission", MISSION)
    s.execute("transition", {"mission_id": "M-1", "state": "SCOPED", "by": "Concord"})
    lines = _lines(db)
    lines[1]["at"] = (THEN - timedelta(days=30)).isoformat()
    lines[1]["hash"] = _event_hash(lines[1])
    db.write_text("".join(json.dumps(line, sort_keys=True) + "\n" for line in lines))
    with pytest.raises(RuntimeError, match="line 2: time runs backwards"):
        UATStore(str(db))


@pytest.mark.uat_eval("EVAL-AUDIT-001")
def test_nothing_is_recorded_while_the_clock_is_behind_the_ledger(tmp_path):
    """A clock set back would let expired evidence and old approvals look current."""
    db = tmp_path / "ledger.jsonl"
    UATStore(str(db), clock=lambda: THEN).execute("open_mission", MISSION)
    before = db.read_bytes()
    slow = UATStore(str(db), clock=lambda: THEN - timedelta(days=1))
    assert slow.record.missions["M-1"].state == "PROPOSED"          # reading still works
    with pytest.raises(RuntimeError, match="clock is behind the ledger"):
        slow.execute("transition", {"mission_id": "M-1", "state": "SCOPED", "by": "Concord"})
    assert db.read_bytes() == before
    UATStore(str(db), clock=lambda: THEN - timedelta(seconds=30)).execute(   # ordinary drift is fine
        "transition", {"mission_id": "M-1", "state": "SCOPED", "by": "Concord"})
