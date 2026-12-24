# Commercial Rehearsal — the money path, run with nothing real in it

Status: **built and tested; consequence-inert.** This document grants no authority. No entity, payment account, postal address, contact or spend exists because of it. Rehearsal output is synthetic by construction and can never be recorded, reported or verified as real.

Code:
- `src/swarm/rehearsal.py`: the rehearsal and its local test-mode processor.
- `src/swarm/capabilities.py`: the capability registry the rehearsal writes to and reads from.
- `src/services/uat_thesis.py`: thesis-fit ranking of governed opportunities.
- Tests: `tests/test_swarm_rehearsal.py`, `tests/test_swarm_capabilities.py`, `tests/test_uat_thesis.py`.

## Why it exists

The founder wants the whole money-making machine built before there is a company, a Stripe account or a postal address. Most of it can be built. What cannot be done without those things is the part that touches other people: sending, charging, collecting. The rehearsal builds everything up to that line and proves the parts that do not depend on it.

## What one rehearsal does

It takes one opportunity the governor passed (decision GO, verb VALIDATE) and runs it through the full lifecycle on a mission opened `synthetic=True` in the UAT ledger.

| Stage | What happens | Where the realism stops |
|---|---|---|
| Population | Synthetic buyers in segments. Size, willingness to pay, reply rate and close rate per segment. | Every number is a stated assumption, recorded verbatim in the result under `assumptions` with `status: "stated assumptions, not evidence"`. |
| Outreach | One draft per buyer, built from the offer (or a reused offer template). | Drafts are logged with `sent: false`. Setting `sent`, calling `mark_sent`, or editing a logged draft refuses. |
| Responses | Seeded draws: reply, objection, purchase if price ≤ willingness to pay. | The draws reproduce your assumptions. They are not buyer behaviour. |
| Payment | `SimulatedProcessor`: authorize, capture, void, refund, dispute; idempotency keys; webhooks as in-process events. | Runs only in `mode == "test"`. A live mode or a non-test key refuses at construction. Every amount carries `synthetic: true, livemode: false`. |
| Delivery | Each unit passes a deterministic acceptance checklist before its authorization is captured. Failed units are voided. | The defect rate is an assumption. Veritas reviews the first batch through the ledger's `review`. |
| Collection | Only a `charge.captured` webhook records a collection, via `UATStore.execute("record_collection", ..., synthetic=True)`. | The ledger refuses real cash on a synthetic mission. The rehearsal refuses before it gets there. |
| Reconciliation | Processor charges vs ledger collections vs accepted deliveries; refund and dispute journals vs processor. | Every mismatch is reported. Nothing is auto-fixed (`auto_fixed: false`). |
| Retention | Churn, renewal and upsell over N periods. | Churn and upsell rates are assumptions. |
| Reinvestment | A plan: reserve, capability, distribution, regenerative shares of the synthetic net. | `status: "proposal"`, `requires_human_approval: true`, `execution_authority: false`, `real_cash_available_usd` read from the ledger (0 today). No plan is produced against a mismatch. |
| Retention of capability | Five SOP files written to the capability registry. | Every SOP is `verification: "rehearsed"`. Only an outside actor with non-synthetic evidence can mark one externally verified. |

The RNG is seeded. The same seed and the same assumptions produce the same result, so any rehearsal can be rerun and checked.

## Adversarial guards (each has a test)

| Attack | Guard |
|---|---|
| Record revenue that no processor captured | `record_collection` refuses: `false revenue claim: ... has no captured processor charge`. An authorization is not a capture. A claimed amount must equal the captured amount. |
| Record synthetic money as real | The rehearsal refuses `synthetic=False`. The ledger independently refuses real cash on a synthetic mission. |
| Duplicate webhook | Events are deduplicated by event id; repeats are counted in `duplicate_webhooks_ignored` and never collected twice. |
| Refund after collection | The ledger keeps the gross collection (cash did arrive); the refund is journaled from its webhook; processor net equals ledger net. |
| Live processor | `SimulatedProcessor(mode="live")`, an `sk_live_` key, `RehearsalConfig(mode="live")` and a processor flipped to `livemode` all refuse. |
| Send an outreach draft | Refuses. Sending is a `contact` effect that needs a founder grant, and the rehearsal never holds one. |
| A collection written straight into the ledger, bypassing the rehearsal | Reconciliation reports `ledger_collection_without_captured_charge`. The entry stays in the ledger for a human to resolve. |
| Rehearse an idea the governor did not pass | Only `decision_verb == "VALIDATE"` is accepted. KILL, RECONFIGURE and PARK refuse. |

## What a rehearsal proves

1. **The plumbing works end to end**: mission contract, independent review, delivery acceptance, payment state machine, webhook handling, ledger collection, lifecycle transitions to COLLECTED.
2. **The books reconcile** under refunds, disputes, voids and duplicate deliveries, and a planted false entry is caught.
3. **The guards hold**: no false revenue, no synthetic-as-real, no live mode, no sends.
4. **Capability is retained**: the offer template, delivery checklist, objection log, pricing assumptions and reconciliation procedure exist as hashed, versioned files with provenance, and the next similar rehearsal reuses them and records that it did.

## What a rehearsal does not prove

- **Demand.** Reply and close rates are the numbers you typed in.
- **Price acceptance.** Willingness to pay is a distribution you chose.
- **Churn or expansion.** Same.
- **Delivery quality.** The acceptance check proves the checklist is enforced, not that the checklist is what a buyer values.
- **That a reused SOP is better.** Reuse is recorded, not rewarded. The architecture's own rule (M10, `UAT_SWARM_ARCHITECTURE.md`) applies: promote a capability only when it improves held-out real work.

A rehearsal's synthetic net is never evidence for COMMIT. `ControlRecord.decide` already refuses COMMIT without accepted evidence, and the swarm ledger gives synthetic work zero standing.

## Capability registry

`CapabilityRegistry(path, out_dir)` is an append-only JSON-lines log, replayed on open, with locked, fsynced appends. Files are written to a temporary name and renamed into place.

- `retain(slug, kind, content, tags=..., mission_id=...)`: writes `out_dir/capabilities/<slug>/<kind>.v<n>.md`, records sha256, provenance and `verification: "rehearsed"`. Versions never overwrite.
- `reuse(query, mission_id=None)`: the latest intact version of each capability whose tags overlap the query (at least two shared tags by default). With `mission_id`, the reuse is recorded. A file edited outside the registry no longer matches its hash and is not reused.
- `mark_externally_verified(capability_id, verifier="external:<actor>", evidence_ref=..., synthetic=False)`: the only path to `externally_verified`. Synthetic or rehearsal evidence refuses.

## Thesis-fit ranking

`uat_thesis.rank(gov_result, dossier)` scores each governed opportunity on the founder's seven criteria (trapped value, capital-light, unit economics, compounding advantage, control point, participant strength, delegation), each 0..1 with the field it used, or `unassessed` when the field is missing. It classifies what the offer sells into a control layer: service, product, software, marketplace, eligibility/credentialing, routing, settlement or source-of-truth. The classification uses the deliverable's form, so an audit about credentialing is a service. When the domain touches a rail the offer does not own, `adjacent_rail` says so. Ranking is gate first, fit second. A KILL stays a KILL.

## Wiring into the cycle

The runtime (`src/swarm/runtime.py`) is owned by another change in flight and is not modified here. The hook it needs is small. In `SwarmRuntime.run_cycle`, after the mission loop:

```python
from src.swarm.capabilities import CapabilityRegistry
from src.swarm.rehearsal import RehearsalConfig, RehearsalRefusal, rehearse

registry = CapabilityRegistry(os.path.join(self.config.out_dir, "capabilities.jsonl"),
                              self.config.out_dir)
rehearsals = []
for r in results:
    if r["decision"] == GO:                       # VALIDATE only
        try:
            rehearsals.append(rehearse(self.store, r, config=RehearsalConfig(
                out_dir=self.config.out_dir), registry=registry, now=now)["mission_id"])
        except RehearsalRefusal as exc:
            blocked.append({"mission_id": r["mission_id"], "reason": f"rehearsal: {exc}"})
```

A runtime mission result already carries `name`, `offer` and `decision_verb`, so it can be passed as the opportunity. Rehearsal mission ids are `rehearsal:<slug>:s<seed>`, so a rerun of the cycle refuses instead of double-recording.

## Lifting the line

Nothing in this module can be switched to live. Crossing into real sends and charges needs the founder's company setup and grants (`docs/governance/FOUNDER_AUTHORIZATION_PACKAGE.md`), and a separately reviewed live adapter. That adapter is out of scope here by design.
