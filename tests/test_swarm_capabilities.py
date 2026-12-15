"""Capability retention tests: what one rehearsal leaves, the next one reuses.

The registry is append-only and replayable, every SOP is hashed, a tampered
file is not reused, and a rehearsal can never mark its own output as
externally verified.
"""
import json
import os
from datetime import UTC, datetime

import pytest

from src.services.uat_store import UATStore
from src.swarm.capabilities import SOP_KINDS, CapabilityRefusal, CapabilityRegistry
from src.swarm.rehearsal import RehearsalConfig, Segment, rehearse

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
SEGS = (Segment("clinics", 120, 900.0, 150.0, 0.5, 0.6),)


def _opp(name, title):
    return {"name": name, "decision": "GO", "decision_verb": "VALIDATE",
            "offer": {"title": title, "deliverable": "a recredentialing deadline audit",
                      "price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7,
                      "refundable": True},
            "scout": {"buyer": "small medical practices"}}


def _setup(tmp_path):
    out = str(tmp_path / "out")
    return (UATStore(str(tmp_path / "ledger.jsonl")),
            CapabilityRegistry(os.path.join(out, "capabilities.jsonl"), out), out)


def test_rehearsal_retains_five_sops_with_hash_and_provenance(tmp_path):
    store, reg, out = _setup(tmp_path)
    r = rehearse(store, _opp("Deadline Audit", "Credentialing deadline audit"),
                 config=RehearsalConfig(out_dir=out, segments=SEGS), registry=reg, now=NOW)
    caps = [reg.capabilities[c] for c in r["retained_capabilities"]]
    assert sorted(c["kind"] for c in caps) == sorted(SOP_KINDS)
    for c in caps:
        assert c["provenance"] == r["mission_id"]
        assert c["verification"] == "rehearsed"
        assert c["path"].startswith(os.path.join("capabilities", "deadline-audit"))
        assert reg.intact(c)
        assert c["path"].endswith(".v1.md")
    assert "assumptions, not evidence" in reg.read("cap:deadline-audit:pricing_assumptions:v1")


def test_second_similar_rehearsal_reuses_and_records(tmp_path):
    store, reg, out = _setup(tmp_path)
    first = rehearse(store, _opp("Deadline Audit", "Credentialing deadline audit"),
                     config=RehearsalConfig(out_dir=out, segments=SEGS), registry=reg, now=NOW)
    assert first["reused_capabilities"] == []

    reg2 = CapabilityRegistry(os.path.join(out, "capabilities.jsonl"), out)   # next cycle
    second = rehearse(UATStore(str(tmp_path / "ledger.jsonl")),
                      _opp("Dental Deadline Audit", "Recredentialing deadline audit for dentists"),
                      config=RehearsalConfig(out_dir=out, segments=SEGS, seed=3),
                      registry=reg2, now=NOW)
    assert set(second["reused_capabilities"]) == set(first["retained_capabilities"])
    assert second["outreach"]["template_reused"] == "cap:deadline-audit:offer_template:v1"
    log = reg2.reuses_of("cap:deadline-audit:delivery_checklist:v1")
    assert len(log) == 1 and log[0]["mission_id"] == second["mission_id"]

    reg3 = CapabilityRegistry(os.path.join(out, "capabilities.jsonl"), out)   # replayed
    assert len(reg3.reuses) == 1 and reg3.summary()["capabilities"] == 10


def test_unrelated_opportunity_reuses_nothing(tmp_path):
    store, reg, out = _setup(tmp_path)
    rehearse(store, _opp("Deadline Audit", "Credentialing deadline audit"),
             config=RehearsalConfig(out_dir=out, segments=SEGS), registry=reg, now=NOW)
    assert reg.reuse("bakery wholesale bread subscription") == []
    assert reg.reuses == []


def test_versions_never_overwrite(tmp_path):
    reg = CapabilityRegistry(str(tmp_path / "caps.jsonl"), str(tmp_path))
    a = reg.retain("x", "objection_log", "one\n", tags=["alpha", "beta"], mission_id="m1")
    b = reg.retain("x", "objection_log", "two\n", tags=["alpha", "beta"], mission_id="m2")
    assert (a["version"], b["version"]) == (1, 2)
    assert reg.read(a["capability_id"]) == "one\n" and reg.read(b["capability_id"]) == "two\n"
    hits = reg.reuse(["alpha", "beta"])
    assert [h["capability_id"] for h in hits] == [b["capability_id"]]        # latest version


def test_tampered_file_is_not_reused(tmp_path):
    reg = CapabilityRegistry(str(tmp_path / "caps.jsonl"), str(tmp_path))
    c = reg.retain("x", "delivery_checklist", "- [ ] a\n", tags=["alpha", "beta"], mission_id="m")
    with open(os.path.join(str(tmp_path), c["path"]), "w", encoding="utf-8") as fh:
        fh.write("- [ ] something else\n")
    assert reg.reuse(["alpha", "beta"]) == []
    with pytest.raises(CapabilityRefusal, match="sha256"):
        reg.read(c["capability_id"])


def test_rehearsal_never_counts_as_external_verification(tmp_path):
    reg = CapabilityRegistry(str(tmp_path / "caps.jsonl"), str(tmp_path))
    c = reg.retain("x", "offer_template", "Draft\n", tags=["a1b2"], mission_id="rehearsal:x:s0")
    cid = c["capability_id"]
    with pytest.raises(CapabilityRefusal, match="never counts"):
        reg.mark_externally_verified(cid, verifier="external:buyer", evidence_ref="inv-1",
                                     synthetic=True)
    with pytest.raises(CapabilityRefusal, match="external:"):
        reg.mark_externally_verified(cid, verifier="Veritas", evidence_ref="inv-1",
                                     synthetic=False)
    with pytest.raises(CapabilityRefusal, match="non-synthetic"):
        reg.mark_externally_verified(cid, verifier="external:buyer",
                                     evidence_ref="rehearsal:x:s0|ch_test_1", synthetic=False)
    assert reg.capabilities[cid]["verification"] == "rehearsed"
    reg.mark_externally_verified(cid, verifier="external:acme-clinic",
                                 evidence_ref="signed-acceptance-2027-01", synthetic=False)
    again = CapabilityRegistry(str(tmp_path / "caps.jsonl"), str(tmp_path))
    assert again.capabilities[cid]["verification"] == "externally_verified"


def test_refusals_are_not_written(tmp_path):
    path = tmp_path / "caps.jsonl"
    reg = CapabilityRegistry(str(path), str(tmp_path))
    with pytest.raises(CapabilityRefusal):
        reg.retain("x", "not-a-kind", "text", tags=[], mission_id="m")
    with pytest.raises(CapabilityRefusal):
        reg.retain("x", "objection_log", "text", tags=[], mission_id="")
    with pytest.raises(CapabilityRefusal):
        reg.record_reuse("m", ["cap:missing"], ["a"])
    assert not path.exists() or path.read_text() == ""


def test_corrupt_registry_fails_closed(tmp_path):
    path = tmp_path / "caps.jsonl"
    path.write_text(json.dumps({"op": "reuse", "mission_id": "m",
                                "capability_ids": ["cap:ghost"], "query": [], "at": "x"}) + "\n")
    with pytest.raises(RuntimeError, match="corrupt at line 1"):
        CapabilityRegistry(str(path), str(tmp_path))
