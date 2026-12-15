"""UAT's side of the RailScout loop (scripted models; no network, no spend).

The model here is honest: diligence cites only sources present in its
brief. So an idea with one source is killed by the governor's two-source
rule, and only a refinement that brings a second real source can change
the next cycle's decision. That is the causal claim under test.
"""
import copy
import json
import os
import re
import uuid

import pytest

from src.services.uat_store import UATStore
from src.swarm import RuntimeConfig, ScriptedClient, SwarmRuntime
from src.swarm.feedback import Knowledge, consume_returns, delivery_status, sha256

A = {"url": "https://agency.example.gov/report", "claim": "clinics fail audits"}
B = {"url": "https://journal.example.org/study", "claim": "audit prep is a recurring cost"}
C = {"url": "https://trade.example.com/survey", "claim": "clinics pay for audit help"}


def honest(ideas):
    def respond(system, task):
        role = system.split("ROLE: ", 1)[1].split(" ", 1)[0]
        cited = [e for e in (A, B, C) if e["url"] in task]
        return {
            "Prometheus": {"opportunities": ideas},
            "Logos": {"verdict": "viable", "demand_evidence": cited, "competitors": [],
                      "price_anchor_usd": 500, "notes": "n"},
            "Veritas": {"refuted": False, "severity": "low", "argument": "", "evidence": []},
            "Aegis": ({"refuted": False, "severity": "low", "argument": "", "evidence": []}
                      if "Diligence" in task else {"flags": [], "notes": ""}),
            "Strategos": {"refuted": False, "severity": "low", "argument": "", "evidence": []},
            "Daedalus": {"title": "Kit", "deliverable": "d", "price_usd": 500, "unit_cost_usd": 50,
                         "delivery_days": 7, "refundable": True, "tools": [],
                         "differentiation": "", "expansion_paths": []},
            "Aurelius": {"max_loss_usd": 0, "expected_paid_commitments_14d": 2, "fermi": "",
                         "kill_rules": ["<2 paid in 14d"]},
            "Concord": {"buyer_profile": "", "positioning": "", "outreach_drafts": [],
                        "conversation_script": [], "actions": []},
        }[role]
    return respond


def idea(name, *evidence):
    return {"name": name, "one_liner": name, "buyer": "clinics", "recurring_paid_problem": "audits",
            "edge": "speed", "why_now": "now", "evidence": list(evidence)}


def _rt(tmp_path, ideas, returns=None, **cfg):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    out = str(tmp_path / "out")
    return SwarmRuntime(store, [ScriptedClient("local", honest(ideas))],
                        RuntimeConfig(out_dir=out, railscout_returns_dir=returns, **cfg)), out


def _message(out, run, name):
    with open(os.path.join(out, "railscout-outbox", run, f"{name}.json")) as fh:
        return json.load(fh)


def refinement(msg, extra_evidence, passed=True):
    """What RailScout returns: the same idea with one more real source."""
    seed = dict(msg["opportunity"], evidence=msg["opportunity"]["evidence"] + extra_evidence,
                lineage={"parent_message_id": msg["message_id"]})
    packet = dict(copy.deepcopy(msg["packet"]),
                  packet_id=str(uuid.uuid5(uuid.NAMESPACE_URL, msg["message_id"])),
                  created_by="spiffe://uniimente.internal/railscout/refinery")
    return {"message_type": "railscout.refinement.v1",
            "refinement_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, msg["message_id"])),
            "source_message_id": msg["message_id"], "source_sha256": sha256(msg),
            "source_disposition": msg["disposition"],
            "stages": [], "mechanisms": [{"mechanism_id": "m1", "name": "audit-evidence pooling",
                                          "causal_primitive": "shared proof", "source_idea": msg["idea"],
                                          "transferable_to": ["compliance"]}],
            "negative_evidence": [], "candidates": [],
            "validation": {"checks": [], "passed": passed},
            "strengthened_opportunity": seed if passed else None,
            "strengthened_packet": packet if passed else None,
            "improvement": {"addressed_blockers": msg["reasons"], "unresolved_blockers": [],
                            "new_evidence": extra_evidence},
            "execution_authority": False}


def _put(returns, ref):
    os.makedirs(returns, exist_ok=True)
    with open(os.path.join(returns, f"{ref['refinement_id']}.json"), "w") as fh:
        json.dump(ref, fh)


def test_refinement_changes_the_next_decision(tmp_path):
    returns = str(tmp_path / "returns")
    rt, out = _rt(tmp_path, [idea("Audit Prep", A)], returns)
    first = rt.run_cycle("r1", "f")
    msg = _message(out, "r1", "audit-prep")
    assert msg["disposition"] == "REJECTED" and "distinct sources" in msg["reasons"][0]
    assert "at least two independent sources" in msg["reconsider_when"][0]

    _put(returns, refinement(msg, [B]))
    rt2 = SwarmRuntime(rt.store, rt.clients and list(rt.clients.values()),
                       RuntimeConfig(out_dir=out, railscout_returns_dir=returns))
    second = rt2.run_cycle("r2", "f")
    assert second["railscout_feedback"]["accepted"][0]["seeded"]
    assert second["seeded"] == ["r2:audit-prep"]
    decided = rt.store.record.missions
    assert decided["r1:audit-prep"].decision == "KILL"
    assert decided["r2:audit-prep"].decision == "VALIDATE"         # the refined idea now passes
    lineage = _message(out, "r2", "audit-prep")["provenance"]["lineage"]
    assert lineage == msg["message_id"]                          # provenance back to the rejection
    assert first["ranked_go"] == [] and second["ranked_go"] == ["r2:audit-prep"]
    third = rt2.run_cycle("r3", "f")
    assert third["seeded"] == []                                 # a seed is used once


def test_known_dead_end_is_suppressed_not_repaid(tmp_path):
    tasks, inner = [], honest([idea("Audit Prep", A)])
    client = ScriptedClient("local", lambda system, task: (tasks.append(task), inner(system, task))[1])
    rt = SwarmRuntime(UATStore(str(tmp_path / "ledger.jsonl")), [client],
                      RuntimeConfig(out_dir=str(tmp_path / "out")))
    out = rt.config.out_dir
    rt.run_cycle("r1", "f")
    calls = len(client.calls)
    again = rt.run_cycle("r2", "f")
    assert again["suppressed"] == ["audit-prep"] and again["missions"] == []
    assert len(client.calls) == calls + 1                       # only the scout call was paid
    assert _message(out, "r2", "audit-prep")["disposition"] == "SUPPRESSED"
    assert "Known dead ends" in tasks[-1] and "audit-prep" in tasks[-1]


def test_new_evidence_reopens_a_dead_end(tmp_path):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    out = str(tmp_path / "out")
    SwarmRuntime(store, [ScriptedClient("local", honest([idea("Audit Prep", A)]))],
                 RuntimeConfig(out_dir=out)).run_cycle("r1", "f")
    again = SwarmRuntime(store, [ScriptedClient("local", honest([idea("Audit Prep", A, C)]))],
                         RuntimeConfig(out_dir=out)).run_cycle("r2", "f")
    assert again["suppressed"] == [] and store.record.missions["r2:audit-prep"].decision == "VALIDATE"


@pytest.mark.parametrize("mutate,reason", [
    (lambda r: r.update(message_type="other"), "not a railscout"),
    (lambda r: r.update(execution_authority=True), "execution authority"),
    (lambda r: r.update(source_message_id="never-sent"), "never sent"),
    (lambda r: r.update(source_sha256="0" * 64), "source hash"),
    (lambda r: r["strengthened_packet"].pop("pain_owner"), "Kernel-valid"),
    (lambda r: r["strengthened_opportunity"].update(evidence=[A]), "fewer than two"),
])
def test_untrustworthy_refinements_are_rejected(tmp_path, mutate, reason):
    returns = str(tmp_path / "returns")
    rt, out = _rt(tmp_path, [idea("Audit Prep", A)])
    rt.run_cycle("r1", "f")
    ref = refinement(_message(out, "r1", "audit-prep"), [B])
    mutate(ref)
    _put(returns, ref)
    report = consume_returns(out, returns)
    assert report["accepted"] == [] and reason in report["rejected"][0]["reason"]
    assert Knowledge(out).pending_seeds() == []                 # nothing learned from it


def test_duplicate_and_conflicting_redelivery(tmp_path):
    returns = str(tmp_path / "returns")
    rt, out = _rt(tmp_path, [idea("Audit Prep", A)])
    rt.run_cycle("r1", "f")
    ref = refinement(_message(out, "r1", "audit-prep"), [B])
    _put(returns, ref)
    assert len(consume_returns(out, returns)["accepted"]) == 1
    assert len(consume_returns(out, returns)["duplicate"]) == 1      # redelivery is harmless
    ack = json.load(open(os.path.join(out, "railscout-return-acks", f"{ref['refinement_id']}.json")))
    assert ack["status"] == "duplicate" and ack["sha256"] == sha256(ref)
    ref["improvement"]["addressed_blockers"] = ["something else"]
    _put(returns, ref)
    assert "conflict" in consume_returns(out, returns)["rejected"][0]["reason"]
    assert len(Knowledge(out).pending_seeds()) == 1


def test_failed_validation_teaches_but_does_not_seed(tmp_path):
    returns = str(tmp_path / "returns")
    rt, out = _rt(tmp_path, [idea("Audit Prep", A)])
    rt.run_cycle("r1", "f")
    _put(returns, refinement(_message(out, "r1", "audit-prep"), [], passed=False))
    report = consume_returns(out, returns)
    assert report["accepted"] == [{"refinement_id": report["accepted"][0]["refinement_id"],
                                   "seeded": False}]
    k = Knowledge(out)
    assert k.pending_seeds() == [] and "m1" in k.mechanisms


def test_delivery_status_tracks_acks_and_tampering(tmp_path):
    rt, out = _rt(tmp_path, [idea("Audit Prep", A), idea("Grant Briefs", A, B)])
    rt.run_cycle("r1", "f")
    acks = tmp_path / "acks"
    acks.mkdir()
    msg = _message(out, "r1", "audit-prep")
    (acks / f"{msg['message_id']}.json").write_text(json.dumps(
        {"message_id": msg["message_id"], "sha256": sha256(msg), "status": "accepted"}))
    status = delivery_status(out, str(acks))
    assert status["sent"] == 2 and status["acknowledged"] == 1 and len(status["awaiting"]) == 1
    (acks / f"{msg['message_id']}.json").write_text(json.dumps(
        {"message_id": msg["message_id"], "sha256": "f" * 64, "status": "accepted"}))
    assert delivery_status(out, str(acks))["problems"][0]["problem"].startswith("ack hash")


def test_corrupt_knowledge_journal_refuses(tmp_path):
    rt, out = _rt(tmp_path, [idea("Audit Prep", A)])
    rt.run_cycle("r1", "f")
    path = os.path.join(out, "knowledge", "journal.jsonl")
    with open(path, "a") as fh:
        fh.write("{not json\n")
    with pytest.raises(RuntimeError, match="corrupt at line 2"):
        Knowledge(out)
    assert re.search(r"audit-prep", open(path).read())
