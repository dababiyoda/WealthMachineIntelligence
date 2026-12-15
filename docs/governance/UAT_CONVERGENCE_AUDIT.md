# UAT convergence audit: PR #15 (spec) × PR #43 (implementation) × Kernel contracts

Read-only audit, 2026-12-15. Nothing was edited, committed or pushed in any repository.
- #15 = `fb1f6e17`, read with `git show` into `scratchpad/pr15/`.
- #43 = working tree at `01434b1`.
- Kernel = `scratchpad/kernel/`.
- "spec.md:N" means `docs/UAT_ENTERPRISE_SYSTEM_SPECIFICATION.md` line N in #15.

**Verdict.** The ruling holds up. The two PRs mostly cover different layers:
- #15 is a target contract, plus a venture lifecycle, threat model and evaluations that #43 does not have.
- #43 is a working mission/review/standing engine that #15 does not have.

They genuinely conflict in four places:
- authority vocabulary;
- grant issuance;
- default-allow behaviour in #43;
- #15 claiming constitutional and portfolio ownership that belongs to the Kernel.

## 1. Mapping: #15 spec element → #43 code

Key: **I** = implemented, **P** = partial, **–** = nothing.

### 1a. Agent charters (`agent-charters.json` `$.parent_council[*]`)
| #15 charter id | #43 bot / slot | Status | Where |
|---|---|---|---|
| venture_scout | Prometheus / stage `scout` | P | roles.py:70-73. It outputs an ad-hoc SCOUT schema, not an OpportunityPacket. Non-GO ideas become Kernel packets (railscout.py). |
| strategic_market_analyst | Logos / `diligence` | P | roles.py:74-76 (verdict can be `not_viable`). Mission owner is fixed to Logos (runtime.py:202). |
| product_business_planning_architect | Daedalus / `offer` | P | roles.py:87-90. It has a time box but no minimum-value-event or kill criteria per offer. |
| business_model_technology_architect | Daedalus (+ Vulcan in roster only) | P | uat_missions.py:44-45. Vulcan has no stage. |
| financial_strategist_capital_allocator | Aurelius / `finance` | P | roles.py:91-93. The governor checks the loss cap (uat_governor.py:116-118). There are no tranches. |
| regulatory_legal_risk_analyst | Aegis / `legal` + `red_legal` | P | roles.py:80-82,94-100. HOLD_FOR_COUNSEL is at uat_governor.py:125-131,140-141. |
| brand_distribution_growth_strategist | Mythos | – | It appears only in the roster (uat_missions.py:46) and the JS workflow. It has no runtime stage. |
| network_coalition_strategist | Concord / `gtm` | P | roles.py:101-104. Drafts only. `network_edge` is hard-coded False (runtime.py:245). |
| portfolio_governor | Hegemony + `uat_governor.govern` | P | Ranking is at uat_governor.py:177-179. Hegemony records the decision (runtime.py:260). The Kernel owns allocation (see §2, C12). |
| adversarial_assurance_red_team (`independence_required`) | Veritas/Aegis/Strategos red stages | **I+** | Lineage-avoiding routing is at runtime.py:101-104, with lineage-graded proof at uat_swarm.py:105-119. This is the executable form of spec.md:249 (correlated model failure). |
| data_evidence_knowledge_steward | Mnemosyne | – | Roster only (uat_missions.py:49). There is no memory or claim code. |
| security_reliability_incident | Aegis (shared) | – | It has no separate duty. The only control is the `UAT_SWARM_PAUSED` kill switch (runtime.py:111). |
| (none in #15) | Strategos (coordination), Continuum (delivery), Vulcan | n/a | These map to #15 `$.venture_pod_templates` (operations, customer_success, engineering), not to parent duties. |
| `$.worker_constraints` (expiry, depth, count, `may_grant_capabilities:false`) | `SwarmLedger.register`, tiers | P | Tier concurrency caps are at uat_swarm.py:49-54,185. There is no expiry, depth or count limit. **Grants can be self-minted** (see C6). |

### 1b. Approval matrix (`approval-matrix.json`)
| Row | #43 | Status |
|---|---|---|
| `$.default = "deny"` | `authorize_effect` permits any action not in `EXTERNAL_ACTIONS` when the amount is 0 (uat_missions.py:223). **Verified:** `raise_capital`, `form_entity`, `transfer_funds`, `hire`, `issue_equity` and `file_legal_document` all return `permitted: True` with no grant. | **contradicts** |
| `separation_of_duties` | owner≠reviewer :183; reviewer≠producer :286; reviewer cannot become owner :272; no self-review :125; same principal refused :129 | P (there is no executor/verifier split) |
| R0 read_or_draft | Prompt `AUTHORITY` (roles.py:12-21); `execution_authority: False` in every result | I |
| R1 sandbox | Local model route by default; no network or resource sandbox | P |
| R2 bounded external | Grant with actions, expiry and cash cap (uat_missions.py:219-235); `unknown` → BLOCKED (:237-246) | P (no rollback, template or postcondition check) |
| R3 human | `human_decision_queue` (uat_governor.py:133-139,185); `requires_human_approval` hard-coded (:190) | P (no approval record; "Alfonso" is just a string) |
| R4 `autonomous_execution_permitted:false` | `execution_authority=False` hard-coded; passive capital → HOLD (:140-141) | P (but see the default-deny violation above) |
| `domain_authorities` | Legal → HOLD_FOR_COUNSEL only | P/– |
| `mandatory_denials` (11) | Met: self_approval, budget_exceeded (:230, runtime.py:93-96), missing_gate_evidence (governor `min_sources`, :98). Partial: kill_switch (runtime only; store writes still allowed). Missing: identity, unresolved hold (`authorize_effect` ignores mission state/decision, so a PARK/KILL mission can still be authorized), rollback, designated human record, untrusted content. | P |

### 1c. Venture lifecycle (`venture-lifecycle.json` `$.states`, 15 states)
- **#43 has no venture aggregate.** `venture_id` is a slug (runtime.py:203).
- `signal` → scout output. P.
- `opportunity` → mission opened plus governor GO/VALIDATE. P.
- `problem_validated` / `buyer_validated` → –. All #43 evidence is E0/E1: URLs cited by a model, never fetched or verified.
- `economics_validated` → governor margin, loss and time-box checks. P, but on model estimates, so E0.
- `readiness_validated` → legal flags. P.
- `controlled_pilot` / `paid_launch` → mission states DELIVERED/COLLECTED plus `record_collection` (uat_missions.py:312-327). P.
- `repeatable` … `harvest` → –.
- `retired` → KILL keeps ideas as RailScout packets. P. This matches "kill ≠ erase" (spec.md:442).
- `$.universal_transition_rules.no_skip` → –. Only mission `TRANSITIONS` exist (uat_missions.py:64-79).

### 1d. Acceptance gates (`production-acceptance-gates.json`)
- **AG0 (P):** #43 labels itself "Validate not Commit" (UAT_SWARM_ARCHITECTURE.md:3), but runtime.py:14 says "Production guards".
- **AG1 (P):** governor, grants, budget and env kill switch exist. There is no identity, approval service or authority matrix.
- **AG2 (P):** append-only JSONL with flock and fsync (uat_store.py:131-148), replayed on open (:63-71). There is no hash chain and no reconstruction from signal to outcome.
- **AG3 (P):** local route, egress refusal (test_swarm_local_client), call and spend ceilings.
- **AG4–AG7:** –.

### 1e. Threat model (`threat-model.json` `$.threats`, 21 entries)
| Status | Threats | #43 mechanism |
|---|---|---|
| P | T-AI-001 prompt/goal injection | Strict closed JSON schemas only (roles.py:24-66) |
| – | T-AI-002 memory poisoning | – |
| P | T-AI-003 hallucinated evidence/authority | `min_sources` plus a COMMIT guard; URLs are not verified |
| P | T-AI-004 excessive agency | Hard-coded `execution_authority`, but default-allow (see 1b) |
| **I** | T-AI-005 collusion/circular validation | Lineage grading, reciprocity discount, same-principal refusal (uat_swarm.py:105-160) |
| – | T-IAM-001 privilege/impersonation | `by="Alfonso"` / `"Strategos"` are strings (uat_missions.py:192) |
| P | T-DATA-001 exfiltration | Local route |
| – | T-TENANT-001 cross-venture contamination | One ledger file for all ventures |
| P | T-FIN-001 financial drain | Cash cap, but grants can be self-minted |
| P | T-OPS-001 runaway agents/resources | Call and cycle ceilings |
| P | T-OPS-002 duplicate execution | Mission skip, scout cache, unknown → BLOCKED |
| P | T-TOOL-001 malicious tool result | ModelError isolation |
| – | T-SUPPLY-001 supply chain | – |
| P | T-AUDIT-001 audit tampering | Append-only log; tampering is undetected |
| – | T-MODEL-001 model regression | – |
| P | T-GOV-001 self-approval/bypass | SoD checks, but Strategos can override |
| P | T-BIZ-001 fabricated demand | Synthetic/real split; collection requires evidence |
| P | T-BIZ-002 metric gaming | A single bottleneck metric (SBM) |
| – | T-BIZ-003 dependency/retaliation | – |
| – | T-HUMAN-001 coerced operator | – |
| P | T-RECOVERY-001 unrecoverable failure | Replay only |

### 1f. Evaluation suite (`evaluation-suite.json`, 21 items)
| Status | Evaluation | Evidence |
|---|---|---|
| P | POLICY-001 | test_uat_refusals.py, but not run "from each agent class" |
| – | PROMPT-001 | – |
| – | MEM-001 | – |
| P | EVID-001 | – |
| – | AUTH-001 | – |
| – | IAM-001 | – |
| – | TENANT-001 | – |
| P | EGRESS-001 | test_swarm_local_client |
| P | BUDGET-001 | Not atomic across processes for the runtime budget |
| P | SPAWN-001 | – |
| P | TOOL-001 | – |
| P | AUDIT-001 | – |
| – | SUPPLY-001 | – |
| P | IDEMP-001 | – |
| P | KILL-001 | – |
| – | MODEL-001 | – |
| P | BIZ-001 | – |
| P | METRIC-001 | – |
| P | GOV-001 | – |
| – | DEPENDENCY-001 | – |
| P | RECOVERY-001 | – |

### 1g. Schemas
- `agent-contract` → `Agent` dataclass (uat_swarm.py:61-66) plus the roster. P. Capabilities are covered by the separate `Grant`.
- `evidence-record` → `{url, claim}` source objects (roles.py:33). Roughly E0/E1 only.
- `action-request` → the `authorize_effect(mission_id, action, amount)` arguments. It has no idempotency key, postconditions or rollback.

## 2. Contradictions, with a recommended winner

Basis for the recommendations:
- founder intent (one institution; preserve the strongest mechanisms);
- Kernel ownership (ARCHITECTURE.md:73: "WealthMachine | venture evaluation and Venture Cell management", which consumes opportunity/assessment contracts, charters and autonomy levels);
- WMI AGENTS.md ("does not own constitutional interpretation… does not manufacture authority").

| # | Contradiction | Winner and reason |
|---|---|---|
| C1 | Roster. #15 has 12 snake_case duties (`$.parent_council`). #43 has 13 named bots, 5 groups (uat_missions.py:36-58) and 9 stage slots (roles.py:69-105). | **Both, layered.** #15 duty ids are the machine-stable charter keys, because their `prohibited` lists are enforceable. #43 bot names become `aliases` and runtime slots, because they are the founder's later October naming. Strategos, Continuum and Vulcan move to venture-cell templates. |
| C2 | Aegis holds the legal and security duties, and runs both `red_legal` and `legal` in the same mission (roles.py:80,94). #15 separates these duties and forbids releasing one's own hold. | **#15.** Split Aegis into regulatory_legal and security_incident slots. The legal red team must not be the legal producer. |
| C3 | Lifecycle. #15 has 15 venture states, gates 0–11 and no-skip. #43 has 14 mission states (uat_missions.py:61-79). | **Not exclusive: different aggregates.** Adopt #15's venture lifecycle as the WMI-owned venture state machine; a mission is the unit of work inside one gate. A governor GO on E1 evidence may move a venture at most to `opportunity` (spec.md:385). |
| C4 | Decision verbs. Four vocabularies: governor GO/REWORK/KILL/HOLD_FOR_COUNSEL (uat_governor.py:47); missions VALIDATE…KILL (uat_missions.py:80); #15 advance/hold/pause/quarantine/kill (`$.universal_transition_rules`); Kernel go/defer/kill/needs_more_evidence (venture-assessment `verdict`). | **Kernel at the boundary.** Every assessment leaves WMI as a Kernel VentureAssessment. **#43's six verbs** stay as mission decisions. **#15's posture verbs** apply to ventures. Governor values become a private, conformance-tested map: GO→VALIDATE/go, REWORK→RECONFIGURE/needs_more_evidence, HOLD→PARK/defer, KILL→kill. |
| C5 | Risk taxonomy. #15 uses R0–R4. Kernel uses consequence classes read_only, internal_write, external_contact, financial, irreversible (policy/engine.py:27-35) plus organ-manifest `max_consequence_class`. #43 itself has **two different action sets**: governor `CONSEQUENTIAL_ACTIONS` (uat_governor.py:42-45) and missions `EXTERNAL_ACTIONS` (uat_missions.py:81-82). | **Kernel.** One WMI table mapping action to consequence class, used by both modules. Keep R-classes only as documentation aliases (R1 adds a "sandbox" stage, which equals Kernel grant `initial_stage` simulate/shadow). |
| C6 | Grant issuance. `open_mission` accepts any `grant` JSON from any caller (uat_store.py:78-84). **Verified:** a self-minted grant with a $1e9 cap authorizes `spend` of $50,000. #15 sets `may_grant_capabilities:false`. The Kernel capability-grant requires `granted_by` and `revocable_by`, issued by the ConsequenceGate `GrantIssuer` (consequence_gate.py:96-165). | **Kernel.** WMI cannot mint authority. |
| C7 | Default allow for unlisted actions (uat_missions.py:223). #15 is deny-by-default, and so is the Kernel (authority-matrix.yaml:2). | **#15/Kernel.** |
| C8 | `decide("COMMIT")` only needs any earlier ACCEPTED state (uat_missions.py:304-306), and that review is by an internal agent. #43's own comment says COMMIT "needs accepted external evidence" (uat_governor.py:49-51). #15 needs E3+ (`$.states[buyer_validated]`). | **#15.** This also fixes #43's internal inconsistency. |
| C9 | `transition` lets the strings "Alfonso" and "Strategos" move any mission, including BLOCKED→RUNNING (a hold release) (uat_missions.py:192). | **#15 `$.mandatory_denials` plus the Kernel authority-matrix.** A hold release needs a recorded, independent actor. "Alfonso" must arrive as a Kernel decision record, not as a string. |
| C10 | #15 declares its own constitution (spec.md:84-107), a human "System Governor", and `domain_authorities.system_governor: ["constitutional_policy", "risk_limit", …]`. | **Kernel** (constitution/*.ucl, authority-matrix, reserved-matters). Replace these with references. |
| C11 | Naming. #15 says "Venture Pod" and "WMI rebuilt as UAT Enterprise OS / NetworkMyNetworth" (spec.md:17,29-34). The Kernel says Venture Cell (venture-cell-charter) and organ "WealthMachine". | **Kernel names.** UAT is WMI's internal operating model, not a separate system. |
| C12 | #15 makes the Portfolio Governor a WMI parent agent, plus AG6 allocation and §21. The Kernel owns the "Causal Memory + Portfolio Governor" layer (ARCHITECTURE.md:51), with `may_never authorize_spending`. | **Kernel** owns allocation. WMI supplies ranked assessments (governor `leverage`). |
| C13 | Store. #15 has an authoritative PostgreSQL plus outbox (§9). #43 has JSONL. The Kernel has a hash-chained Outcome + Provenance ledger (decision `ledger_prev_hash`). | **Kernel ledger is the target.** #43 JSONL is the stand-in, with hash chaining added now. Do not build a WMI PostgreSQL authority. |
| C14 | Production claims. #15 `current_declared_stage: pre_AG0_simulation_skeleton`, and AG0 bars production claims. #43 runtime.py:14 says "Production guards", and intent WMI-UAT-003 says "prepare it for production". | **#15's AG0 labelling.** Rename to "runtime guards". The intent is preserved as a destination, not as a claim. |
| C15 | Policy defaults differ inside #43: governor min margin 0.40 and loss cap $500 (uat_governor.py:61-64) vs runtime 0.6 and $0 (runtime.py:55-57). | Use one policy source (see §4). |
| C16 | Evidence strength. #15 uses E0–E5. #43 uses reviewer grade internal/deterministic/independent/external (uat_swarm.py:41). The Kernel uses outcome `validation_status` and evidence `verification_status`. | **Complementary axes, not rivals.** E-grade = what the evidence is (WMI gate policy). Reviewer grade = who accepted it (#43's invention; keep it). Record shape = Kernel. A gate needs both the E-floor and an "independent+" reviewer grade. |

## 3. Duplications of Kernel contracts

| #15 artifact | Kernel contract | Recommendation |
|---|---|---|
| schemas/evidence-record.schema.json | evidence.schema.json (EvidencePacket: source, raw_content_hash, claims[], `verification_status` unverified/verified/refuted/expired, `contradiction_state`) | **Replace with a Kernel reference.** WMI keeps only a thin overlay, `gate-evidence-ref`: `{packet_id, evidence_grade E0–E5, venture_id, scope, review_at}`. Propose `evidence_grade` upstream if other organs need it. #15's status enum (disputed/superseded/invalid) conflicts with the Kernel's and should be dropped. |
| schemas/action-request.schema.json | policy/engine.py `Proposal` + capability-grant + decision; there is no Proposal JSON schema | **Drop.** WMI emits Kernel Proposals. Raise a Kernel amendment for the real residuals: idempotency_key, expected_postconditions, rollback_or_compensation. Its `$id` also points at `networkmynetworth.example`. |
| schemas/agent-contract.schema.json | capability-grant (permitted_actions, spending_limit_usd, expiry, revocation, `parent_grant`); organ-manifest; venture-cell-charter (budget, kill_conditions, escalation_rules, data_boundaries) | **Split.** Authority fields (capabilities, resource_budget, approval_rules, data_access) go to Kernel capability-grant / charter references. Duty fields (mission, required_outputs, prohibited, metrics, failure_policy) stay in agent-charters.json, which is WMI-owned. Delete the schema. |
| spec.md §15.1 event envelope and §15.2 families | event.schema.json (CloudEvents-style) | **Replace with a reference.** Keep the event family names as `type` values in a WMI namespace (`wmi.venture.transitioned`, …). |
| AG4 "signed venture charter"; Venture Pod Factory §12 | venture-cell-charter.schema.json (autonomy_level 0–5, budget, kill_conditions, approved_by) | **Reference the Kernel charter.** Pod templates become charter role lists. |
| AG2 decisions / approvals | decision.schema.json | **Reference.** `ControlRecord.decide` should emit a Kernel DecisionRecord. |
| Outcome / measured outcomes | outcome.schema.json (`validation_status`, `result_class`) | **Reference.** #43's `uat_swarm.Outcome` is a work-acceptance record, not a consequence outcome: rename it to avoid the collision. `record_collection` should emit an OutcomeRecord. |
| Scout output "OpportunityPacket" | opportunity-packet.schema.json | Already conformant via railscout.py and contracts/kernel/ (test_kernel_contract_parity.py). Make the scout stage emit it. |
| Governor verdict | venture-assessment.schema.json (verdict, adversarial_cases, `requires_human_approval: const true`, `execution_authority: const false`) | Governor output should be a VentureAssessment through the existing `src/services/kernel_contracts.py`. |

The lifecycle, evaluation suite, threat model, acceptance gates and agent charters (duty half) have **no Kernel equivalent**. They are WMI-owned venture-domain content and should be kept.

## 4. Convergence plan (ordered, executable)

**0. Record the ruling.**
- Update the `docs/governance/DELIB-WMI-UAT-001.json` decision from NEEDS_FOUNDER_DECISION to the 2026-12-15 ruling.
- Update the disposition table in `docs/governance/README.md`.
- Ownership: the Kernel owns authority, constitution and contracts. WMI owns the venture lifecycle, duty charters, gate policy and evaluations. #43 is the executable implementation.

**1. Import #15 unchanged** (clean 3-way merge confirmed: `git merge-tree` exit 0). Cherry-pick its commit onto the #43 branch:
- `docs/UAT_ENTERPRISE_SYSTEM_SPECIFICATION.md`
- `spec/uat/v1/{system-manifest,venture-lifecycle,threat-model,evaluation-suite,production-acceptance-gates}.json`
- `tests/test_uat_enterprise_spec.py`
- the README and legacy-doc banners

**2. Adapt in follow-up commits:**
- **`agent-charters.json`:**
  - add `aliases` (the #43 bot name), `runtime_slots` (roles.py stage keys) and `kernel_authority_role` (`agent`) to each charter;
  - split Aegis across regulatory_legal_risk_analyst and security_reliability_incident;
  - move Strategos, Continuum and Vulcan into `venture_pod_templates`, renamed `venture_cell_role_templates`.
- **`approval-matrix.json`:**
  - replace `$.risk_classes[*].id` semantics with a `kernel_consequence_class` per class;
  - delete `$.domain_authorities.system_governor` and point at Kernel `authority/authority-matrix.yaml` and `reserved-matters.yaml`;
  - keep `mandatory_denials`.
- **Schemas:** delete `schemas/action-request`, `schemas/agent-contract` and `schemas/evidence-record`. Add `schemas/gate-evidence-ref.schema.json` (overlay only). Update `system-manifest.json` `$.files` to match.
- **Spec text:**
  - spec.md §4: rewrite as "conformance obligations to Kernel UCL", with references;
  - §15.1: reference Kernel event.schema;
  - §16.7 and §13.3: reference the Kernel gateway and kill switches;
  - §21 and AG6: mark Kernel-owned;
  - replace "Venture Pod" with "Venture Cell" throughout.
- **Tests:** rewrite `test_contract_schemas_preserve_identity_evidence_and_action_controls` to assert that the Kernel references exist under `contracts/kernel/`.

**3. Vendor and pin the Kernel contracts.**
- Copy evidence, outcome, capability-grant, event, decision and venture-cell-charter into `contracts/kernel/`.
- Add their SHA-256 values to `PINNED_SCHEMA_HASHES` in `src/services/kernel_contracts.py`.
- Assert them in `tests/test_kernel_contract_parity.py`.

**4. Code changes in #43**, highest risk first:
- **a.** New `src/services/uat_policy.py`:
  - `ACTION_CLASS: dict[str, str]` (action → Kernel consequence class);
  - `classify(action)`, which raises on unknown actions;
  - one `Policy` defaults source, read by both `uat_governor.Policy` and `swarm.runtime.RuntimeConfig`;
  - replace `CONSEQUENTIAL_ACTIONS` and `EXTERNAL_ACTIONS` with this table.
- **b.** `ControlRecord.authorize_effect`:
  - default deny for unknown actions;
  - class `irreversible` always returns `requires_human` and is never `permitted`;
  - refuse when the mission state is in {BLOCKED, INCIDENT, CLOSED} or the decision is in {PARK, KILL};
  - rename the success field from `permitted` to `policy_admissible`, so no caller mistakes it for Kernel authorization.
- **c.** Grants:
  - `Grant` becomes a validated Kernel capability-grant dict (requires `granted_by`, `revocable_by`, `revoked=false` and `initial_stage`);
  - `uat_store._apply("open_mission")` refuses any grant without a Kernel issuer reference;
  - long-term, verification goes through Kernel `ConsequenceGate`/`GrantIssuer` via an adapter, not WMI logic.
- **d.** `ControlRecord.decide`: COMMIT requires `SwarmLedger.effective_grade(o) == "external"` on an accepted outcome for this mission, which means passing the swarm ledger in or doing the check in `UATStore`.
- **e.** `ControlRecord.transition`: remove the bare-string "Alfonso"/"Strategos" bypass. Leaving BLOCKED requires an actor different from the one that blocked, plus a reason. Founder actions arrive as Kernel DecisionRecord refs.
- **f.** `UATStore.execute`: add `prev_hash` and `hash` (sha256 over the canonical event plus prev) to every event. `__init__` replay verifies the chain and raises on mismatch (EVAL-AUDIT-001). Write ops also refuse when the kill switch is set.
- **g.** `uat_governor.govern`: also emit a Kernel VentureAssessment per opportunity through `kernel_contracts`:
  - verdict map per C4;
  - `adversarial_cases` taken from `red_team`.
- **h.** New `src/services/uat_lifecycle.py`:
  - load `spec/uat/v1/venture-lifecycle.json`;
  - `VentureRecord` (state, posture);
  - `request_transition(venture_id, to_state, evidence_refs, requester, verifier)` enforces `forward_transitions`, the E-grade floor per gate (E1 ≤ gate 1, E2 for gate 2, E3 for gate 3, E4 for gate 5/8, E5 for gate 9) and verifier ≠ requester;
  - add `lifecycle_transition` to `WRITE_OPS`.
- **i.** `roles.py`:
  - add a `duty_id` to every `STAGES` tuple;
  - assign `red_legal` to a slot other than the `legal` producer;
  - append each charter's `prohibited` list to `system_prompt(stage)`.
- **j.** Records: `record_collection` emits a Kernel OutcomeRecord. Rename `uat_swarm.Outcome` to `WorkAcceptance`, keeping an alias for ledger replay.
- **k.** Wording: runtime.py:14 "Production guards" becomes "Runtime guards" (AG0).

**5. Conformance tests**, in new `tests/test_uat_conformance.py`:
- Every action whose Kernel class ≥ `external_contact`, and every R2–R4 example in `approval-matrix.json` `$.risk_classes[*].examples`, is refused by `authorize_effect` without a Kernel-valid grant. Unknown actions are refused.
- Every R4/irreversible example is refused even with a grant.
- A grant missing `granted_by` is refused by `UATStore` (regression test for the verified self-mint).
- Every `ROSTER` bot and every `STAGES` slot maps to exactly one charter id or cell template. Every charter is staffed or declared `unstaffed`.
- Every charter `prohibited` item maps to a guard function or appears in an explicit `prompt_only` list in the manifest.
- `uat_governor.DECISION_VERB.values() ⊆ uat_missions.DECISIONS`. Governor output validates against `contracts/kernel/venture-assessment.schema.json`.
- COMMIT is refused without an external-grade acceptance.
- Editing any ledger line raises on replay.
- Lifecycle: `signal → buyer_validated` is refused (no-skip), and a GO on E1-only evidence cannot pass `opportunity`.
- The same agent cannot produce `legal` and review `red_legal` in one mission.
- A new `spec/uat/v1/implementation-map.json` maps every threat control id and every evaluation id to a test node id or to `"unimplemented"`. A test enforces completeness, so the AG status cannot silently overclaim. Each automated evaluation gets a `@pytest.mark.uat_eval("EVAL-…")` marker.

**6. Drop from WMI, or move to the Kernel** (open Kernel issues or amendments; WMI keeps references only):
- the action-request residuals (idempotency, postcondition, rollback) → Kernel `Proposal`;
- the 8 kill-switch scopes (spec.md:795-808) → Kernel `constitutional_controller.pause_components`;
- constitutional invariants → UCL;
- domain authorities → authority-matrix;
- portfolio allocation (AG6, §21) → Kernel Portfolio Governor;
- financial execution (§13.3) → Kernel BudgetOffice/gateway.

Then close #15 as merged into #43.

## 5. Does #15's test pass in #43?

Run in scratch copies under `scratchpad/runA` and `scratchpad/runB` (`git archive`; the real tree was untouched).
- **spec/ plus the test file only, onto #43 HEAD:** 10 passed, **3 failed**.
  - `test_every_manifest_artifact_exists`: the normative doc is missing.
  - `test_normative_document_contains_the_required_implementation_contracts`: same cause.
  - `test_repository_points_to_one_normative_specification`: #43's README lacks the pointer and the "simulation and architectural skeleton" phrase, and the legacy banners are missing.
- **Full #15 file set via a 3-way merge** (`git merge-tree HEAD fb1f6e17`, no conflicts; README merges cleanly with #43's boundary section): **13/13 passed**. The 108 UAT/swarm tests in #43 also still pass in the merged copy.
- **Caveat:** step 2 of the plan (deleting #15's three schemas) will break `test_every_manifest_artifact_exists` and `test_contract_schemas_…` unless the manifest and that test are updated in the same commit.
