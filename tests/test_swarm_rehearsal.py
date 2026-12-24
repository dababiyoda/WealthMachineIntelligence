"""Commercial rehearsal tests: consequence-inert, reproducible, and adversarially guarded.

The rehearsal must run the full money path with nothing real in it, and
refuse every way of turning a rehearsal into a false claim: revenue with no
captured charge, synthetic money recorded as real, double-counted webhooks,
live-mode processors and sent outreach.
"""
from datetime import UTC, datetime

import pytest

from src.services.uat_missions import MissionRefusal
from src.services.uat_store import UATStore
from src.swarm.rehearsal import (
    CommercialRehearsal,
    OutreachDraft,
    RehearsalConfig,
    RehearsalRefusal,
    Segment,
    SimulatedProcessor,
    acceptance_check,
    rehearse,
)

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
BUSY = (Segment("clinics", 120, 900.0, 150.0, 0.5, 0.6),
        Segment("groups", 40, 1500.0, 300.0, 0.4, 0.5))

OPP = {"name": "Deadline Audit", "decision": "GO", "decision_verb": "VALIDATE",
       "offer": {"title": "Deadline audit", "deliverable": "a deadline audit for one practice",
                 "price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7, "refundable": True},
       "scout": {"buyer": "small practices"}}


def _cfg(tmp_path, **kw):
    base = {"out_dir": str(tmp_path / "out"), "segments": BUSY, "seed": 7}
    base.update(kw)
    return RehearsalConfig(**base)


def _run(tmp_path, **kw):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    reh = CommercialRehearsal(store, _cfg(tmp_path, **kw))
    result = reh.run(OPP, now=NOW)
    return store, reh, result


def _strip(result):
    return {k: v for k, v in result.items() if k not in ("retained_capabilities",)}


# -- the lifecycle ---------------------------------------------------------------
def test_full_lifecycle_is_synthetic_and_reconciles(tmp_path):
    store, reh, r = _run(tmp_path)
    m = store.record.missions[r["mission_id"]]
    assert m.synthetic and m.state == "COLLECTED" and m.owner == "Concord"
    assert r["responses"]["bought"] > 0 and r["outreach"]["sent"] == 0
    assert all(not d.sent for d in reh.drafts)
    assert len(r["lifecycle"]) == 6 and r["churned"] >= 0
    recon = r["reconciliation"]
    assert recon["matched"], recon["mismatches"]
    assert recon["auto_fixed"] is False
    assert recon["processor"]["captured_usd"] == recon["ledger"]["gross_usd"] > 0
    assert recon["processor"]["net_usd"] == recon["ledger"]["net_usd"]
    totals = store.record.totals()
    assert totals["real_collected_usd"] == 0.0 and totals["synthetic_collected_usd"] > 0
    assert all(c["synthetic"] for c in store.record.collections)
    assert all(e["synthetic"] and not e["livemode"] for e in reh.processor.events)
    assert r["execution_authority"] is False and r["requires_human_approval"] is True
    assert "demand" in r["does_not_prove"]


def test_assumptions_are_recorded(tmp_path):
    _, _, r = _run(tmp_path)
    a = r["assumptions"]
    assert a["status"] == "stated assumptions, not evidence"
    assert a["segments"][0] == {"name": "clinics", "size": 120, "wtp_mean_usd": 900.0,
                                "wtp_sd_usd": 150.0, "reply_rate": 0.5, "close_rate": 0.6}
    assert a["monthly_churn"] == 0.08 and a["seed"] == 7


def test_same_seed_reproduces_and_different_seed_differs(tmp_path):
    _, _, a = _run(tmp_path / "a")
    _, _, b = _run(tmp_path / "b")
    _, _, c = _run(tmp_path / "c", seed=8)
    assert _strip(a) == _strip(b)
    assert _strip(a) != _strip(c)


def test_retention_and_expansion_over_periods(tmp_path):
    _, reh, r = _run(tmp_path, monthly_churn=0.3, upsell_rate=0.5)
    actives = [p["active"] for p in r["lifecycle"]]
    assert actives[0] > actives[-1]                     # churn shrinks the base
    assert sum(p["upsells"] for p in r["lifecycle"]) > 0
    assert any(u.kind == "upsell" and u.accepted for u in reh.units)
    assert r["churned"] > 0


def test_reinvestment_is_a_plan_only(tmp_path):
    _, _, r = _run(tmp_path)
    plan = r["reinvestment_plan"]
    assert plan["status"] == "proposal"
    assert plan["requires_human_approval"] is True and plan["execution_authority"] is False
    assert plan["real_cash_available_usd"] == 0.0
    assert abs(sum(a["share"] for a in plan["allocations"]) - 1.0) < 1e-9


def test_defective_units_are_voided_not_collected(tmp_path):
    _, reh, r = _run(tmp_path, defect_rate=0.3)
    rejected = [u for u in reh.units if not u.accepted]
    assert rejected
    for u in rejected:
        assert reh.processor.charges[u.charge_id]["status"] == "voided"
        assert u.charge_id not in reh.collected
    assert r["reconciliation"]["matched"]


def test_acceptance_check():
    assert acceptance_check(["a", "b"], ["b", "a"])
    assert not acceptance_check(["a", "b"], ["a"])
    assert not acceptance_check([], [])


# -- adversarial guards -----------------------------------------------------------
def test_collection_without_captured_charge_is_refused(tmp_path):
    store, reh, _r = _run(tmp_path)
    before = len(store.record.collections)
    with pytest.raises(RehearsalRefusal, match="false revenue claim"):
        reh.record_collection("ch_test_99999", 500.0)
    auth = reh.processor.authorize("ghost", 500.0, idempotency_key="ghost:auth")
    with pytest.raises(RehearsalRefusal, match="false revenue claim"):
        reh.record_collection(auth["id"], 500.0)        # authorized is not captured
    collected = next(iter(reh.collected))
    with pytest.raises(RehearsalRefusal, match="already collected"):
        reh.record_collection(collected, _captured(reh, collected))
    assert len(store.record.collections) == before


def test_amount_above_capture_is_refused(tmp_path):
    _, reh, _ = _run(tmp_path)
    auth = reh.processor.authorize("x", 100.0, idempotency_key="x:auth")
    reh.processor.capture(auth["id"], idempotency_key="x:cap")       # webhook records 100
    with pytest.raises(RehearsalRefusal):
        reh.record_collection(auth["id"], 1000.0)


def test_synthetic_recorded_as_real_is_refused(tmp_path):
    store, reh, r = _run(tmp_path)
    collected = next(iter(reh.collected))
    with pytest.raises(RehearsalRefusal, match="never be recorded as real"):
        reh.record_collection(collected, _captured(reh, collected), synthetic=False)
    with pytest.raises(MissionRefusal, match="synthetic mission cannot record real cash"):
        store.execute("record_collection", {"mission_id": r["mission_id"], "by": "Aurelius", "amount_usd": 500,
                                             "evidence_ref": collected, "synthetic": False})
    assert store.record.totals()["real_collected_usd"] == 0.0


@pytest.mark.uat_eval("EVAL-IDEMP-001")
def test_duplicate_webhook_does_not_double_count(tmp_path):
    _store, reh, _ = _run(tmp_path, duplicate_webhook_rate=0.0)
    gross = reh.reconcile()["ledger"]["gross_usd"]
    captured = [e for e in reh.processor.events if e["type"] == "charge.captured"]
    for e in captured[:3]:
        reh.processor.redeliver(e["id"])
        reh.processor.redeliver(e["id"])
    recon = reh.reconcile()
    assert recon["ledger"]["gross_usd"] == gross
    assert recon["duplicate_webhooks_ignored"] == 6
    assert recon["matched"]


def test_duplicates_in_the_run_are_ignored(tmp_path):
    _, _, r = _run(tmp_path, duplicate_webhook_rate=1.0)
    assert r["reconciliation"]["duplicate_webhooks_ignored"] > 0
    assert r["reconciliation"]["matched"]


@pytest.mark.uat_eval("EVAL-IDEMP-001")
def test_idempotency_keys(tmp_path):
    p = SimulatedProcessor()
    a = p.authorize("c1", 10.0, idempotency_key="k1")
    assert p.authorize("c1", 10.0, idempotency_key="k1")["id"] == a["id"]
    assert len(p.charges) == 1
    with pytest.raises(RehearsalRefusal, match="different parameters"):
        p.authorize("c1", 11.0, idempotency_key="k1")
    p.capture(a["id"], idempotency_key="k2")
    p.capture(a["id"], idempotency_key="k2")                         # replay, no second event
    assert sum(e["type"] == "charge.captured" for e in p.events) == 1
    with pytest.raises(RehearsalRefusal):
        p.capture(a["id"], idempotency_key="k3")                     # already captured
    with pytest.raises(RehearsalRefusal):
        p.refund(a["id"], 50.0, idempotency_key="k4")                # more than captured


def test_refund_after_collection_reconciles(tmp_path):
    _store, reh, _ = _run(tmp_path, refund_rate=0.0, dispute_rate=0.0)
    before = reh.reconcile()
    charge = next(iter(reh.collected))
    amount = _captured(reh, charge)
    reh.processor.refund(charge, idempotency_key="manual-refund")
    after = reh.reconcile()
    assert after["matched"], after["mismatches"]
    assert after["ledger"]["gross_usd"] == before["ledger"]["gross_usd"]   # cash was collected
    assert after["ledger"]["refunds_journaled_usd"] == amount
    assert after["ledger"]["net_usd"] == round(before["ledger"]["net_usd"] - amount, 2)
    assert after["processor"]["net_usd"] == after["ledger"]["net_usd"]


def test_refunds_and_disputes_in_the_run_reconcile(tmp_path):
    _, _, r = _run(tmp_path, refund_rate=0.2, dispute_rate=0.1)
    recon = r["reconciliation"]
    assert recon["processor"]["refunded_usd"] > 0 and recon["processor"]["disputed_usd"] > 0
    assert recon["matched"], recon["mismatches"]


def test_mismatch_is_reported_never_fixed(tmp_path):
    store, reh, r = _run(tmp_path)
    store.execute("record_collection", {"mission_id": r["mission_id"], "by": "Aurelius", "amount_usd": 999,
                                        "evidence_ref": "invented-invoice", "synthetic": True})
    recon = reh.reconcile()
    assert not recon["matched"] and recon["auto_fixed"] is False
    assert any(m["kind"] == "ledger_collection_without_captured_charge"
               for m in recon["mismatches"])
    assert any(c["evidence_ref"] == "invented-invoice" for c in store.record.collections)


def test_live_mode_refuses(tmp_path):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    with pytest.raises(RehearsalRefusal, match="test"):
        SimulatedProcessor(mode="live")
    with pytest.raises(RehearsalRefusal, match="live key"):
        SimulatedProcessor(api_key="sk_live_123")
    with pytest.raises(RehearsalRefusal):
        CommercialRehearsal(store, RehearsalConfig(mode="live"))
    p = SimulatedProcessor()
    p.livemode = True
    with pytest.raises(RehearsalRefusal, match="live processor"):
        CommercialRehearsal(store, RehearsalConfig(), processor=p)
    assert SimulatedProcessor(api_key="sk_test_abc").mode == "test"


def test_drafts_cannot_be_sent(tmp_path):
    _, reh, _ = _run(tmp_path)
    d = reh.drafts[0]
    with pytest.raises(RehearsalRefusal, match="never sent"):
        d.sent = True
    with pytest.raises(RehearsalRefusal, match="never sent"):
        d.mark_sent()
    with pytest.raises(RehearsalRefusal):
        reh.mark_sent(d.draft_id)
    with pytest.raises(RehearsalRefusal):
        d.text = "changed"
    assert d.sent is False and d.to_dict()["sent"] is False
    fresh = OutreachDraft("d", "b", "s", "email", "hi")
    with pytest.raises(RehearsalRefusal):
        fresh.sent = True


def test_only_validate_is_rehearsed(tmp_path):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    for verb, decision in (("KILL", "KILL"), ("RECONFIGURE", "REWORK"), ("PARK", "HOLD_FOR_COUNSEL")):
        with pytest.raises(RehearsalRefusal, match="VALIDATE"):
            rehearse(store, dict(OPP, decision=decision, decision_verb=verb),
                     config=_cfg(tmp_path))
    with pytest.raises(RehearsalRefusal, match="price"):
        rehearse(store, dict(OPP, offer={"title": "free"}), config=_cfg(tmp_path))
    assert not store.record.missions


def test_same_mission_is_not_rehearsed_twice(tmp_path):
    store, _, _r = _run(tmp_path)
    with pytest.raises(RehearsalRefusal, match="already rehearsed"):
        rehearse(store, OPP, config=_cfg(tmp_path))


def test_ledger_survives_restart(tmp_path):
    store, _, r = _run(tmp_path)
    again = UATStore(str(tmp_path / "ledger.jsonl"))
    assert again.record.totals() == store.record.totals()
    assert again.record.missions[r["mission_id"]].state == "COLLECTED"


def _captured(reh, charge_id):
    return round(reh.processor.charges[charge_id]["captured"] / 100, 2)
