# What was asked, and what actually runs (2026-12-23)

Scope: WealthMachine only. "Tested" means automated tests on invented data in this repository. Nobody outside has checked any of it.

## Status words

| Word | Meaning here |
|---|---|
| Tested | Runs and is covered by tests. The author of the code also wrote the tests. |
| Combined | Also passes with the other organs' branches installed together. |
| Rehearsed | Run start to finish with synthetic customers and money. |
| Validated outside | Confirmed by someone outside the institution. **Nothing here has reached this.** |
| Commercially proven | Real, collected revenue. **$0.** |

## Founder directive against the code

| Directive | State | Where | Still missing |
|---|---|---|---|
| Economic doctrine in the reasoning | Tested | `uat_policy`, `uat_governor`, `uat_thesis` (control layers, substitution, stage gates) | The governor scores what models tell it. No real outcome has ever corrected a score. |
| Evidence before contact | Tested, Combined | `desk_evidence`, `desk_tests.json` | Two records so far. Matching is by wording. |
| Buyer evidence into later verdicts | Tested | `buyer_test` (`template`, `score`, registry record) | Real conversations. Needs the founder's authorization. |
| Complexity earns its place | Tested | `src/swarm/cognition.py`, [results](../benchmarks/COGNITION_2026-12-23.md) | Synthetic cases only. |
| Capability growth and reuse | Rehearsed | `swarm/capabilities.py`; the Kernel's Genesis stays the owner | The Kernel has no intake through which an organ can hand it a capability gap. |
| Compounding, positive and negative | Tested | `feedback.Knowledge`, `desk_tests.json`, RailScout loop | No shared home for lessons in the Kernel contracts, so they stay local. |
| Full lifecycle under disruption | Rehearsed | `rehearsal.py`, `test_rehearsal_disruptions.py`, `test_uat_chaos.py` | Market behaviour is assumed, not observed. |
| Runs unattended, on any machine | Tested | `supervisor.py`, `portable.py`, `deploy/` | Never installed on a machine the founder owns. Service hardening is not tested. |
| One institution | Combined | [Integration order](UAT_CONVERGENCE.md#integration-order-checked-2026-12-23-nothing-merged) | No PR is merged. |

## Weaknesses the directive named

| Weakness | What stops it | Test | Gap |
|---|---|---|---|
| Caller sets its own state | Fields a mission must earn are refused at opening | `test_a_mission_cannot_be_opened_with_what_it_must_earn` | |
| Fabricated acceptance | The producer cannot review; a rejection needs a repair | `test_producer_cannot_self_accept` | Names are not identities |
| False evidence promotion | A grade is capped at what the ledger supports | `test_a_grade_the_ledger_cannot_support_is_refused` | |
| Unauthorised budget increase | Grants from callers are refused; loss cap defaults to $0 | `test_store_refuses_self_issued_grants`, `test_grant_scope_and_cash_cap` | Several processes sharing one budget are not tested; the supervisor allows only one |
| Stale permission | Expired grants are refused | `test_expired_grant` | |
| Revoked credential | **Nothing in WMI** | | Needs Kernel machine passports |
| Getting round a legal hold | Someone else must release it, with a reason | `test_a_held_venture_stays_put_until_someone_else_releases_it` | Names are not identities |
| Doing it twice | Same key, same charge; one decision for each mission | `test_a_capture_whose_reply_was_lost_is_asked_again_and_charged_once`, `test_uat_chaos.py` | Never tried on a real outside action |
| Unknown outcome | Blocks instead of retrying; the processor is asked again under the same key | `test_uncertain_external_result_blocks_instead_of_retrying` | |
| Unverified reviewer | **Declared, not proven** | `test_names_are_not_identity` shows that a name grants nothing | Needs authenticated Kernel identity |
| Unauthorised settlement | Live mode and live keys are refused | `test_live_mode_refuses` | |
| Recovery rewriting history | Hash chain; an unfinished line is kept in a `.torn` file | `test_interrupted_writes.py` | Newest lines removed while the program is closed go unnoticed |
| Rehearsal passed off as revenue | Synthetic money cannot enter a real mission or earn COMMIT | `test_rehearsal_cash_never_earns_commit`, `test_synthetic_never_enters_real_mission` | |

## Found and fixed while checking

- A process that died between two ledger writes left its mission stuck for good. Only missions already running were resumed.
- One half-written line in the capability registry stopped every later cycle.
- A decided mission whose process then died was never credited, and its venture never retired.
- A separate agent then proved eight more faults, all fixed (`test_resume_regressions.py`). The worst: after a restart, two ideas with long similar names could swap verdicts, and a legal hold a person had released could return.
- The founder checklist listed an LLC and a domain as needed to send one email. They are not legal conditions.

## The bottleneck

Real answers from buyers. The count of completed, authorized buyer conversations is **0**. The gaps above either wait on that or belong to the Kernel.
