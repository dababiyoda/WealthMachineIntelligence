"""What a rehearsed venture does when things go wrong around it. Synthetic throughout."""
import random

import pytest

from src.services.uat_store import UATStore
from src.swarm.capabilities import CapabilityRegistry
from src.swarm.rehearsal import (
    DISRUPTIONS,
    CommercialRehearsal,
    RehearsalConfig,
    RehearsalRefusal,
)
from tests.test_swarm_rehearsal import BUSY, NOW, OPP


def run(tmp_path, *disruptions, registry=None, name="Deadline Audit", **kw):
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    cfg = RehearsalConfig(**{"out_dir": str(tmp_path / "out"), "segments": BUSY, "seed": 7,
                             "disruptions": disruptions, **kw})
    reh = CommercialRehearsal(store, cfg, registry=registry)
    return store, reh, reh.run({**OPP, "name": name}, now=NOW)


def test_nothing_is_delivered_while_the_processor_is_down(tmp_path):
    _, _, r = run(tmp_path, (2, "processor_down"))
    row = r["lifecycle"][2]
    assert row["units"] == 0 and row["unserved"] == row["active"] > 0
    assert r["lifecycle"][3]["units"] > 0 and r["reconciliation"]["matched"]


def test_a_capture_whose_reply_was_lost_is_asked_again_and_charged_once(tmp_path):
    _, reh, r = run(tmp_path, (1, "reply_lost"))
    assert r["lifecycle"][1]["unsettled"] == r["lifecycle"][1]["accepted"] > 0
    assert reh.unsettled == [] and r["reconciliation"]["matched"]
    captures = [e["charge_id"] for e in reh.processor.events if e["type"] == "charge.captured"]
    assert len(captures) == len(set(captures))


def test_lost_webhooks_are_recovered_before_the_books_close(tmp_path):
    _, reh, r = run(tmp_path, (5, "webhooks_lost"))               # the very last period
    assert r["reconciliation"]["matched"]
    assert {e["id"] for e in reh.processor.events} == reh.seen_events


def test_work_that_no_longer_passes_is_never_charged(tmp_path):
    _, _, r = run(tmp_path, (2, "delivery_lost"))
    assert r["lifecycle"][2]["units"] > 0 and r["lifecycle"][2]["accepted"] == 0
    assert r["reconciliation"]["matched"] and r["ended"]["decision"] == "continue"


@pytest.mark.uat_eval("EVAL-DEPENDENCY-001")
def test_a_venture_with_no_paying_customers_left_stops(tmp_path):
    _, _, r = run(tmp_path, (0, "channel_lost"))
    assert r["ended"]["decision"] == "stop" and len(r["lifecycle"]) == 2
    assert r["ended"]["evidence_about_the_market"] is False
    assert r["reinvestment_plan"]["basis_synthetic_net_usd"] == 0


def test_what_a_stopped_venture_learned_to_do_is_reused_by_the_next(tmp_path):
    registry = CapabilityRegistry(str(tmp_path / "out" / "capabilities.jsonl"), str(tmp_path / "out"))
    _, _, first = run(tmp_path, (1, "delivery_lost"), (2, "delivery_lost"), registry=registry)
    assert first["ended"]["decision"] == "stop"
    _, _, second = run(tmp_path, registry=registry, name="Deadline Audit for groups")
    assert set(second["reused_capabilities"]) & set(first["retained_capabilities"])
    assert second["reconciliation"]["matched"]


def test_customer_loss_short_capacity_and_a_moved_market_shrink_it(tmp_path):
    calm = run(tmp_path / "calm")[2]["lifecycle"][3]
    lost = run(tmp_path / "a", (3, "customers_lost"))[2]["lifecycle"][3]
    short = run(tmp_path / "b", (3, "capacity_short"))[2]["lifecycle"][3]
    moved = run(tmp_path / "c", (3, "market_shift"))[2]["lifecycle"][3]
    assert lost["active"] == calm["active"] // 2
    assert short["active"] == calm["active"] and short["unserved"] >= calm["active"] // 2
    assert moved["active"] < calm["active"]


def test_an_unknown_disruption_is_refused(tmp_path):
    with pytest.raises(RehearsalRefusal, match="unknown disruptions"):
        run(tmp_path, (1, "meteor"))


@pytest.mark.parametrize("seed", range(40))
def test_any_combination_leaves_honest_books(tmp_path, seed):
    rng = random.Random(seed)
    hits = tuple((rng.randrange(6), rng.choice(DISRUPTIONS)) for _ in range(rng.randint(1, 8)))
    store, reh, r = run(tmp_path, *hits, seed=seed)
    assert r["reconciliation"]["matched"], (hits, r["reconciliation"]["mismatches"])
    assert reh.unsettled == [] and all(c["synthetic"] for c in store.record.collections)
    paid = {c for c, v in reh.processor.charges.items() if v["captured"]}
    assert paid == {u.charge_id for u in reh.units if u.accepted}       # no charge without accepted work
    assert store.record.totals()["real_collected_usd"] == 0.0
