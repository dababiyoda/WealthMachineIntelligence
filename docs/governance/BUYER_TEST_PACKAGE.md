# Buyer test: ready to run, not authorized

Status: **prepared and rehearsed on invented firms. Nobody has been contacted.** Running it needs the founder's authorization. It replaces the 20-firm test in `CREDENTIALING_TEST_CHALLENGE.md`.

## Recommendation

Do not sell the Medicare deadline feed to 20 firms. A free test on public records already answers most of what those contacts would have cost to learn. Instead, hold **8 completed conversations** with billing and credentialing firms about what lapses cost them, on the clocks public data cannot see. If the rule below says stop, drop the wedge.

## What the free tests found (2026-12-23)

Records, limits and sources: `src/services/desk_tests.json`.

| Wedge | Finding | Verdict |
|---|---|---|
| Medicare revalidation deadline feed | 17.6% of organisational enrollments with a due date left the CMS list, against 4.6% without one. Only 18% of those came back. A lapse a practice then repairs follows about 3.2% of due dates, roughly 2,200 a year nationwide. | Refuted as a feed or audit |
| E-Rate invoice rescue for schools and libraries | The pattern that looks like a real miss covers about 337 entities and $4.7M a year. A 10% fee on every dollar of it would be $470,000 a year for the whole market. | Refuted as a rescue business |

The original desk test only asked whether enough groups were due. They are: in the December 2026 list 19,437 group practices are due within six months, 3,200 of them with ten or more clinicians. In Florida, 1,369 and 115. **It passed its own rule, and the rule was too weak**: it counted deadlines, not harm. Both thresholds used here were chosen after seeing the data, which is why these records lower a verdict and do not kill a venture.

Competitors already sell the feed: RosterSafe lists $25 per provider a month to billing firms, and other vendors run from free reminders to about $45 per provider for full upkeep (vendor pages, read 2026-12-23). Buyers pay for the work being done, not for the alert.

## The claims under test

| Assumption | State today |
|---|---|
| Buyer | Billing and credentialing firms that manage many practices. Unconfirmed. |
| Urgency | A lapse stops payment and lost days are not repaid ([42 CFR 424.540](https://www.law.cornell.edu/cfr/text/42/424.540)). How often it happens on CAQH, payer and licence clocks is **unknown**. This is what the test measures. |
| Price | Unknown. Market anchors: $25 a provider for alerts, $37 to $60 for upkeep. |
| Conversion | The old 0.7 expected sales was 10 conversations times a 7% rate a model wrote down. No measurement supports either number. |
| Channel | Published cold-email reply rates run from under 1% to about 6%. Twenty emails would get no reply at all 30% to 55% of the time, so "0 of 20" would have measured the channel. |
| Delivery cost | Unknown until a firm shows the work. Ask for minutes per provider per month. |
| Recurrence | The clocks repeat. Whether firms would pay monthly is not tested here. |
| Moat | Weak for alerts. Possible only if firms let the system file and keep the record. |
| Opportunity cost | About 8 hours of founder time. Two of three alternatives screened were also crowded; none was strong enough to jump the queue. |

## The test

**Ask:** "When did a credentialing, enrollment or licence lapse last cost you or a client money? What happened, what did it cost, and who fixed it?" Then: what they use today, what they pay, minutes per provider. No product, price or pitch. If they ask, say plainly that nothing is for sale.

**A firm counts** when it describes at least $1,000 lost or paid in the last 12 months and can point to something: an invoice, a denial, a named incident. Interest does not count.

**Rule** (`src/services/buyer_test.py`, fixed in advance):

| After | Stop | Hold 4 more | Proceed |
|---|---|---|---|
| 8 conversations | 0 or 1 count | 2 count | 3 or more count |
| 12 conversations | 3 or fewer | | 4 or more |

Exact chance the rule says proceed, by the true share of firms with the problem:

| True share | 5% | 10% | 20% | 30% | 40% | 50% | 60% |
|---|---|---|---|---|---|---|---|
| Says proceed | 0.7% | 4.6% | 26% | 55% | 79% | 93% | 98% |

It separates rare from common. It does not settle the middle: at 30% it is close to a coin toss. "Proceed" confirms a problem at grade E2; it is not a sale and does not pass a buyer gate.

**Who:** firms with 5 to 50 staff that name credentialing or provider enrollment as a service, in Florida and Texas, one conversation per firm. Keep the list outside this public repository. Exclude firms whose site forbids solicitation.

**Channel:** warm introductions first. Eight conversations from cold email alone would take roughly 130 to 270 emails at 3% to 6%.

**Stop at once** if anyone objects, asks to be removed, or shares patient information. Record no patient data and no recording without consent.

## Draft introduction request (not sent)

> I'm researching how billing firms handle provider enrollment and credentialing lapses, and what they really cost. I'm not selling anything. Would you introduce me to someone who runs that work? Twenty minutes, and I'll share the anonymised findings with everyone who helps.

The founder should check that both promises are ones they intend to keep.

## What it truly depends on

| Item | 8 conversations | Paid pilot later |
|---|---|---|
| Founder's authorization | **Required** | Required, separately |
| Founder's time and introductions | **Required** | Required |
| LLC, EIN, business bank account | No | An LLC is a liability choice, not a legal precondition to sell; an EIN and account follow from it |
| Payment processor | No | Only to take cards; an invoice works |
| Domain | No; a personal address is honest | Helpful |
| Postal address in the message | Not for introductions or calls. For cold email use one: whether a research request counts as commercial mail is a legal question | Required in commercial email ([FTC](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)) |
| Insurance | No | Counsel or broker question before touching client files |
| Legal review | Not for asking questions | Yes: health-data terms, access to payer portals, state rules on calls and recording |

This is not legal advice.

## Rehearsal

`tests/test_desk_evidence.py` runs invented firms through every branch: early stop, proceed, four more, both late outcomes, an unfinished set, a duplicate firm, extra firms added after a stop, synthetic firms passed as real, and real firms without an authorization reference. Rehearsal results are graded E0.

## Recording it

```
python -m src.services.buyer_test template > runs/buyer-test.json
python -m src.services.buyer_test score runs/buyer-test.json
```

Fill in one entry per firm, using a code rather than its name. Write `held_at` as local date and time (`2027-01-08T14:30`) and keep the entries in the order held; the program refuses a changed order, a firm listed twice, or an answered conversation marked as not completed. It cannot notice an entry deleted from the file, so a dropped conversation must be reported by hand. `runs/` never goes to git. The program refuses to score without the authorization reference. Once the rule ends the test it prints a record of counts only, with no firm, person or note.

## Afterwards

- **Stop:** add that record to `desk_tests.json` in a reviewed change. Every later credentialing offer is then lowered automatically. Move to the next candidate.
- **Proceed:** design the paid pilot around the cost firms named most often, and bring it back for its own authorization.
