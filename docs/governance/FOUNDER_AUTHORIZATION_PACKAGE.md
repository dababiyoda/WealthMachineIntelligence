# Founder authorization package — what it takes to cross from rehearsal to real

Status: **checklist only. None of the items below has been done, applied for, purchased or authorized.** No entity exists, no EIN, no bank account, no postal address, no Stripe account, no domain, no policy, no insurance. This document is not an approval. It lists what the founder would need to approve, and what each approval would unlock in this system.

Costs and timings are taken from the cited official pages at the time of writing (December 2026). Verify them before acting; fees change. Where a state is needed, Florida's Division of Corporations is used as a **worked example only**. Substitute the founder's actual state of formation.

## How the system recognizes an approval

Chat text is intent evidence, not founder authentication (`docs/governance/uat-intents.json`, every `source` field). The system acts only on records:

1. **A grant on a mission** (`uat_missions.Grant`), opened through the ledger:
   ```json
   {"grant_id": "G-<yyyymmdd>-<n>", "actions": ["contact"], "expires_at": "<ISO-8601>", "cash_cap_usd": 0}
   ```
   `ControlRecord.authorize_effect` refuses in these cases:
   - any external action (`contact`, `send`, `publish`, `spend`, `sign`, `deploy`, `delete`, `collect_payment`, `refund`, `change_permissions`) without an unexpired grant naming it;
   - any amount above the grant's cash cap.
2. **A decision record**: `decide(mission_id, verb, by="Alfonso", rationale=...)`.
3. **The approval phrase** the founder writes, recorded verbatim as the decision rationale and mirrored in the grant:

   > I, Alfonso Lopez, authorize grant `<grant_id>` for actions `<actions>` on mission `<mission_id>`, cash cap $`<amount>`, expiring `<date>`. Prerequisites `<item numbers below>` are complete and their records are `<references>`.

   A grant whose prerequisites are not recorded as complete should be refused by the reviewer (Aegis). The founder authenticates the phrase outside chat, by a signed commit or the founder's authenticated channel per Kernel doctrine. A pasted sentence is not enough.

The commercial rehearsal (`src/swarm/rehearsal.py`) cannot be switched to live by any of these steps. Real charges need a separately reviewed live payment adapter that consumes a `collect_payment` grant. That adapter does not exist.

## Checklist

### 1. Legal entity (LLC) — and a DBA only if trading under another name

- **What.** Articles of Organization filed with the Secretary of State. A fictitious-name (DBA) registration is needed only if the business trades under a name other than the LLC's.
- **Why.** It separates liability. It is the legal party that signs terms, owns the bank and Stripe accounts, and receives an EIN.
- **Unlocks.**
  - The `form_entity` action in the governor's human queue becomes completable.
  - The institution-scope legal prerequisite "business licence/DBA" (`uat_governor` `founder_prerequisites`) can be cleared.
- **Cost / time.** Florida example: $100 filing fee plus $25 registered-agent designation, $125 total ([Sunbiz LLC fees](https://dos.fl.gov/sunbiz/forms/fees/llc-fees/); [filing instructions](https://dos.fl.gov/sunbiz/start-business/efile/fl-llc/instructions/)). An annual report fee is also listed there. Online filing is typically processed in days. A fictitious-name registration has its own fee, and Florida also requires a newspaper notice; verify on Sunbiz.
- **Alternatives considered.** A sole proprietorship under the founder's own name: no filing, but no liability separation, and the founder's personal name and address go on every commercial email and receipt. Rejected for a venture that will collect money from strangers.
- **Approval record.** Decision `form_entity` on the institution mission, with the state filing number as evidence.

### 2. EIN

- **What.** Employer Identification Number from the IRS.
- **Why.** Banks, Stripe and payers ask for it. It keeps the founder's SSN off business forms.
- **Unlocks.** Items 3 and 5.
- **Cost / time.** Free; issued online "in minutes". The responsible party must have an SSN or ITIN, and the IRS allows one EIN per responsible party per day ([IRS: Get an EIN](https://www.irs.gov/businesses/small-businesses-self-employed/get-an-employer-identification-number)). Third-party sites that charge for an EIN are unnecessary.
- **Alternatives considered.** Using the founder's SSN as a sole proprietor. Rejected for the reasons in item 1.
- **Approval record.** The IRS confirmation letter reference, attached to the item-1 decision.

### 3. Business bank account

- **What.** A checking account in the entity's name.
- **Why.** Payouts need a destination, and commingling business and personal funds weakens item 1's liability shield.
- **Unlocks.** Stripe payouts (item 5), plus real (non-synthetic) collections that `record_collection` can evidence with bank references.
- **Cost / time.** Varies by bank; usually same-day to a week with formation documents and the EIN.
- **Alternatives considered.** Payouts to a personal account. Rejected because of commingling.
- **Approval record.** Decision with the bank's account-opening reference. Never record the account number.

### 4. Postal address for CAN-SPAM

- **What.** A valid physical postal address in every commercial email.
- **Why.** The FTC's guide says the message "must include your valid physical postal address". It accepts a street address, a USPS-registered PO box, or a private mailbox registered with a commercial mail receiving agency. Each violating email can cost up to $53,088 ([FTC CAN-SPAM guide](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)).
- **Unlocks.**
  - The institution-scope prerequisite "CAN-SPAM sender identity".
  - Together with item 6, `contact`/`send` grants for email outreach.
  - Every outreach draft logged in a rehearsal could then be reviewed for sending, one grant at a time.
- **Cost / time.** A USPS PO box is priced by size and location ([USPS PO Boxes](https://www.usps.com/manage/po-boxes.htm)). A CMRA virtual mailbox is a monthly subscription that needs USPS Form 1583, notarized. Both take days to a couple of weeks.
- **Alternatives considered.**
  - The founder's home address: lawful, but published to every recipient.
  - No email outreach: possible for warm, one-to-one, non-commercial contact, but not for the buyer tests on the table.
- **Approval record.** Decision naming the address type (not the address) and its registration evidence.

### 5. Stripe live activation

- **What.** Verifying the business on a Stripe account so it can accept live payments.
- **Why.** Stripe lets anyone test in a sandbox; live mode requires business verification under its KYC obligations. That means business details, product and representative information, public support details shown on statements, and a statement descriptor ([Stripe: set up your account](https://docs.stripe.com/get-started/account/activate)).
- **Unlocks.** Only the possibility of a live adapter. The `collect_payment` and `refund` grant actions become meaningful. `SimulatedProcessor` stays test-only forever.
- **Cost / time.**
  - No setup fee. Standard US card pricing is 2.9% + 30¢ per successful domestic card charge, and disputes carry a $15 fee ([Stripe pricing](https://stripe.com/us/payments/pricing)).
  - Activation needs items 1–3 and a website with the policies in item 7.
  - Review can take minutes or days, and Stripe may ask for more.
- **Alternatives considered.**
  - Invoicing by bank transfer: still needs items 1–3, and reconciliation is manual.
  - Stripe's own test mode in place of `SimulatedProcessor`: it needs a Stripe account, which the founder has not authorized. The local simulator gives the same guarantees with no account.
- **Approval record.** Decision `collect_payment` with the Stripe account's activation confirmation, then a grant per mission with a cash cap.

### 6. Domain and sending reputation (SPF, DKIM, DMARC)

- **What.** A business domain, plus authenticated email for it.
- **Why.** Gmail requires SPF or DKIM from all senders. Bulk senders (about 5,000+ messages a day to Gmail) need SPF, DKIM, DMARC, one-click unsubscribe, and a spam rate kept low ([Google sender guidelines](https://support.google.com/a/answer/81126); [FAQ](https://support.google.com/mail/answer/14229414)). Unauthenticated outreach lands in spam and burns the domain.
- **Unlocks.** Deliverable `send` grants. Delivery evidence that `record_effect_result` can mark `confirmed` instead of `unknown`.
- **Cost / time.** A domain registration is typically tens of dollars a year. Email hosting is a monthly per-user fee. DNS records take effect in hours. Sending reputation takes weeks of low-volume, wanted sending to build.
- **Alternatives considered.** A personal webmail address: fails sender-identity expectations and puts the founder's personal account reputation at risk.
- **Approval record.** Decision recording the domain and a passing SPF/DKIM/DMARC check, as evidence.

### 7. Terms of service, privacy policy, refund policy

- **What.** Public documents on the business website.
- **Why.**
  - Stripe activation expects a website that shows support and business details.
  - The rehearsed offers are refundable, so the refund policy must say exactly that.
  - Collecting buyer data needs a privacy notice.
- **Unlocks.**
  - Item 5.
  - The `publish` grant for the website.
  - An honest acceptance criterion for the delivery checklist SOP.
- **Cost / time.** Drafting can be done by agents. Review by counsel is recommended before publishing; the cost varies. A few days.
- **Alternatives considered.** Generic templates without review. Acceptable for a first draft, not for publishing in a regulated domain such as healthcare operations.
- **Approval record.** Decision `publish` with the reviewed document hashes, retained as capabilities.

### 8. Insurance (if relevant)

- **What.** Professional liability (errors and omissions) and, if handling provider data at scale, cyber coverage.
- **Why.** A missed-deadline report or a data error can cost a client real money. That is relevant to any credentialing offer (`CREDENTIALING_TEST_CHALLENGE.md`).
- **Unlocks.** Nothing in code. Aegis's red-team lens can stop flagging uninsured delivery risk.
- **Cost / time.** Quote-based; days to weeks.
- **Alternatives considered.** Limitation-of-liability terms only. Necessary, but no substitute for coverage once paying clients rely on the output.
- **Approval record.** Decision with the policy reference.

### 9. Data permissions

- **What.**
  - Lawful basis and terms for each dataset used.
  - A written agreement before touching any client's non-public data.
- **Why.**
  - Public datasets such as CMS's Revalidation Due Date List are fine to read.
  - Client practice data, and anything resembling protected health information, is not. A HIPAA business associate agreement may be required if PHI is involved; counsel should decide.
- **Unlocks.**
  - Ingesting client data into any mission.
  - The "participant data reused without rights" harm in `UAT_SWARM_ARCHITECTURE.md` §1 stays closed.
- **Cost / time.** Counsel review; varies.
- **Alternatives considered.** Public data only. This is the current posture, and it is enough for the desk test in the credentialing challenge.
- **Approval record.** Decision per data source, with its terms reference.

## Order and minimum set

*Corrected 2026-12-23: this section used to list an LLC and a domain as needed for one email, and an LLC, EIN and Stripe for one payment. That overstated it.*

- **To hold research conversations through introductions:** none of these items. Only the founder's authorization. See [`BUYER_TEST_PACKAGE.md`](BUYER_TEST_PACKAGE.md).
- **To send one lawful commercial email (US):** an honest sender and subject, a valid postal address (item 4) and a working opt-out. A person may send it under their own name. A domain (item 6) helps delivery; it is not a legal condition.
- **To collect one real payment:** written terms (item 7) and somewhere to receive it. An individual can invoice without an LLC, and carries the liability personally. Items 1 to 3 are the prudent route before touching client files. Item 5 is needed only to take cards.
- **Not legal advice.** Selling to healthcare firms, or handling their files, needs counsel first (item 7).
- **Rough out-of-pocket for the prudent route, excluding counsel and insurance:**
  - state filing (Florida example: $125);
  - PO box or virtual mailbox;
  - domain and email hosting;
  - per-transaction Stripe fees.

  The EIN is free.

Until these are done and recorded, the machine runs as built: discovery, diligence, offer construction, rehearsal, reconciliation and capability retention. It runs on public data, with synthetic buyers and a test-mode processor. Nothing is sent, nothing is charged, nothing is registered.
