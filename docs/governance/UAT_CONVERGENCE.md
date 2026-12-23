# UAT convergence: one institution, one owner per piece

**Ruling (founder, 2026-12-15):** converge PR #15 and PR #43. #43 is the first executable implementation of #15's specification. Intent `WMI-UAT-008`; deliberation `DELIB-WMI-UAT-001` (decision RETAIN, approved).

**Done:**
- #15's branch (`agent/add-uat-enterprise-system-specification`, fb1f6e17) was merged into #43 at 99902ef, keeping its authorship.
- An independent audit found the contradictions; it is kept in [`UAT_CONVERGENCE_AUDIT.md`](UAT_CONVERGENCE_AUDIT.md) and numbered C1–C16 below.
- Neither PR is merged into `main`. Merging follows branch protection and review. Graduation to public deployment is the founder's alone.

## Canonical ownership

| Piece | Owner | Status in this branch |
|---|---|---|
| Constitution, authority matrix, reserved matters | Kernel | Spec §4 is now a table of WMI's obligations under the Kernel's constitution, each citing its Kernel source (C10). **Done.** |
| Consequence classes (read_only to irreversible) | Kernel | WMI maps every action onto them in `src/services/uat_policy.py`; unknown actions are refused (C5, C7). **Done.** |
| Capability grants | Kernel ConsequenceGate | The WMI store refuses every grant supplied by a caller (C6). The audit suggested validating grants here instead; refusing all of them is stricter, so no validator was built. **Done.** |
| Portfolio allocation, kill-switch scopes, financial execution | Kernel | WMI supplies ranked assessments only (C12). Spec §13.3, §16.7, §21 and AG6 say so. **Done.** |
| Outcome and provenance ledger | Kernel (target) | The WMI JSONL ledger is a stand-in, now hash-chained and tamper-evident (C13). `uat_store kernel_records` reads it back as Kernel DecisionRecords and OutcomeRecords. Removing the newest lines while the program is closed is not detectable without a second copy. **Done, within that limit.** |
| Venture evaluation and the venture lifecycle | WMI | `src/services/uat_lifecycle.py` enforces #15's lifecycle for ventures; #43's missions are the units of work inside each gate (C3). WMI refuses `controlled_pilot` and every later gate. **Done.** |
| Decision verbs | Kernel at the boundary, WMI inside | Every governor verdict also leaves as a validated Kernel `VentureAssessment`, with the same packet id RailScout receives (C4). **Done.** |
| Roles | WMI | #15's duty ids are the charter keys, and #43's bot names are aliases (C1). Every bot has one home, every charter is staffed or says why not, and each charter's prohibitions are in its prompt. The legal red team is Veritas and the legal producer is Aegis: different roles always, and different model lineages when two exist (C2). **Done.** |
| COMMIT | WMI under #15's evidence floor | Needs real, non-synthetic collected cash, and rehearsal money never earns it (C8). **Done.** |
| Mission transitions | WMI, owner-only | The "Alfonso"/"Strategos" name bypass has been removed. Leaving BLOCKED needs a different actor from whoever set it, and a reason (C9). **Done.** |
| Naming | Kernel | "Venture Cell", not "Venture Pod"; UAT is WMI's operating model, not a separate system (C11). **Done.** |
| Stage labelling | #15's AG0 | "Production guards" is now "Runtime guards (pre-AG0)" (C14). **Done.** |
| Policy defaults | One source | `uat_policy.Policy` holds the only defaults: $0 loss cap, 30 days, 60% margin, two sources (C15). The governor and the workflow used to default to $500 and 40%. **Done.** |
| Evidence grade | Both axes | The E-grade records what the evidence is; the reviewer grade records who accepted it (C16). A gate needs both. A claimed grade is capped at what the ledger supports: E3 needs outside acceptance, E4 real collected cash, E5 two separate collections. **Done.** |
| Research and refinement | RailScout | Wire contract `docs/RAILSCOUT_LOOP_CONTRACT.md`. The receiver is RAILSCOUT#13, and the loop is proven in `tests/test_railscout_roundtrip.py`. |

## Engineering: finished 2026-12-23

All six items this page listed as owed are built, along with the rest of the audit's plan. [`implementation-map.json`](../../spec/uat/v1/implementation-map.json) records, for every threat control, evaluation and charter prohibition, which test enforces it or what is missing. No control or evaluation is marked fully implemented, and no acceptance gate is claimed.

One hole the audit missed was found and closed on the way: `open_mission` accepted any field, so a caller could open a mission already `COLLECTED` with a `COMMIT` decision. An action type that nobody has classified now also reaches the founder's queue instead of being dropped.

## What is missing, and why it is not built here

- **Needs the Kernel connected:** authenticated agent identities, verified approvals, scoped kill switches, and an independent copy of the ledger. Building WMI versions would create a second authority.
- **Needed before a second real venture:** separate storage per venture (`EVAL-TENANT-001`). With no customer data in the system, it would protect nothing today.
- **Upstream proposal:** the Kernel's Proposal has no idempotency key, expected postconditions or rollback. A Kernel maintainer decides whether to add them.
- **The cycle benchmark is older than the prompts.** Charter prohibitions were added to every prompt after those scores were measured. The newer [architecture comparison](../benchmarks/COGNITION_2026-12-23.md) answers a different question: how many model calls a verdict is worth.

## Owed by people, not code

- **Close #15 as merged into #43.** This is the author's or founder's action. A comment has been left on #15.
- **Kernel work-board claim (`uniimente-kernel#96`).** Read directly on 2026-12-23. See "Work-board claim" below.

## Integration order (checked 2026-12-23, nothing merged)

The heads below merge without text conflicts, and the combined tree passes 704 tests: `main` ec82b80 with #43, #44, #45, #47, #50 and #51, Kernel 13a68372 installed, DALEOBANKS at 664ac98c and RAILSCOUT at 0c2c21c. The combination exists only in a scratch copy. #43 was at 766028c.

| Step | Merge | Why here | Undo |
|---|---|---|---|
| 1 | DALEOBANKS#96 (664ac98c) | #45 and #47 read `stated_evidence`, which DALEOBANKS `main` does not send. | Revert the merge |
| 2 | WMI #44, then #45, #47, #50, #51 | They stack on the branch of #44. Each needs its base changed to `main` as the one below it lands. #50 carries the newest Kernel pin, 13a68372. | Revert in reverse order |
| 3 | WMI #43 | Conflicts with none of them. Landing it after #50 moves the Kernel pin once, not twice. Keep #50's pin. | Revert the merge; the UAT ledger is a separate file that nothing else reads. A ledger written before hash-chaining is refused, not converted: start a new file and keep the old one |
| 4 | RAILSCOUT#13 (0c2c21c) | Any time. Until it lands, ideas wait in WMI's outbox and nothing is lost. | Revert the merge |
| Not yet | WMI #48 and #49 | Both conflict with #47's stack in `opportunity_intake.py`; #49 also in `ci.yml`. This is so with or without #43. Their author has to rebase. | |

**Version hazard for the Kernel maintainer.** Three different Kernel commits are pinned across these PRs (4999acff in #43, e7dc0cbc in #44, 13a68372 in #50). All three call themselves version 0.1.2 with different contents, so `pip` may keep an installed copy instead of replacing it. CI is safe because it starts clean. A long-lived machine is not: reinstall with `--force-reinstall`, or give each boundary release its own version number.

**Overlap to settle:** #48 adds underwriting critics to the same assessment path that #43's red team feeds. They do different jobs today: #48 judges Kernel packets, #43 judges ideas before they become packets. One owner should decide whether they stay separate.

## Work-board claim

- **What exists:** [comment 6853656353](https://github.com/dababiyoda/uniimente-kernel/issues/96#issuecomment-6853656353), 2026-11-13, relayed by another session. It calls itself a notice, not a lock. Its reviewer line reads "unassigned" and its recheck date passed on 2026-11-14.
- **What is stale in it:** the head (0fc8223), the 26-file list (now over 100), and the question it left for the founder, which the 2026-12-15 ruling answered.
- **Conflict:** none on files. No other claim on the board names #43's files. The open question is responsibility, with #48 above.
- **What reconciling takes:** a maintainer or the founder names a reviewer and integrator for #43, and says whether #48 and #43 keep separate owners.

Text ready to post as a new check-in, once the founder agrees:

> **Check-in: WealthMachineIntelligence #43, replaces comment 6853656353.** Draft, consequence-inert, base `main`. The founder ruled on 2026-12-15 that #15 and #43 converge, with #43 as the first implementation; #15's branch is merged into it. Files: `src/services/uat_*`, `journal.py`, `desk_evidence.py`, `buyer_test.py`, `src/swarm/`, `spec/uat/`, `docs/governance/`, their tests, and one hook in `opportunity_intake.py`. No text conflict with #44, #45, #47, #48, #49, #50 or #51. Shared responsibility with #48 (critics) is unresolved. **Needed:** a named reviewer and integrator. No merge until then. A claim is a notice, not a lock or an authority.
