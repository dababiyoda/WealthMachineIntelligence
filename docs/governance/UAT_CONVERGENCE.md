# UAT convergence: one institution, one owner per piece

**Ruling (founder, 2026-12-15):** converge PR #15 and PR #43. #43 is the first executable implementation of #15's specification. Intent `WMI-UAT-008`; deliberation `DELIB-WMI-UAT-001` (decision RETAIN, approved).

**Done:**
- #15's branch (`agent/add-uat-enterprise-system-specification`, fb1f6e17) was merged into #43 at 99902ef, keeping its authorship.
- An independent audit found the contradictions; it is kept in [`UAT_CONVERGENCE_AUDIT.md`](UAT_CONVERGENCE_AUDIT.md) and numbered C1–C16 below.
- Neither PR is merged into `main`. Merging follows branch protection and review. Graduation to public deployment is the founder's alone.

## Canonical ownership

| Piece | Owner | Status in this branch |
|---|---|---|
| Constitution, authority matrix, reserved matters | Kernel | #15's own constitution text is superseded by the Kernel's (C10). Spec edit still owed. |
| Consequence classes (read_only to irreversible) | Kernel | WMI maps every action onto them in `src/services/uat_policy.py`; unknown actions are refused (C5, C7). **Done.** |
| Capability grants | Kernel ConsequenceGate | The WMI store refuses grants supplied by a caller (C6). **Done.** |
| Portfolio allocation, kill-switch scopes, financial execution | Kernel | WMI supplies ranked assessments only (C12). No WMI allocator was built. |
| Outcome and provenance ledger | Kernel (target) | The WMI JSONL ledger is a stand-in, now hash-chained and tamper-evident (C13). **Done.** |
| Venture evaluation and the venture lifecycle | WMI | #15's lifecycle governs ventures, and #43's missions are the units of work inside each gate (C3). |
| Decision verbs | Kernel at the boundary, WMI inside | Governor to mission-verb map exists. The Kernel `VentureAssessment` emission is owed (C4). |
| Roles | WMI | #15's duty ids are the charter keys, and #43's bot names are aliases (C1). The legal red team and the legal producer now run on separate lineages whenever two exist (C2, partial). |
| COMMIT | WMI under #15's evidence floor | Needs real, non-synthetic collected cash, and rehearsal money never earns it (C8). **Done.** |
| Mission transitions | WMI, owner-only | The "Alfonso"/"Strategos" name bypass has been removed (C9). **Done.** |
| Naming | Kernel | "Venture Cell", not "Venture Pod"; UAT is WMI's operating model, not a separate system (C11). Spec text edit still owed. |
| Stage labelling | #15's AG0 | "Production guards" is now "Runtime guards (pre-AG0)" (C14). **Done.** |
| Policy defaults | One source | One action policy is done. The governor and runtime numeric defaults still differ (C15) and are owed. |
| Evidence grade | Both axes | The E-grade records what the evidence is; the reviewer grade records who accepted it (C16). The E-grade floors (`uat_lifecycle.py`) are owed. |
| Research and refinement | RailScout | Wire contract `docs/RAILSCOUT_LOOP_CONTRACT.md`. The receiver is RAILSCOUT#13, and the loop is proven in `tests/test_railscout_roundtrip.py`. |

## Still owed (engineering, no founder input needed)

1. The governor emits a Kernel `VentureAssessment` at the WMI boundary (C4).
2. `uat_lifecycle.py` with E-grade floors per gate. A GO on E1 evidence moves a venture at most to `opportunity` (C3, C16).
3. Replace #15's three local schemas (action-request, agent-contract, evidence-record) with Kernel references, in one commit with its manifest and test. Vendor and pin the six further Kernel schemas used.
4. Bring governor and runtime numeric defaults into one policy source (C15).
5. Spec text: Venture Pod becomes Venture Cell, §4 is rewritten as conformance to the Kernel UCL, and the constitution and allocation sections point to the Kernel (C10, C11, C12).
6. An `implementation-map.json` completeness test from #15's sections to code.

## Owed by people, not code

- **Close #15 as merged into #43.** This is the author's or founder's action. A comment has been left on #15.
- **Kernel work-board claim (`uniimente-kernel#96`).** An authorized Kernel maintainer must post or reconcile it. This session cannot post Kernel issues and will not route around that.
