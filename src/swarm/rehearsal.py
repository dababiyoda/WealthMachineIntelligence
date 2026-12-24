"""Consequence-inert commercial rehearsal for a VALIDATE'd opportunity.

Runs the whole money path once, end to end, with nothing real in it:

    population      synthetic buyers in segments; sizes, willingness to pay,
                    reply and close rates are STATED ASSUMPTIONS, recorded
    outreach        one draft per buyer, logged with ``sent: false``; any
                    attempt to mark a draft sent refuses
    responses       simulated replies, objections and purchase decisions
    payments        ``SimulatedProcessor``: a local test-mode processor with
                    idempotency keys, authorize / capture / void / refund /
                    dispute, webhooks as in-process events, every amount
                    tagged synthetic. It refuses to exist unless mode == "test".
    delivery        every unit passes a deterministic acceptance check before
                    its authorization is captured; a failed unit is voided
    collection      recorded in the UAT ledger only from a captured-charge
                    webhook, via UATStore.execute("record_collection", ...,
                    synthetic=True) on a mission opened synthetic=True
    reconciliation  processor events vs ledger collections vs accepted
                    deliveries; every mismatch is reported, none is fixed
    retention       churn, renewal and upsell over N periods
    disruptions     optional, named per period: the processor is down, a capture succeeds
                    but its reply is lost, webhooks go missing, customers or a channel
                    are lost, capacity is short, delivery stops working, the market
                    moves. Unfinished processor work is retried under its original key;
                    two periods in a row without a paid unit end the venture
    reinvestment    a PLAN only: requires_human_approval True,
                    execution_authority False, no real cash exists

Adversarial guards (tests/test_swarm_rehearsal.py): a collection without a
captured processor charge is refused; synthetic money can never be recorded
as real; a duplicate webhook is ignored; a refund after collection
reconciles; a live-mode processor refuses; a draft cannot be sent.

What it proves: the plumbing, the reconciliation and the guards. What it
does not prove: demand, price acceptance, churn. Those numbers are the
assumptions you typed in, returned to you.

A seeded RNG makes every rehearsal reproducible: same seed, same result.
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from src.services.uat_store import UATStore
from src.services.uat_thesis import classify_control_layer

from .capabilities import CapabilityRegistry, slugify, tags_from_text


class RehearsalRefusal(ValueError):
    """The rehearsal refuses an inadmissible step. Fails closed."""


class ProcessorDown(RuntimeError):
    """The processor did not answer. The call may or may not have taken effect."""


DISRUPTIONS = ("processor_down", "reply_lost", "webhooks_lost", "customers_lost", "channel_lost",
               "capacity_short", "delivery_lost", "market_shift")


# -- assumptions ---------------------------------------------------------------
@dataclass(frozen=True)
class Segment:
    """One synthetic buyer segment. Every number is an assumption, not evidence."""
    name: str
    size: int
    wtp_mean_usd: float          # mean willingness to pay per unit
    wtp_sd_usd: float
    reply_rate: float            # P(reply | drafted outreach)
    close_rate: float            # P(buy | reply and price <= willingness to pay)


DEFAULT_SEGMENTS = (
    Segment("segment-a", 30, 600.0, 200.0, 0.12, 0.35),
    Segment("segment-b", 15, 1200.0, 400.0, 0.08, 0.30),
    Segment("segment-c", 10, 900.0, 300.0, 0.15, 0.25),
)
DEFAULT_OBJECTIONS = ("price", "timing", "trust", "already solved", "no budget")


@dataclass
class RehearsalConfig:
    seed: int = 0
    mode: str = "test"                       # anything else refuses
    periods: int = 6                         # billing periods simulated (period 0 = first sale)
    monthly_churn: float = 0.08
    upsell_rate: float = 0.10
    upsell_price_ratio: float = 0.5
    refund_rate: float = 0.05
    dispute_rate: float = 0.02
    defect_rate: float = 0.05                # P(a delivered unit misses a checklist item)
    duplicate_webhook_rate: float = 0.10     # P(a webhook is delivered twice)
    objection_rate: float = 0.6
    segments: tuple = DEFAULT_SEGMENTS
    objections: tuple = DEFAULT_OBJECTIONS
    disruptions: tuple = ()                  # ((period, kind), ...), kinds in DISRUPTIONS
    out_dir: str = "runs/uat"

    def assumptions(self) -> dict:
        d = asdict(self)
        d.pop("out_dir")
        d["segments"] = [asdict(s) for s in self.segments]
        d["objections"] = list(self.objections)
        d["disruptions"] = [list(x) for x in self.disruptions]
        d["status"] = "stated assumptions, not evidence"
        return d


def _cents(usd: float) -> int:
    return round(float(usd) * 100)


def _usd(cents: int) -> float:
    return round(cents / 100, 2)


# -- outreach drafts -------------------------------------------------------------
class OutreachDraft:
    """A drafted message. It is never sent: ``sent`` is False forever."""

    __slots__ = ("buyer_id", "channel", "draft_id", "segment", "sent", "template_ref", "text")

    def __init__(self, draft_id: str, buyer_id: str, segment: str, channel: str, text: str,
                 template_ref: str | None = None) -> None:
        for k, v in (("draft_id", draft_id), ("buyer_id", buyer_id), ("segment", segment),
                     ("channel", channel), ("text", text), ("template_ref", template_ref)):
            object.__setattr__(self, k, v)
        object.__setattr__(self, "sent", False)

    def __setattr__(self, name, value):
        if name == "sent":
            raise RehearsalRefusal("outreach drafts are never sent in a rehearsal; "
                                   "sending is a founder-approved 'contact' effect")
        raise RehearsalRefusal("an outreach draft is immutable once logged")

    def mark_sent(self):
        raise RehearsalRefusal("outreach drafts are never sent in a rehearsal; "
                               "sending is a founder-approved 'contact' effect")

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


# -- the test-mode processor -------------------------------------------------------
class SimulatedProcessor:
    """A local, in-process, test-mode payment processor. Moves no money."""

    def __init__(self, mode: str = "test", api_key: str | None = None) -> None:
        if mode != "test":
            raise RehearsalRefusal(f"processor mode {mode!r} refused: the rehearsal runs in "
                                   "test mode only; live collection needs founder activation")
        if api_key is not None and not str(api_key).startswith(("sk_test_", "rk_test_")):
            raise RehearsalRefusal("only a test-mode key may configure the simulated processor; "
                                   "a live key is refused")
        self.mode = "test"
        self.livemode = False
        self.charges: dict[str, dict] = {}
        self.events: list[dict] = []
        self._idem: dict[str, tuple] = {}
        self._handlers: list = []
        self.down = self.reply_lost = self.webhooks_lost = False
        self._n_charge = 0

    def subscribe(self, handler) -> None:
        self._handlers.append(handler)

    # internals
    def _emit(self, kind: str, charge: dict, amount_cents: int) -> dict:
        event = {"id": f"evt_test_{len(self.events) + 1:05d}", "type": kind,
                 "charge_id": charge["id"], "amount_usd": _usd(amount_cents),
                 "synthetic": True, "livemode": False}
        self.events.append(event)
        self._deliver(event)
        return event

    def _deliver(self, event: dict) -> None:
        if self.webhooks_lost:
            return
        for handler in list(self._handlers):
            handler(dict(event))

    def redeliver(self, event_id: str) -> dict:
        """Deliver an already-sent webhook again, as real processors sometimes do."""
        event = next((e for e in self.events if e["id"] == event_id), None)
        if event is None:
            raise RehearsalRefusal(f"unknown event {event_id}")
        self._deliver(event)
        return event

    def _idempotent(self, key: str, op: str, params: tuple, fn):
        if not key:
            raise RehearsalRefusal("every processor call needs an idempotency key")
        if self.down:
            raise ProcessorDown(op)
        if key in self._idem:
            prev_op, prev_params, result = self._idem[key]
            if (prev_op, prev_params) != (op, params):
                raise RehearsalRefusal(f"idempotency key {key} reused with different parameters")
            return result
        result = fn()
        self._idem[key] = (op, params, result)
        if self.reply_lost and op == "capture":
            raise ProcessorDown(op)                    # it happened, and the caller cannot know
        return result

    def _charge(self, charge_id: str) -> dict:
        if charge_id not in self.charges:
            raise RehearsalRefusal(f"unknown charge {charge_id}")
        return self.charges[charge_id]

    @staticmethod
    def view(c: dict) -> dict:
        return {"id": c["id"], "customer_id": c["customer_id"], "status": c["status"],
                "amount_usd": _usd(c["amount"]), "captured_usd": _usd(c["captured"]),
                "refunded_usd": _usd(c["refunded"]), "disputed_usd": _usd(c["disputed"]),
                "synthetic": True, "livemode": False}

    # API
    def authorize(self, customer_id: str, amount_usd: float, *, idempotency_key: str) -> dict:
        cents = _cents(amount_usd)
        if cents <= 0:
            raise RehearsalRefusal("an authorization must be a positive amount")

        def do():
            self._n_charge += 1
            c = {"id": f"ch_test_{self._n_charge:05d}", "customer_id": customer_id,
                 "amount": cents, "captured": 0, "refunded": 0, "disputed": 0,
                 "status": "authorized"}
            self.charges[c["id"]] = c
            self._emit("charge.authorized", c, cents)
            return c["id"]
        return self.view(self.charges[self._idempotent(idempotency_key, "authorize",
                                                       (customer_id, cents), do)])

    def capture(self, charge_id: str, *, idempotency_key: str) -> dict:
        def do():
            c = self._charge(charge_id)
            if c["status"] != "authorized":
                raise RehearsalRefusal(f"{charge_id} is {c['status']}; only an authorization "
                                       "can be captured")
            c["captured"], c["status"] = c["amount"], "captured"
            self._emit("charge.captured", c, c["captured"])
            return charge_id
        self._idempotent(idempotency_key, "capture", (charge_id,), do)
        return self.view(self.charges[charge_id])

    def void(self, charge_id: str, *, idempotency_key: str) -> dict:
        def do():
            c = self._charge(charge_id)
            if c["status"] != "authorized":
                raise RehearsalRefusal(f"{charge_id} is {c['status']}; only an authorization "
                                       "can be voided")
            c["status"] = "voided"
            self._emit("charge.voided", c, c["amount"])
            return charge_id
        self._idempotent(idempotency_key, "void", (charge_id,), do)
        return self.view(self.charges[charge_id])

    def refund(self, charge_id: str, amount_usd: float | None = None, *,
               idempotency_key: str) -> dict:
        c = self._charge(charge_id)
        cents = _cents(amount_usd) if amount_usd is not None else c["captured"] - c["refunded"]

        def do():
            if c["captured"] <= 0:
                raise RehearsalRefusal(f"{charge_id} was never captured; nothing to refund")
            if cents <= 0 or c["refunded"] + c["disputed"] + cents > c["captured"]:
                raise RehearsalRefusal("refund exceeds the captured amount")
            c["refunded"] += cents
            c["status"] = "refunded" if c["refunded"] == c["captured"] else "partially_refunded"
            self._emit("charge.refunded", c, cents)
            return charge_id
        self._idempotent(idempotency_key, "refund", (charge_id, cents), do)
        return self.view(c)

    def dispute(self, charge_id: str, *, idempotency_key: str) -> dict:
        """A simulated cardholder disputes; the open amount is withdrawn."""
        c = self._charge(charge_id)

        def do():
            open_cents = c["captured"] - c["refunded"] - c["disputed"]
            if open_cents <= 0:
                raise RehearsalRefusal(f"{charge_id} has nothing left to dispute")
            c["disputed"] += open_cents
            c["status"] = "disputed"
            self._emit("charge.dispute.created", c, open_cents)
            return charge_id
        self._idempotent(idempotency_key, "dispute", (charge_id,), do)
        return self.view(c)

    def totals(self) -> dict:
        cap = sum(c["captured"] for c in self.charges.values())
        ref = sum(c["refunded"] for c in self.charges.values())
        dis = sum(c["disputed"] for c in self.charges.values())
        return {"captured_usd": _usd(cap), "refunded_usd": _usd(ref), "disputed_usd": _usd(dis),
                "net_usd": _usd(cap - ref - dis), "synthetic": True, "livemode": False}


# -- the rehearsal -------------------------------------------------------------------
@dataclass
class _Unit:
    unit_id: str
    customer_id: str
    period: int
    kind: str                    # "base" | "upsell"
    charge_id: str
    amount_cents: int
    checklist: list = field(default_factory=list)
    delivered: list = field(default_factory=list)
    accepted: bool = False


class CommercialRehearsal:
    """One consequence-inert pass through the full commercial lifecycle."""

    execution_authority = False

    def __init__(self, store: UATStore, config: RehearsalConfig | None = None,
                 registry: CapabilityRegistry | None = None,
                 processor: SimulatedProcessor | None = None) -> None:
        self.config = config or RehearsalConfig()
        if self.config.mode != "test":
            raise RehearsalRefusal(f"rehearsal mode {self.config.mode!r} refused: test only")
        self.store = store
        self.registry = registry
        self.processor = processor or SimulatedProcessor(mode=self.config.mode)
        if self.processor.mode != "test" or self.processor.livemode:
            raise RehearsalRefusal("a live processor cannot run a rehearsal")
        self.processor.subscribe(self._on_webhook)
        self.unsettled: list[tuple] = []           # (unit, operation) the processor never confirmed
        self.mission_id: str | None = None
        self.seen_events: set[str] = set()
        self.duplicate_webhooks = 0
        self.collected: dict[str, int] = {}        # charge_id -> cents recorded in the ledger
        self.refund_journal: list[dict] = []
        self.dispute_journal: list[dict] = []
        self.units: list[_Unit] = []
        self.drafts: list[OutreachDraft] = []

    # -- webhooks -------------------------------------------------------------------
    def _on_webhook(self, event: dict) -> None:
        if event["id"] in self.seen_events:
            self.duplicate_webhooks += 1               # at-least-once delivery: ignore repeats
            return
        self.seen_events.add(event["id"])
        if event["type"] == "charge.captured":
            self.record_collection(event["charge_id"], event["amount_usd"], synthetic=True,
                                   evidence_ref=f"{event['charge_id']}|{event['id']}")
        elif event["type"] == "charge.refunded":
            self.refund_journal.append({"charge_id": event["charge_id"], "event_id": event["id"],
                                        "amount_usd": event["amount_usd"], "synthetic": True})
        elif event["type"] == "charge.dispute.created":
            self.dispute_journal.append({"charge_id": event["charge_id"], "event_id": event["id"],
                                         "amount_usd": event["amount_usd"], "synthetic": True})

    # -- guarded money entry ----------------------------------------------------------
    def record_collection(self, charge_id: str, amount_usd: float, *, synthetic: bool = True,
                          evidence_ref: str | None = None) -> dict:
        """The only path into the ledger. Refuses any claim the processor cannot back."""
        if not synthetic:
            raise RehearsalRefusal("synthetic money can never be recorded as real")
        if self.mission_id is None:
            raise RehearsalRefusal("no rehearsal mission is open")
        c = self.processor.charges.get(charge_id)
        if c is None or c["captured"] <= 0:
            raise RehearsalRefusal(f"false revenue claim: {charge_id} has no captured "
                                   "processor charge")
        if _cents(amount_usd) != c["captured"]:
            raise RehearsalRefusal(f"false revenue claim: ${amount_usd} does not match the "
                                   f"captured ${_usd(c['captured'])} on {charge_id}")
        if charge_id in self.collected:
            raise RehearsalRefusal(f"{charge_id} is already collected; no double count")
        out = self.store.execute("record_collection", {
            "mission_id": self.mission_id, "by": "Aurelius", "amount_usd": _usd(c["captured"]),
            "evidence_ref": evidence_ref or charge_id, "synthetic": True})
        self.collected[charge_id] = c["captured"]
        return out["result"]

    @staticmethod
    def mark_sent(draft_id: str):
        raise RehearsalRefusal(f"draft {draft_id} cannot be sent: a rehearsal never contacts "
                               "anyone")

    # -- reconciliation -----------------------------------------------------------------
    def reconcile(self) -> dict:
        """Processor vs ledger vs delivery. Reports every mismatch; fixes none."""
        mismatches = []
        p = self.processor
        ledger = [c for c in self.store.record.collections if c["mission_id"] == self.mission_id]
        by_charge: dict[str, list] = {}
        for entry in ledger:
            if not entry["synthetic"]:
                mismatches.append({"kind": "real_amount_in_rehearsal", "entry": entry})
            by_charge.setdefault(str(entry["evidence_ref"]).split("|")[0], []).append(entry)

        captured = {cid: c for cid, c in p.charges.items() if c["captured"] > 0}
        for cid, c in sorted(captured.items()):
            entries = by_charge.get(cid, [])
            got = sum(_cents(e["amount_usd"]) for e in entries)
            if not entries:
                mismatches.append({"kind": "captured_not_in_ledger", "charge_id": cid,
                                   "captured_usd": _usd(c["captured"])})
            elif got != c["captured"] or len(entries) > 1:
                mismatches.append({"kind": "ledger_amount_mismatch", "charge_id": cid,
                                   "captured_usd": _usd(c["captured"]), "ledger_usd": _usd(got),
                                   "entries": len(entries)})
        for cid, entries in sorted(by_charge.items()):
            if cid not in captured:
                mismatches.append({"kind": "ledger_collection_without_captured_charge",
                                   "evidence_ref": cid,
                                   "ledger_usd": _usd(sum(_cents(e["amount_usd"])
                                                          for e in entries))})

        t = p.totals()
        journal_ref = sum(_cents(r["amount_usd"]) for r in self.refund_journal)
        journal_dis = sum(_cents(r["amount_usd"]) for r in self.dispute_journal)
        if journal_ref != _cents(t["refunded_usd"]):
            mismatches.append({"kind": "refund_journal_mismatch", "journal_usd": _usd(journal_ref),
                               "processor_usd": t["refunded_usd"]})
        if journal_dis != _cents(t["disputed_usd"]):
            mismatches.append({"kind": "dispute_journal_mismatch",
                               "journal_usd": _usd(journal_dis),
                               "processor_usd": t["disputed_usd"]})

        accepted = [u for u in self.units if u.accepted]
        if len(accepted) != len(captured):
            mismatches.append({"kind": "delivery_vs_capture_mismatch",
                               "accepted_units": len(accepted), "captured_charges": len(captured)})
        uncaptured = [u.unit_id for u in accepted if u.charge_id not in captured]
        if uncaptured:
            mismatches.append({"kind": "accepted_unit_not_captured", "units": uncaptured})
        unaccepted = sorted(cid for cid in captured
                            if cid not in {u.charge_id for u in accepted})
        if unaccepted:
            mismatches.append({"kind": "captured_without_accepted_delivery",
                               "charge_ids": unaccepted})

        ledger_gross = sum(_cents(e["amount_usd"]) for e in ledger)
        return {"matched": not mismatches, "mismatches": mismatches, "auto_fixed": False,
                "processor": t,
                "ledger": {"gross_usd": _usd(ledger_gross),
                           "refunds_journaled_usd": _usd(journal_ref),
                           "disputes_journaled_usd": _usd(journal_dis),
                           "net_usd": _usd(ledger_gross - journal_ref - journal_dis),
                           "entries": len(ledger), "synthetic": True},
                "delivery": {"units": len(self.units), "accepted": len(accepted),
                             "rejected": len(self.units) - len(accepted)},
                "duplicate_webhooks_ignored": self.duplicate_webhooks,
                "execution_authority": False}

    # -- the lifecycle --------------------------------------------------------------------
    def run(self, opportunity: dict, verdict: dict | None = None, *,
            mission_id: str | None = None, now: datetime | None = None) -> dict:
        verdict = verdict if verdict is not None else opportunity
        if verdict.get("decision_verb") != "VALIDATE" or verdict.get("decision", "GO") != "GO":
            raise RehearsalRefusal("only a VALIDATE'd opportunity (governor GO) is rehearsed; "
                                   f"got {verdict.get('decision_verb')!r}")
        offer = opportunity.get("offer") or {}
        price = _cents(offer.get("price_usd") or 0)
        if price <= 0:
            raise RehearsalRefusal("an offer without a price cannot be rehearsed")
        if self.mission_id is not None:
            raise RehearsalRefusal("one rehearsal per instance")
        cfg, now = self.config, now or datetime.now(UTC)
        unknown = sorted({k for _, k in cfg.disruptions} - set(DISRUPTIONS))
        if unknown:
            raise RehearsalRefusal(f"unknown disruptions: {unknown}")
        rng = random.Random(cfg.seed)
        name = str(opportunity.get("name") or "unnamed")
        mission_id = mission_id or f"rehearsal:{slugify(name)}:s{cfg.seed}"
        if mission_id in self.store.record.missions:
            raise RehearsalRefusal(f"{mission_id} was already rehearsed")
        title = str(offer.get("title") or name)
        layer = classify_control_layer(opportunity)
        tags = sorted(tags_from_text(name, title, offer.get("deliverable", ""),
                                     (opportunity.get("scout") or {}).get("buyer", ""),
                                     (opportunity.get("scout") or {}).get("one_liner", ""))
                      | ({slugify(layer["control_layer"])} if layer["control_layer"] else set()))

        # -- open the synthetic mission ------------------------------------------------
        ex = self.store.execute
        ex("open_mission", {
            "mission_id": mission_id, "venture_id": slugify(name), "owner": "Concord",
            "reviewer": "Veritas", "bounded_outcome": f"consequence-inert rehearsal of {title}",
            "active_bottleneck": "first paid commitment (rehearsed, not real)",
            "acceptance_criteria": "every collected unit passed acceptance; reconciliation matched",
            "deadline": now.isoformat(), "origin_group": "Revenue & Partnerships",
            "synthetic": True})
        self.mission_id = mission_id
        for state in ("SCOPED", "AUTHORIZED", "READY", "RUNNING"):
            ex("transition", {"mission_id": mission_id, "state": state, "by": "Concord"})
        ex("claim", {"mission_id": mission_id, "bot": "Concord", "artifact_version": 0})

        reused = (self.registry.reuse(tags, mission_id=mission_id, now=now)
                  if self.registry else [])
        template = next((c for c in reused if c["kind"] == "offer_template"), None)
        checklist_cap = next((c for c in reused if c["kind"] == "delivery_checklist"), None)
        checklist = (_checklist_items(self.registry.read(checklist_cap["capability_id"]))
                     if checklist_cap else None) or [
            f"deliverable matches scope: {offer.get('deliverable') or title}",
            "delivered within the stated delivery days",
            "buyer-readable summary attached", "acceptance criteria restated and met"]

        # -- population, drafts, responses ------------------------------------------------
        buyers = []
        for seg in cfg.segments:
            for i in range(seg.size):
                wtp = max(0.0, rng.gauss(seg.wtp_mean_usd, seg.wtp_sd_usd))
                buyers.append({"buyer_id": f"{seg.name}-{i:03d}", "segment": seg.name,
                               "wtp_cents": _cents(wtp), "synthetic": True})
        segs = {s.name: s for s in cfg.segments}
        base_text = (self.registry.read(template["capability_id"]) if template else
                     f"Draft: {title} for ${_usd(price):,.2f}. {offer.get('deliverable', '')}")
        responses, objections = [], {}
        for b in buyers:
            draft = OutreachDraft(f"draft-{b['buyer_id']}", b["buyer_id"], b["segment"], "email",
                                  base_text.strip().splitlines()[0][:240],
                                  template["capability_id"] if template else None)
            self.drafts.append(draft)
            seg = segs[b["segment"]]
            replied = rng.random() < seg.reply_rate
            objection = (rng.choice(cfg.objections)
                         if replied and rng.random() < cfg.objection_rate else None)
            buys = replied and b["wtp_cents"] >= price and rng.random() < seg.close_rate
            if objection:
                objections[objection] = objections.get(objection, 0) + 1
            responses.append({"buyer_id": b["buyer_id"], "replied": replied,
                              "objection": objection, "buys": buys, "synthetic": True})
        self._save(mission_id, "drafts", [d.to_dict() for d in self.drafts])

        # -- periods: deliver, accept, capture, collect; churn and upsell ----------------
        active = [r["buyer_id"] for r in responses if r["buys"]]
        churned, lifecycle = [], []
        reviewed = False
        ended, unpaid_periods, p = None, 0, self.processor
        wtp = {b["buyer_id"]: b["wtp_cents"] for b in buyers}
        for period in range(cfg.periods):
            hit = {k for at, k in cfg.disruptions if at == period}
            p.down, p.reply_lost, p.webhooks_lost = (k in hit for k in
                                                     ("processor_down", "reply_lost", "webhooks_lost"))
            if not p.down:
                self._catch_up()
            if period > 0:
                stay = []
                for cust in active:
                    (churned if rng.random() < cfg.monthly_churn else stay).append(cust)
                active = stay
            gone = set()
            if "market_shift" in hit:                 # everyone now values it at 60% of before
                wtp = {b: int(v * 0.6) for b, v in wtp.items()}
                gone |= {c for c in active if wtp[c] < price}
            if "customers_lost" in hit:               # the half who valued it most
                gone |= set(sorted(active, key=lambda c: (-wtp[c], c))[:(len(active) + 1) // 2])
            if "channel_lost" in hit and period == 0:
                gone |= set(active)
            churned += [c for c in active if c in gone]
            active = [c for c in active if c not in gone]
            served = active[:len(active) // 2] if "capacity_short" in hit else active
            batch, unserved = [], len(active) - len(served)
            for cust in served:
                try:
                    batch.append(self._sell(mission_id, cust, period, "base", price, checklist, rng,
                                            broken="delivery_lost" in hit))
                    if period > 0 and rng.random() < cfg.upsell_rate and "channel_lost" not in hit:
                        batch.append(self._sell(mission_id, cust, period, "upsell",
                                                _cents(_usd(price) * cfg.upsell_price_ratio),
                                                checklist, rng, broken="delivery_lost" in hit))
                except ProcessorDown:
                    unserved += 1                      # nothing is delivered that was not authorized
            if not reviewed and batch:
                reviewed = self._review(mission_id, batch)
                if not reviewed:
                    for u in batch:
                        self._settle(u, "void")
                    lifecycle.append({"period": period, "active": len(active),
                                      "units": len(batch), "accepted": 0, "upsells": 0,
                                      "stopped": "independent review rejected delivery"})
                    ended = "independent review rejected delivery"
                    break
            for u in batch:
                if self._settle(u, "capture" if u.accepted else "void") and u.accepted:
                    self._maybe_duplicate(rng)
            for u in batch:                       # post-collection refunds and disputes
                if not u.accepted or p.charges[u.charge_id]["status"] != "captured":
                    continue
                roll = rng.random()
                if roll < cfg.refund_rate:
                    p.refund(u.charge_id, idempotency_key=f"{u.unit_id}:refund")
                elif roll < cfg.refund_rate + cfg.dispute_rate:
                    p.dispute(u.charge_id, idempotency_key=f"{u.unit_id}:dispute")
            row = {"period": period, "active": len(active),
                   "units": len(batch), "accepted": sum(u.accepted for u in batch),
                   "upsells": sum(u.kind == "upsell" for u in batch)}
            if hit:
                row |= {"disruptions": sorted(hit), "unserved": unserved,
                        "unsettled": len(self.unsettled)}
            lifecycle.append(row)
            unpaid_periods = 0 if row["accepted"] else unpaid_periods + 1
            if unpaid_periods == 2:
                ended = "two periods in a row without a paid unit"
                break
        p.down = p.reply_lost = p.webhooks_lost = False
        self._catch_up()

        if self.collected:
            ex("transition", {"mission_id": mission_id, "state": "COLLECTED", "by": "Concord"})
        recon = self.reconcile()
        plan = self._reinvestment_plan(recon, objections)
        result = {
            "mission_id": mission_id, "opportunity": name, "offer_title": title,
            "price_usd": _usd(price), "seed": cfg.seed, "mode": "test", "synthetic": True,
            "assumptions": cfg.assumptions(),
            "population": {"buyers": len(buyers),
                           "by_segment": {s.name: s.size for s in cfg.segments}},
            "outreach": {"drafts": len(self.drafts), "sent": 0,
                         "template_reused": template["capability_id"] if template else None},
            "responses": {"replied": sum(r["replied"] for r in responses),
                          "bought": sum(r["buys"] for r in responses),
                          "objections": dict(sorted(objections.items()))},
            "lifecycle": lifecycle, "churned": len(churned),
            "ended": {"decision": "stop" if ended else "continue", "reason": ended,
                      "synthetic": True, "evidence_about_the_market": False},
            "processor_events": len(self.processor.events),
            "reconciliation": recon, "reinvestment_plan": plan,
            "control_layer": layer, "tags": tags,
            "reused_capabilities": [c["capability_id"] for c in reused],
            "proves": ["plumbing", "reconciliation", "guards"],
            "does_not_prove": ["demand", "price acceptance", "churn", "delivery quality"],
            "requires_human_approval": True, "execution_authority": False}
        result["retained_capabilities"] = (
            self._retain(mission_id, name, title, offer, checklist, objections, result, tags, now)
            if self.registry else [])
        self._save(mission_id, "rehearsal", result)
        return result

    # -- steps ----------------------------------------------------------------------------
    def _settle(self, u: _Unit, op: str) -> bool:
        """Capture or void. No answer means unknown: keep it, and ask again under the same key."""
        try:
            getattr(self.processor, op)(u.charge_id, idempotency_key=f"{u.unit_id}:{op}")
            return True
        except ProcessorDown:
            self.unsettled.append((u, op))
            return False

    def _catch_up(self) -> None:
        """Ask the processor for what an outage left unknown or unannounced. Repeats are harmless."""
        waiting, self.unsettled = self.unsettled, []
        for u, op in waiting:
            self._settle(u, op)
        for event in list(self.processor.events):
            if event["id"] not in self.seen_events:
                self.processor.redeliver(event["id"])

    def _sell(self, mission_id, cust, period, kind, cents, checklist, rng, broken=False) -> _Unit:
        unit_id = f"{mission_id}:{cust}:p{period}:{kind}"
        charge = self.processor.authorize(cust, _usd(cents), idempotency_key=f"{unit_id}:auth")
        delivered = list(checklist)
        if rng.random() < self.config.defect_rate or broken:          # a defective unit misses one item
            delivered.pop(rng.randrange(len(delivered)))
        u = _Unit(unit_id, cust, period, kind, charge["id"], cents, list(checklist), delivered)
        u.accepted = acceptance_check(u.checklist, u.delivered)
        self.units.append(u)
        return u

    def _review(self, mission_id: str, batch: list) -> bool:
        ex = self.store.execute
        ex("save_artifact", {"mission_id": mission_id, "bot": "Concord",
                             "artifact_ref": f"rehearsal-delivery:{mission_id}:p0"})
        ex("transition", {"mission_id": mission_id, "state": "REVIEW", "by": "Concord"})
        passed = [u.unit_id for u in batch if u.accepted]
        ok = bool(passed)
        ex("review", {"mission_id": mission_id, "reviewer": "Veritas", "criteria_met": ok,
                      "claims": [{"claim": "delivered units pass the acceptance checklist",
                                  "evidence": passed}],
                      "repair": "" if ok else "no delivered unit passed acceptance; fix delivery"})
        if ok:
            ex("transition", {"mission_id": mission_id, "state": "DELIVERED", "by": "Concord"})
        return ok

    def _maybe_duplicate(self, rng) -> None:
        if rng.random() < self.config.duplicate_webhook_rate:
            self.processor.redeliver(self.processor.events[-1]["id"])

    def _reinvestment_plan(self, recon: dict, objections: dict) -> dict:
        net = recon["ledger"]["net_usd"] if recon["matched"] else 0.0
        top = max(objections, key=lambda k: (objections[k], k)) if objections else None
        shares = (("reserve", 0.30, "operating reserve floor"),
                  ("capability", 0.40, f"fix the top objection: {top}" if top
                   else "reduce delivery defects"),
                  ("distribution", 0.20, "owned distribution asset for the next cycle"),
                  ("regenerative", 0.10, "participant / member share, per contribution plan"))
        return {"basis_synthetic_net_usd": net, "real_cash_available_usd":
                self.store.record.totals()["real_collected_usd"],
                "allocations": [{"bucket": b, "share": s, "purpose": why,
                                 "synthetic_usd": round(net * s, 2)} for b, s, why in shares],
                "blocked_reason": None if recon["matched"] else
                "reconciliation mismatch: no plan until a human resolves it",
                "status": "proposal", "requires_human_approval": True,
                "execution_authority": False}

    def _retain(self, mission_id, name, title, offer, checklist, objections, result, tags, now):
        slug = slugify(name)
        assumptions = result["assumptions"]
        recon = result["reconciliation"]
        docs = {
            "offer_template": "\n".join([
                f"Draft: {title} for ${result['price_usd']:,.2f}. {offer.get('deliverable', '')}",
                "", f"# Offer template: {title}", "",
                f"- Price: ${result['price_usd']:,.2f} (rehearsed; demand unproven)",
                f"- Delivery: {offer.get('delivery_days', 'unstated')} days",
                f"- Refundable: {offer.get('refundable', 'unstated')}",
                "- Every send is a founder-approved 'contact' effect; drafts only here.", ""]),
            "delivery_checklist": "\n".join(
                [f"# Delivery checklist: {title}", ""] + [f"- [ ] {i}" for i in checklist]
                + ["", "A unit is captured only if every item is present.", ""]),
            "objection_log": "\n".join(
                [f"# Objection log: {title}", "", "Synthetic objections (assumed rates):", ""]
                + [f"- {k}: {v}" for k, v in sorted(objections.items())] + [""]),
            "pricing_assumptions": "\n".join([
                f"# Pricing assumptions: {title}", "",
                "These are stated assumptions, not evidence.", "", "```json",
                json.dumps(assumptions, indent=2, sort_keys=True), "```", ""]),
            "reconciliation_procedure": "\n".join([
                f"# Reconciliation procedure: {title}", "",
                ("1. Every captured processor charge has exactly one ledger collection of the "
                "same amount (evidence_ref = charge_id|event_id)."),
                "2. Every ledger collection names a captured charge.",
                "3. Refund and dispute journals equal processor refunds and disputes.",
                "4. Accepted delivered units equal captured charges.",
                "5. Any mismatch is reported to Aurelius and a human; never auto-fixed.", "",
                (f"Rehearsal result: matched={recon['matched']}, "
                f"mismatches={len(recon['mismatches'])}."), ""]),
        }
        return [self.registry.retain(slug, kind, text, tags=tags, mission_id=mission_id,
                                     source="rehearsal", now=now)["capability_id"]
                for kind, text in docs.items()]

    def _save(self, mission_id: str, stage: str, data) -> str:
        path = os.path.join(self.config.out_dir, "rehearsals", slugify(mission_id), f"{stage}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(path + ".tmp", path)               # its presence means the rehearsal finished
        return path


def acceptance_check(checklist: list, delivered: list) -> bool:
    """Deterministic acceptance: every checklist item must be present."""
    return bool(checklist) and all(item in delivered for item in checklist)


def _checklist_items(markdown: str) -> list[str]:
    return [line[len("- [ ] "):].strip() for line in markdown.splitlines()
            if line.startswith("- [ ] ")]


def rehearse(store: UATStore, opportunity: dict, verdict: dict | None = None,
             config: RehearsalConfig | None = None,
             registry: CapabilityRegistry | None = None, *,
             mission_id: str | None = None, now: datetime | None = None) -> dict:
    """Run one rehearsal. ``opportunity`` may be a runtime mission result (it
    carries name, offer and decision_verb) or a dossier opportunity plus its
    governor decision as ``verdict``."""
    return CommercialRehearsal(store, config, registry).run(opportunity, verdict,
                                                            mission_id=mission_id, now=now)
