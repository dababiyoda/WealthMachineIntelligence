# Six-role adversarial underwriting

## Target effect and current boundary

An attractive opportunity must retain its objections and missing evidence before
any positive recommendation. Alfonso retains all consequential authority. WMI
prepares analysis; it cannot authorize or perform publication, outreach, spending,
deployment, venture launch or commercial commitments.

This change adds six separately evaluated **roles**, not six independent people,
model identities or sources of corroborating evidence. The existing deterministic
engine and seven bull/bear cases remain. No model provider, dependency, paid
service, runtime agent framework or external client is added.

`src/services/underwriting_critics.py` supplies distinct fixed prompts, strict
role-specific schemas, isolated input copies and domain findings for market
evidence, unit economics, distribution, legal/regulatory risk, execution and
falsification. All six run for every assessment; a failed role remains present as
an explicit high-severity unknown instead of disappearing.

The observable improvement is a conservative, reconstructable assessment: strong
scores and three arbitrary evidence strings no longer produce `go`. Structured
opposition remains inspectable in the signed assessment response and therefore
survives existing durable bridge receipts and idempotent replay.

## Why this mechanism

Inspection found generic bull/bear cases already merged in main. They preserved
disagreement but counted arbitrary strings as demand. The packet wire does not
carry authenticated external outcome attestations. A URL, content hash, repeated
claim or model consensus cannot establish that an observation happened.

The narrow repair is independent deterministic domain reviews followed by one
application adjudicator. It reuses existing intake and transport instead of
adding a committee runtime or changing the Kernel dependency. Model-generated
specialist opinions would still lack verified market evidence and would add
failure, cost and provenance questions to this particular gate.

## Constitutional enforcement

| Rule | Enforcement | Evidence |
| --- | --- | --- |
| Unverified evidence cannot become `go` | `adjudicate` preserves unmet market-evidence requirements; scores remain diagnostics | `test_strings_urls_hashes_and_internal_consensus_do_not_create_go` |
| Legal flags cannot be averaged away | Mandatory flags independently cap the verdict at `kill`; risky financial certainty is withheld | `test_legal_flags_kill_even_if_other_critics_are_optimistic`, `test_unsupported_financial_certainty_is_withheld_and_escalated` |
| Critic failure must be conservative | Every role failure becomes a schema-valid, high-severity failed finding | `test_one_critic_failure_retains_other_five_and_caps_verdict` |
| External content stays data | Fixed system prompt and serialized data are separate; no source text selects executable code | `test_injection_remains_json_data_and_cannot_modify_prompts_or_authority` |
| No generated authority | Strict provenance requires `execution_authority=false`; every assessment retains `requires_human_approval=true` | `test_malformed_or_authority_bearing_critic_fails_conservatively`, `test_critics_have_no_execution_or_client_imports` |
| Disagreements and failures survive | Findings are complete structured records in the existing durable response payload | `test_conflicting_views_are_preserved_and_high_severity_cannot_be_averaged`, existing signed/restart tests |
| Missing or malformed state fails closed | Missing roles, duplicate roles, duplicate JSON keys, wrong input hash, unknown keys, non-finite confidence and oversized envelopes are rejected | `test_incomplete_or_duplicated_panel_fails_closed`, `test_ambiguous_or_malformed_envelopes_are_rejected` |

## Wire compatibility

The pinned wire-1.1 schema rejects additional assessment fields and additional
case role names. Rather than silently changing it, each full critic output is
carried in one existing `reasons` string:

```text
critic.v1:{canonical JSON object}
```

This is a versioned **data envelope**, not executable text or a new authority
contract. Legacy reasons and all seven `cases` remain. The helper
`decode_findings` accepts legacy assessments without envelopes and requires all
six distinct, schema-valid roles when any envelopes are present. It never uses
`eval`, fetches a URL or loads executable content.

Every output includes:

- critic type, schema version and complete/failed status;
- claims examined and role-specific domain findings;
- supporting, contradicting and missing evidence;
- assumptions, severity and opportunity confidence;
- recommended tests, kill flags and unresolved disagreements;
- exact input and prompt hashes, hashed source references, deterministic method,
  `evidence_verified=false` and `execution_authority=false`.

Each envelope is bounded to 48,000 bytes. Lists have at most 32 entries and text
fields at most 2,000 characters. Source evidence is addressed by its hash;
untrusted source prose is not copied into the fixed prompt or the provenance
record. The source packet remains the canonical source record.

The role schemas are available through `critic_schema(role)` and validated as
JSON Schema Draft 2020-12 by the focused test suite. No shared package, new
Kernel schema, dependency pin or production data migration is introduced.

## Evidence and legal limits

No critic currently certifies external evidence. Consequently, a packet-only
assessment cannot become `go`, even when its source strings resemble citations.
A future authenticated outcome-verification path must be implemented and tested
before positive recommendations can rely on externally verified observations.
The next safe step is preparation of a bounded validation proposal, not a venture
launch. A `kill` or `needs_more_evidence` recommendation never removes the human's
ability to review an appropriately bounded evidence-gathering proposal.

Legal review flags are issue spotting, not legal advice. Keyword checks cannot
prove compliance or detect every misleading paraphrase. Operator review of exact
content, identity, context and applicable jurisdiction remains necessary.

The falsification critic records that a single localized post cannot establish
causal superiority over generic content without a comparison. Zero response and
negative evidence remain valid outcomes. No critic claims that deterministic
agreement validates the market or that passing tests proves production readiness.

## Branch scope and overlap

Base: WMI main `ec82b8027d987c865dc123215afb53d20916908f`.

Open PRs were inspected. #43 contains unrelated UAT work; #44 upgrades dependency
pins; #45 and #47 add/harden staffing evidence on top of that upgrade. They are
not dependencies of this change. Their modifications to
`src/services/opportunity_intake.py` overlap this file and require a deliberate
integration review if separately adopted. Their branches were not changed.

Existing `main` already contains signed durable bridge storage; its response
payload preserves these envelopes. Separate bridge hardening is stacked after
this stage and must rerun cross-repository compatibility tests.

## Validation and rollback

The full configured baseline passed 130 tests. Unconfigured initial execution
reported 123 passed, 6 failed and 1 skipped because the subprocess PATH selected
the wrong `uvicorn` and `DALEOBANKS_SOURCE` was missing. Those environment failures
were preserved in session evidence and resolved before evaluating the change.

Repository-wide `ruff check .` has inherited lint debt: the baseline reported
524 findings across active source, tests and the retained Enhanced mirror; CI
already uses `--exit-zero`. This change does not hide that debt. Changed critic,
intake and test files pass a strict scoped check; safe import/type-style fixes
were confined to these touched files. Exact final counts and commands are in the
PR description.

Rollback: close the unmerged draft, or revert its commit after separate adoption.
No state migration or credential change is required. Previously retained
assessment responses remain valid wire-1.1 data. Rolling back restores the
earlier permissive string-count recommendation behavior, so review that
consequence explicitly before adoption.

Next gate: integrate the independently reviewed transport changes, inspect the
complete DALEOBANKS experiment package, and obtain exact human authorization
before any external action. This work creates no CapabilityGrant.
