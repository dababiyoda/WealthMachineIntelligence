# Challenge: the credentialing buyer test

> **Superseded 2026-12-23 by [`BUYER_TEST_PACKAGE.md`](BUYER_TEST_PACKAGE.md).** The free test this page proposed as Step 0 was run on public records. It ended the original offer. The package holds the redesigned test. This page is kept for its reasoning.

Status: **analysis only.** This document authorizes no contact, test, spend or registration. It challenges a pending founder decision (WMI-UAT-007: "Founder approves or rejects the credentialing buyer test") and recommends what to put in front of the founder instead.

## 1. What the repository actually says

Everything below was found by `grep -rn -i credential docs/ src/ .claude/` and `git log -p --all -S credentialing -- docs`. No run output for this cycle is committed (`runs/` is git-ignored), so the offer's price, buyer, outreach drafts and Fermi text are **not in the repository** and are not reconstructed here.

| Source | Text |
|---|---|
| `docs/governance/uat-intents.json`, WMI-UAT-007 `evidence_refs` | "run top2-2026-10-23: 1 VALIDATE (credentialing deadline audit), 1 PARK kept for RailScout" |
| same, `next_review_trigger` | "Founder approves or rejects the credentialing buyer test." |
| same, `unresolved_questions` | "Approve the buyer test, its outreach drafts and terms?" |
| `docs/governance/DELIB-WMI-UAT-001.json`, `counterevidence` | claim "There is demand for the validated offer", tier `model_output`, reference "top2-2026-10-23 governor output", finding "Expected paid commitments 0.7 in 14 days; the market red team refuted the original offer." |
| same, disadvantage D3 | "Buyer evidence needs founder-authorized contact." Review trigger: "Approval of the credentialing buyer test." |
| `.claude/workflows/uat-income-loop.js` (finance stage) | `expected_paid_commitments_14d`: "estimate from 10 buyer conversations"; Aurelius is told to estimate "paid commitments from 10 buyer conversations (Fermi, with anchors)". |

So the 0.7 is a **model output** (Aurelius) of the 2026-10-23 seeded run, framed against **10 buyer conversations**, for an offer the record calls a "credentialing deadline audit". The deliberation record itself files it as counterevidence to demand. It passed the governor because one non-critical refutation does not kill (`uat_governor.assess`: kill needs two refutations or one critical one).

## 2. The 0.7 as a Fermi chain

The only structure the record gives is "from 10 buyer conversations". Written as reach × reply × conversion:

```
E[paid in 14d] = sends × P(reply → conversation) × P(paid | conversation)
              = (10 conversations)               × P(paid | conversation)
0.7            = 10 × p   →   implied p = 7% per conversation
```

| Input | Value | Status |
|---|---|---|
| Conversations | 10 | **Assumption**, set by the workflow prompt, not by any channel measurement. |
| Sends needed to get 10 conversations | 10 / reply rate; at an assumed 5% cold-reply rate, 200 sends | **Assumption**. No reply rate appears anywhere in the record. |
| P(paid \| conversation) | 7% | **Implied** by 0.7 / 10. Not measured; the market red team refuted the original offer. |
| Time to first paid commitment inside 14 days | assumed feasible | **Assumption**. The buyers' own procurement cycle is not in the record. |

Two consequences follow from the arithmetic alone, before any market fact:

1. **The test cannot fail informatively.** If paid commitments are roughly Poisson with mean 0.7, P(zero sales) = e^-0.7 ≈ **50%** even when the estimate is exactly right. A zero result would not distinguish "no demand" from noise, and a one-sale result would not distinguish 7% from 2%.
2. **To be ~95% sure of at least one sale if p really is 7%** you need about **43 conversations** (0.93^43 ≈ 0.044), i.e. on the order of 860 cold sends at a 5% reply rate (assumption). That is not a small test, and every send is a founder-approved `contact` effect that today also lacks the CAN-SPAM postal address (see `FOUNDER_AUTHORIZATION_PACKAGE.md`).

## 3. Current market facts (primary or near-primary sources)

- **Recredentialing is on fixed public clocks.** NCQA requires recredentialing every three years ([NCQA blog](https://www.ncqa.org/blog/ncqas-credentialing-standards-ensure-safety-and-integrity-of-practitioner-networks)). Medicare providers other than DMEPOS revalidate every five years, DMEPOS every three, with off-cycle requests possible ([42 CFR 424.515](https://www.ecfr.gov/current/title-42/chapter-IV/subchapter-B/part-424/subpart-P/section-424.515); [CMS Revalidations](https://www.cms.gov/Medicare/Provider-Enrollment-and-Certification/Revalidations)). CAQH ProView profiles must be re-attested at least every 120 days (180 in Illinois) or they expire for payers ([Priority Health reminder](https://sitecore-cd-prod.priorityhealth.com/provider/manual/news/standards/03-10-2022-make-sure-to-re-attest-with-caqh-every-120-days); [Maryland CAQH quick reference](https://health.maryland.gov/pophealth/Documents/Local%20Health%20Department%20Billing%20Manual/LHD%20Billing%20Manual%20V32/Section%20VII%20Cred%20and%20Contract/CAQH%20Proview%20PR%20QuickRef.v2.pdf)).
- **The Medicare deadline is already public data.** CMS publishes a monthly *Revalidation Due Date List* (CSV and API) of providers due in the next six months, with group and reassignment subfiles ([data.gov catalog](https://catalog.data.gov/dataset/revalidation-due-date-list-12dda)). A "deadline audit" for the Medicare clock is therefore a lookup anyone can run for free. That caps its price and its moat.
- **The verification rail is being consolidated by incumbents now.** CertifyOS announced a national shared-credentialing network with UnitedHealthcare, Cigna and Centene as launch payers, going live fall 2026: clinicians submit their CAQH ID once and CertifyOS performs primary-source verification for participating payers. The same report cites >$2B/yr spent on verification and $200–500 per provider per recredentialing cycle for payers ([HIT Consultant, 2026-09-23](https://hitconsultant.net/2026/09/23/certifyos-launches-national-shared-credentialing-program-unitedhealthcare-cigna-centene/); trade press, figures are the company's and industry estimates).
- **Delegated credentialing has an accreditation gate.** NCQA-accredited plans that delegate credentialing must audit the delegate's files unless the delegate holds NCQA Credentialing Accreditation or Certification ([NCQA blog](https://www.ncqa.org/blog/ncqas-credentialing-standards-ensure-safety-and-integrity-of-practitioner-networks)). Owning verification that payers rely on means earning that status, plus the data contracts behind it.
- **Vendor pricing is not public.** Medallion, Verifiable and CertifyOS do not publish per-provider prices; third-party figures conflict ([Capterra: Medallion](https://www.capterra.com/p/250098/Medallion/), [Elion: Verifiable](https://www.elion.health/vendors/verifiable)). No price is assumed here.

## 4. Against the founder's seven criteria

Scored the way `uat_thesis.py` scores: what the evidence supports, `unassessed` where it does not. "Audit" is the offer the record validated; "rail" is owning eligibility/verification.

| Criterion | Deadline audit (service) | Verification rail (eligibility) |
|---|---|---|
| Large recurring value trapped behind broken systems | **Yes, but not captured by an audit.** The waste is the duplicate verification spend (>$2B/yr cited) and the enrollment lag; a one-off audit addresses neither. | **Yes.** This is where the trapped value sits. |
| Minimal startup capital / overhead | Yes: public data, agent labour. | **No.** NCQA certification, PSV data sources, payer contracts, security reviews. |
| High margin, recurring, low churn, strong demand | Margin high; recurrence weak (a deadline audit is episodic); demand **unassessed** (0.7 is a model output; market lens refuted). | Recurring and sticky once adopted; demand proven by incumbents' payer deals, which is also the problem. |
| Compounding structural advantage | Low: the Medicare part is a free public lookup. | High, for whoever already has payer adoption. |
| Chance to become source of truth / eligibility / routing / settlement | Low as sold. `uat_thesis` classifies it `service` with an adjacent `eligibility/credentialing` rail it does not own. | High in principle; contested in practice by CAQH and CertifyOS. |
| Stronger by making participants stronger | Weak: the practice gets a report. | Strong: "credential once" helps every clinician. |
| Progressive delegation | Good: agents can run it. | Poor at the start: accreditation, audits and contracts need a human principal. |

## 5. Control-layer alternatives

| Layer | What would be sold | Capital and authority needed | Verdict |
|---|---|---|---|
| Service | The deadline audit as validated | Entity, CAN-SPAM identity, contact grant | Weak: commodity input, episodic, 50% chance a 14-day test says nothing |
| Product | A deadline report template | Same | Weaker: no recurrence |
| Software | A monitor that watches every clock (CMS revalidation list, CAQH 120-day attestation, state licences, payer recredentialing) for a practice | Low capital; same go-live prerequisites | Plausible, crowded |
| **Routing (channel)** | **A deadline feed sold to medical billing and credentialing firms for all their client practices** | Low capital; one buyer covers many practices; same go-live prerequisites | **Best fit now**: recurring, B2B2B, builds the dataset |
| Source of truth | A practice-owned credential calendar of record, assembled from public data plus the practice's own attestations | Low capital to start; trust earned over time | The descendant of the routing wedge, not a day-one offer |
| Eligibility rail | Primary-source verification payers rely on | NCQA status, data contracts, payer adoption; incumbents moving now | Premature; do not compete head-on |
| Settlement | Not applicable to this transaction | n/a | n/a |

The founder's instruction is to think about the infrastructure governing the transaction. Here that infrastructure already has well-funded owners on the payer side (CAQH, CertifyOS). The open seat is on the provider-operations side: **the place where a practice's or a billing firm's deadlines are known before anyone else knows them.** A billing firm that sees every client's clock is a routing node; the dataset it lets the team build is the start of a source of truth.

## 6. Recommendation: **RECONFIGURE**

Do not approve the buyer test as framed. Its expected value of 0.7 sales over 10 conversations cannot produce a decisive answer, and the product it tests sells a commodity lookup as a service.

Reconfigure it in two steps.

**Step 0 — zero-contact desk test (needs no approval).** Pull one monthly CMS Revalidation Due Date List snapshot. Join it to group practices. For one state, count:
- practices with a revalidation due in the next six months;
- groups with ten or more reassigned providers, the likely billing-firm clients.

This turns "trapped value" from `unassessed` into a number, using public data only. Kill rule: if the joinable, due-soon population in the target state is too small to support 20 channel prospects, stop here.

**Step 1 — the smallest decisive test (needs founder authorization: contact grant, sender identity).** Approach 20 medical billing or credentialing firms with:
- a free sample of their own clients' public revalidation dates;
- a stated monthly price for a multi-clock deadline feed.

Metric: written commitments to a paid pilot within 14 days.

Kill if 0 of 20 commit. If the true commitment rate were 15%, zero of 20 happens only about 4% of the time (0.85^20). That makes zero a decisive answer, unlike e^-0.7 ≈ 50% for the current test. Continue at 3 or more of 20.

What this costs compared with the current test: the same single contact grant, 20 targeted firms instead of about 200 cold practice sends, and a channel buyer instead of one practice at a time. The CAN-SPAM, entity and payment prerequisites are the same and are listed once in `FOUNDER_AUTHORIZATION_PACKAGE.md`.

**What not to do:** do not build toward primary-source verification or NCQA certification until the feed has paying channel buyers. The rail is the descendant, not the wedge.
