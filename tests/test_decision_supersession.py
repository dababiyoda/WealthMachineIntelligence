"""WealthMachine's receiving leg: a reversed decision revises the recommendation, invalidates its assumptions
and stops the venture cell, while an unrelated lineage is untouched."""
import json
import secrets

import pytest

from adapters import bridge_transport as bt
from adapters import supersession_inbox as si

LINEAGE = "pilot:00000000000a"
ECON = {"fee_cents": 50000, "buyer_net_cents": 120000, "eligible": 3}


@pytest.fixture
def organ(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIIMENTE_BRIDGE_KEY_KERNEL", secrets.token_hex(32))
    monkeypatch.setenv("UNIIMENTE_BRIDGE_KEY_WEALTHMACHINE", secrets.token_hex(32))
    monkeypatch.setenv("UNIIMENTE_SUPERSESSION_STATE", str(tmp_path / "inbox.jsonl"))
    monkeypatch.setenv("UNIIMENTE_CONSTITUTION_HASH", "sha256:" + "0" * 64)
    monkeypatch.setenv("UNIIMENTE_LEGAL_PRINCIPAL", "alfonso_lopez")
    from src.services import decision_supersession as ds
    return ds


def message(rev, verdict, deps, lineage=LINEAGE, economics=ECON):
    body = {"schema": si.SCHEMA, "supersession_id": si.supersession_id(lineage, rev, "wealthmachine"),
            "lineage": lineage, "recipient": "wealthmachine", "reason": "economics changed",
            "decision": {"id": f"{lineage}:d{rev}", "verdict": verdict, "basis_digest": "sha256:00",
                         "revision": rev, "economics": economics},
            "superseded": None if rev == 1 else {"id": f"{lineage}:d{rev - 1}", "verdict": "PROPOSE"},
            "dependents": deps, "provenance": {"mission_id": "m"},
            "authority": {"authority_created": False, "financial_authority": False}}
    raw = json.dumps(body, sort_keys=True).encode()
    return bt.build_headers(raw, identity="kernel", schema_version=si.WIRE_VERSION, recipient="wealthmachine",
                            operation=si.OPERATION, trace_id=lineage[:64],
                            idempotency_key=body["supersession_id"][7:39]), raw


def receive(ds, headers, raw):
    inbox = ds.open_inbox()
    try:
        return json.loads(inbox.receive(headers, raw, lambda b: ds.apply(b, inbox))["body"])
    finally:
        inbox.close()


def deps(disposition):
    return [{"id": f"recommendation:{LINEAGE}", "kind": "recommendation", "disposition": "revised"},
            {"id": "outreach-1", "kind": "outreach", "disposition": disposition},
            {"id": "prep-1", "kind": "delivery_prep", "disposition": "suspended" if disposition != "stands"
             else "stands"}]


def test_reversal_revises_the_recommendation_and_invalidates_assumptions(organ):
    ds = organ
    receive(ds, *message(1, "PROPOSE", deps("stands")))
    inbox = ds.open_inbox()
    try:
        assert ds.may_proceed(inbox, "outreach-1", LINEAGE, f"{LINEAGE}:d1")[0]
    finally:
        inbox.close()
    ack = receive(ds, *message(2, "WALK_AWAY", deps("cancelled"), economics={**ECON, "eligible": 0}))
    assert ack["status"] == "applied" and ack["authority_created"] is False
    inbox = ds.open_inbox()
    try:
        rec = ds.recommendation(inbox, LINEAGE)
        assert rec["verdict"] == "WALK_AWAY" and rec["revised_from"] == "PROPOSE"
        a = inbox.disposition_of(f"assumptions:{LINEAGE}")
        assert a["disposition"] == "revised" and a["values"]["expected_fee_revenue_cents"] == 0
        assert a["invalidated"]["expected_fee_revenue_cents"] == 50000
        ok, why = ds.may_proceed(inbox, "outreach-1", LINEAGE, f"{LINEAGE}:d2")
        assert not ok and "cancelled" in why
        ok, why = ds.may_proceed(inbox, "outreach-1", LINEAGE, f"{LINEAGE}:d1")   # a stale basis
        assert not ok and "superseded" in why
        assert not ds.may_proceed(inbox, "outreach-1", "pilot:unknown", "x")[0]    # unknown basis: withheld
    finally:
        inbox.close()


def test_an_unrelated_lineage_is_untouched(organ):
    ds = organ
    other = "pilot:00000000000b"
    receive(ds, *message(1, "PROPOSE", [{"id": "outreach-b", "kind": "outreach", "disposition": "stands"}],
                         lineage=other))
    receive(ds, *message(1, "PROPOSE", deps("stands")))
    receive(ds, *message(2, "WALK_AWAY", deps("cancelled")))
    inbox = ds.open_inbox()
    try:
        assert ds.may_proceed(inbox, "outreach-b", other, f"{other}:d1")[0]
    finally:
        inbox.close()


def test_duplicate_stale_and_conflicting_messages(organ):
    ds = organ
    h, raw = message(2, "WALK_AWAY", deps("cancelled"))
    assert receive(ds, h, raw)["status"] == "applied"
    assert receive(ds, h, raw)["status"] == "duplicate"
    assert receive(ds, *message(1, "PROPOSE", deps("stands")))["status"] == "stale_ignored"
    with pytest.raises(si.SupersessionError):
        receive(ds, *message(2, "WALK_AWAY", deps("suspended")))
    with pytest.raises(bt.BridgeSecurityError):
        receive(ds, h, raw.replace(b"WALK_AWAY", b"PROPOSE__"))
