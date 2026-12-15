# UAT ⇄ RailScout refinement loop: wire contract v1

Status: consequence-inert. Internal files only. No network delivery, no external contact.

## Who owns what

| Piece | Canonical owner | Why |
|---|---|---|
| Schemas (`opportunity-packet`) | `uniimente-kernel` `contracts/` | The Kernel owns every cross-organ contract. |
| Idea → packet refinery for operator thoughts and audience signals | DALEOBANKS `services/idea_refinery.py` | Already built; not duplicated here. |
| Research, mechanism extraction, negative evidence, refinement of dispositioned ideas | RailScout (`dababiyoda/RAILSCOUT`, package `railscout`) | Kernel organ map: "perception and evidence refinery". The repository had no runtime, so this is its first one, not a competitor. |
| Live web search | Kernel research line (`foundry/research_line.py`) | Gated SearXNG; RailScout reads its retained output, never searches itself. |
| Decision on any opportunity | WMI UAT governor (`src/services/uat_governor.py`) | RailScout informs; it never decides or commands. |

## Transport

Directories on one machine. Every file is written atomically: written to a temporary name, then renamed. Readers ignore temporary files.

```
<uat_out>/railscout-outbox/<run>/<idea>.json     UAT → RailScout   (disposition message)
<uat_out>/railscout-outbox/<run>/index.json
<railscout_state>/acks/<message_id>.json         RailScout → UAT   (receipt)
<railscout_state>/returns/<refinement_id>.json   RailScout → UAT   (refinement)
<uat_out>/railscout-return-acks/<refinement_id>.json  UAT → RailScout (receipt)
```

## Message 1: `uat.idea_disposition.v1` (UAT → RailScout)

Every scouted idea gets exactly one per run, whatever its outcome, including accepted ones.

| Field | Type | Meaning |
|---|---|---|
| `message_type` | `"uat.idea_disposition.v1"` | |
| `message_id` | string | Equals `packet.packet_id`; deterministic per (run, idea). |
| `idea` | string | Slug. |
| `disposition` | enum | `ACCEPTED` (governor GO), `REJECTED` (KILL), `DEFERRED` (PARK), `RECONFIGURE`, `BLOCKED` (stage failure), `UNREVIEWED` (capacity, budget or call ceiling), `SUPPRESSED` (matched known negative evidence). |
| `verdict` | string | The governor's decision verb, or the disposition when there was no verdict. |
| `reasons` | string[] | Why. |
| `reconsider_when` | string[] | Conditions under which the idea deserves another cycle. |
| `research_questions` | string[] | What RailScout should find. |
| `opportunity` | object | The UAT seed: `name, one_liner, buyer, recurring_paid_problem, edge, why_now, evidence[{url, claim}]`. |
| `packet` | object | Kernel-valid `opportunity-packet`. |
| `provenance` | object | `organ, run, mission_id, created_at, lineage` (parent refinement id when the idea came back from RailScout). |
| `data_class` | `"internal"` or `"restricted"` | RailScout refuses `restricted`. |
| `retention_days` | int | RailScout purges the message body after this. |
| `execution_authority` | `false` | Always. |

## Message 2: acknowledgment (RailScout → UAT)

`{"message_id", "sha256", "status": "accepted"|"duplicate"|"conflict"|"rejected", "reason", "received_at"}`.

* `duplicate`: same id, same content (sha256 of the canonical JSON). Not reprocessed.

**Canonical JSON (both sides, byte-for-byte):** `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)`; `sha256` is the bare lowercase hex digest of those bytes. A file that does not parse is hashed as its raw bytes.
* `conflict`: same id, different content. Not processed; reported.
* An unacknowledged message is redelivered by leaving it in the outbox; the receiver is idempotent.

## Message 3: `railscout.refinement.v1` (RailScout → UAT)

Produced for any disposition other than `ACCEPTED` and `SUPPRESSED` once the refinery runs; accepted ideas contribute mechanisms only.

| Field | Meaning |
|---|---|
| `refinement_id` | uuid5 of (source message id, refinery version). Deterministic. |
| `source_message_id`, `source_sha256`, `source_disposition` | Provenance back to message 1. |
| `stages` | Nine entries, in order: absorb, deconstruct, challenge, research, mutate, recombine, validate, strengthen, reintegrate. Each `{stage, summary, outputs}`. |
| `mechanisms` | `[{mechanism_id, name, causal_primitive, source_idea, transferable_to}]` |
| `negative_evidence` | `[{claim, why_failed, reconsider_when, source_message_id}]` |
| `candidates` | Variants considered, each with a score and why it won or lost. |
| `validation` | `{checks: [{name, passed, detail}], passed}`. Independent of the producer: run by RailScout, not UAT. |
| `strengthened_opportunity` | UAT seed with `lineage.parent_message_id`. Absent when validation failed. |
| `strengthened_packet` | Kernel-valid `opportunity-packet`. Absent when validation failed. |
| `improvement` | `{addressed_blockers, unresolved_blockers, new_evidence}` |
| `execution_authority` | `false` |

## Message 4: return acknowledgment (UAT → RailScout)

Same shape as message 2, keyed by `refinement_id`.

## What UAT does with a refinement

1. Verifies it: message type, a source id UAT actually sent, a matching source sha256, a Kernel-valid packet.
2. Records mechanisms and negative evidence in the knowledge store.
3. Queues `strengthened_opportunity` as a seed for the next cycle; the governor decides it from scratch.
4. Suppresses a scouted idea that matches negative evidence unless its `reconsider_when` condition is now met, and dispositions it `SUPPRESSED`, so it is still accountable.
