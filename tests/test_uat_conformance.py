"""Conformance: #43's code against #15's specification and the Kernel's authority rules.

Each test pins a finding of the 2026-12-15 convergence audit, so a fixed
authority hole cannot quietly reopen.
"""
import json
from datetime import timedelta

import pytest

from src.services.uat_governor import CONSEQUENTIAL_ACTIONS, DECISION_VERB
from src.services.uat_missions import DECISIONS, ControlRecord, Grant, MissionRefusal
from src.services.uat_policy import ACTION_CLASS, CLASSES, GRANTED_ACTIONS, classify
from src.services.uat_store import UATStore
from tests.test_uat_missions import NOW, _contract, _running

# Irreversible actions the audit found admissible with no grant. (transfer_funds, also
# found, is financial: refused without a grant, admissible only under one that names it.)
AUDITED = ("raise_capital", "form_entity", "hire", "issue_equity", "file_legal_document")


def test_one_action_policy_in_kernel_classes():
    assert set(ACTION_CLASS.values()) <= set(CLASSES)
    assert CONSEQUENTIAL_ACTIONS == GRANTED_ACTIONS      # governor and mission record agree
    assert set(DECISION_VERB.values()) <= set(DECISIONS)


@pytest.mark.parametrize("action", sorted(GRANTED_ACTIONS) + ["launch_rocket", "transfer_funds"])
def test_external_and_unknown_actions_refused_without_a_grant(action):
    rec = ControlRecord()
    m = _running(rec)
    with pytest.raises(MissionRefusal):
        rec.authorize_effect(m.mission_id, action, now=NOW)


@pytest.mark.parametrize("action", AUDITED)
def test_audited_actions_refused_even_with_a_broad_grant(action):
    rec = ControlRecord()
    grant = Grant("G", frozenset(ACTION_CLASS), NOW + timedelta(days=1), 1e9)
    m = _running(rec, grant=grant)
    with pytest.raises(MissionRefusal, match="irreversible"):
        rec.authorize_effect(m.mission_id, action, amount_usd=50_000, now=NOW)


def test_internal_work_needs_no_grant():
    rec = ControlRecord()
    m = _running(rec)
    assert rec.authorize_effect(m.mission_id, "draft", now=NOW)["execution_authority"] is False


def test_killed_or_parked_missions_admit_no_effect():
    rec = ControlRecord()
    m = _running(rec)
    rec.decide(m.mission_id, "KILL", "Hegemony", "refuted")
    with pytest.raises(MissionRefusal, match="no effect is admissible"):
        rec.authorize_effect(m.mission_id, "draft", now=NOW)


def test_store_refuses_self_issued_grants(tmp_path):
    store = UATStore(str(tmp_path / "l.jsonl"))
    grant = {"grant_id": "G", "actions": ["spend"], "expires_at": "2099-01-01T00:00:00+00:00",
             "cash_cap_usd": 1e9}
    with pytest.raises(MissionRefusal, match="cannot mint authority"):
        store.execute("open_mission", _contract(grant=grant))
    assert (tmp_path / "l.jsonl").read_text() == ""


def test_names_are_not_identity():
    rec = ControlRecord()
    m = _running(rec)
    for name in ("Alfonso", "Strategos"):
        with pytest.raises(MissionRefusal, match="does not own"):
            rec.transition(m.mission_id, "BLOCKED", by=name)


def test_commit_needs_real_collected_cash():
    rec = ControlRecord()
    m = _running(rec, synthetic=False, mission_id="M-REAL")
    rec.transition(m.mission_id, "REVIEW", by=m.owner)
    rec.review(m.mission_id, "Veritas", claims=[{"claim": "c", "evidence": ["e"]}], criteria_met=True)
    with pytest.raises(MissionRefusal, match="external evidence"):
        rec.decide(m.mission_id, "COMMIT", "Hegemony", "accepted internally")
    rec.record_collection(m.mission_id, 500, "bank:stmt-123", synthetic=False)
    assert rec.decide(m.mission_id, "COMMIT", "Hegemony", "paid").decision == "COMMIT"


def test_rehearsal_cash_never_earns_commit():
    rec = ControlRecord()
    m = _running(rec)                                    # synthetic mission
    rec.transition(m.mission_id, "REVIEW", by=m.owner)
    rec.review(m.mission_id, "Veritas", claims=[{"claim": "c", "evidence": ["e"]}], criteria_met=True)
    rec.record_collection(m.mission_id, 500, "sim:charge-1", synthetic=True)
    with pytest.raises(MissionRefusal, match="external evidence"):
        rec.decide(m.mission_id, "COMMIT", "Hegemony", "rehearsal went well")


def _ledger(tmp_path):
    path = tmp_path / "l.jsonl"
    s = UATStore(str(path))
    s.execute("open_mission", _contract())
    s.execute("transition", {"mission_id": "M-SYN-001", "state": "SCOPED", "by": "Concord"})
    s.execute("transition", {"mission_id": "M-SYN-001", "state": "AUTHORIZED", "by": "Concord"})
    return path, s


def test_edited_ledger_line_is_detected(tmp_path):
    path, _ = _ledger(tmp_path)
    lines = path.read_text().splitlines()
    event = json.loads(lines[1])
    event["args"]["by"] = "Aegis"                         # rewrite history
    lines[1] = json.dumps(event, sort_keys=True)
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(RuntimeError, match="hash chain broken"):
        UATStore(str(path))


@pytest.mark.parametrize("damage", ["delete", "reorder"])
def test_deleted_or_reordered_events_are_detected(tmp_path, damage):
    path, _ = _ledger(tmp_path)
    lines = path.read_text().splitlines()
    lines = lines[:1] + lines[2:] if damage == "delete" else [lines[0], lines[2], lines[1]]
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(RuntimeError, match="hash chain broken"):
        UATStore(str(path))


def test_two_writers_keep_one_chain(tmp_path):
    path, first = _ledger(tmp_path)
    second = UATStore(str(path))
    second.execute("transition", {"mission_id": "M-SYN-001", "state": "READY", "by": "Concord"})
    first.execute("transition", {"mission_id": "M-SYN-001", "state": "RUNNING", "by": "Concord"})
    assert UATStore(str(path)).record.missions["M-SYN-001"].state == "RUNNING"


def test_kill_switch_stops_ledger_writes(tmp_path, monkeypatch):
    path, s = _ledger(tmp_path)
    monkeypatch.setenv("UAT_SWARM_PAUSED", "1")
    with pytest.raises(MissionRefusal, match="PAUSED"):
        s.execute("transition", {"mission_id": "M-SYN-001", "state": "READY", "by": "Concord"})
    assert s.execute("status", {})["ok"]                 # reads still work
    assert classify("draft") == "internal_write"
