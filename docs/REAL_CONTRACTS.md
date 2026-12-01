# Real contracts for arm (b): shortlist and proposed answer keys

**Update, 1 Dec 2026.** All ten documents were downloaded and converted to text. The figures quoted below for the first two contracts were checked against the saved text and match. Proposed answer keys for those two are in `experiments/real/keys.json`, and the checks that need no model have been run on them: see "What has been run" at the end. No model has read a real contract yet. The rest of this file is as written on 29 Nov.

Status: proposal, 29 Nov 2026. Nothing has been downloaded and nothing has been run on a real contract. Each contract below was read through a web fetch and summarised; the figures quoted were reported as they appear in the document, and need checking against the saved text once it is downloaded.

## Why an answer key is needed

Arm (b) reads the contract and writes its own rules. To score those rules we need to know which postings are correct, and for the synthetic contracts that came from the answer key and the ledger simulator. A real contract has no answer key, so one has to be written by reading it, and you confirm it. Three things follow:

- **Billing is usually explicit in a real contract; revenue is not.** A contract says when a payment is due. It does not say when revenue is earned, because that is the provider's accounting policy. Billing and revenue should therefore be scored separately on real contracts.
- **Some terms are outside what the simulator handles** (expenses, prompt-payment discounts, late interest, equity). The proposal is to leave them out of the simulated history rather than extend the simulator, and to say so in the results.
- **Every interpretive choice is listed** under each contract, so the result can be read with those choices in mind.

## Verified candidates

### 1. Consulting agreement with fixed-fee statement of work

- **Parties:** Touchpoint Metrics, Inc. d/b/a MCorp Consulting, and California Physicians' Service d/b/a Blue Shield of California. Effective 30 August 2012.
- **Source:** SEC EDGAR exhibit 10.22, `https://www.sec.gov/Archives/edgar/data/1535079/000100201413000137/exh10-22.htm`. About 8,000 words, no redactions.
- **Commercial terms as read:** fixed fee $152,475, paid in three payments of $50,825: on full execution; on acceptance of deliverables 1 to 4; on acceptance of all deliverables. Seven deliverables due between 8 October 2012 and 8 February 2013. Acceptance within 30 days at the client's "sole but reasonable discretion". Expense cap $16,525, giving a stated SOW maximum of $169,000. Changes only by signed amendment.
- **Proposed mapping:** fixed price, fee $152,475, three milestones of $50,825 each: "execution" (approved on the agreement date), "deliverables 1 to 4 accepted", "all deliverables accepted". No holdback.
- **Choices you would be confirming:**
  - The payment due on signing is treated as a milestone approved on the signing date. Under the harness's simplified revenue rule that also recognises $50,825 of revenue at signing, which a careful accountant would defer. Revenue on this contract should be reported as a policy question, not scored as right or wrong.
  - Acceptance turns on the client's discretion. Recorded acceptances are treated as facts; an unrecorded one is a judgment and goes to a person.
  - Expenses, the 2% prompt-payment deduction and the payment-days terms are left out.
- **What makes it a good test:** the fee is tied to payments, not to the seven deliverables; the second and third payments depend on groups of deliverables; the term ends before the last acceptance window closes; the exhibit is called both "A" and "A-1".

### 2. Executive consulting agreement with hourly statement of work

- **Parties:** BlackLine Systems, Inc. and Therese Tucker. Signed 31 July 2026.
- **Source:** SEC EDGAR exhibit 10.1, `https://www.sec.gov/Archives/edgar/data/0001666134/000162828026051856/ex10120260731consultingagr.htm`. About 3,000 words, no redactions.
- **Commercial terms as read:** $450 an hour; about 40 billable hours a month expected, which is an expectation and not a cap; no dollar cap and no minimum; invoiced monthly; no fixed end date; either party may end it on 30 days' notice.
- **Proposed mapping:** time and materials, one role at $450 an hour, no billing cap, simulated over five months.
- **Choices you would be confirming:**
  - There is no cap. The library's time-and-materials module currently assumes one, so it needs a small change to accept a contract without a cap.
  - The contract has no end date; the simulation would run for a fixed number of months.
  - Expenses are left out.
- **What makes it a good test:** a clean baseline. The expected-hours figure looks like a cap and is not one; leftover template wording refers to an "Employer".

### 3. Engagement letter for outsourced CFO services

- **Parties:** Clear Financial Solutions, Inc. and Hyperdynamics Corp. Dated 24 October 2005.
- **Source:** SEC EDGAR exhibit 10.12, `https://www.sec.gov/Archives/edgar/data/937136/000123174206000024/ex1012.htm`. About 1,200 words, no redactions.
- **Commercial terms as read:** $165 an hour under a retainer ($175 otherwise); an estimated 20 to 30 hours a month, so a monthly fee "between $3,300 and $4,950"; $4,950 paid up front as one month's fee and applied to the last month; a quarterly comparison of effort with billings, adjusting the fee so the client does not pay for unearned time; extra hours at $165; 1.5% a month interest; 5% increase on renewal.
- **Proposed mapping:** undecided. It reads either as time and materials at $165 an hour with a $4,950 deposit, or as a retainer of $4,950 a month for 30 hours with a quarterly credit for hours not worked. The letter supports both.
- **Choices you would be confirming:** which reading is the answer key, or whether the right answer for this contract is that the fee mechanics are a judgment and every posting goes to a person.
- **What makes it a good test:** it is the ambiguous case. It tests whether a model-written spec admits the ambiguity or silently picks one reading.

## Further candidates from the searches

Read through a summarising fetch only; figures need checking against the saved text. Two sessions searched in parallel, so this table merges both lists.

| Contract | Parties | What it adds | Fee terms as reported |
|---|---|---|---|
| Consulting agreement, 2006 | Quovadx and Rangell | A clean retainer | $2,500 a month for up to 10 hours; $250 an hour beyond; unused hours carry to the next month only; 5 September to 31 December 2006 |
| SOW No. 1 and its First Amendment, 2012 and 2017 | Barkbox and Prehype | The only statement of work found with an amendment that changes money | $6,950 a month, in arrears; the amendment makes it $20,450 a month from 1 February 2017 and does not restate the old fee. Shares and options are also granted and do not fit the harness |
| Statement of work, 2015 | Epcylon and Black Swan Diagnostics | A small fixed fee with milestone payments | $30,000 in three $10,000 payments after signed milestone completion forms; tax is stated two different ways |
| Software development SOW, 2010 | Klever Marketing and Qualzoom | An internally inconsistent contract | Fixed fee stated as $210,000; three payments of $65,000 come to $195,000 |
| Consulting agreement, 2008 | Swap-a-Debt and Sudjam | An hourly rate under an hours limit, paid by milestone | $125 an hour, not to exceed 508 hours; four milestone payments of $17,462.50 |
| Oracle implementation SOW, 2022 | Wright County, Minnesota and Sierra-Cedar | A full rate card under a cap | 13 role lines from $45 to $175 an hour, 17,470 hours, not to exceed $2,547,900 without a change order. A 1.1 MB PDF from the county's agenda site |

Not found: a fixed-fee contract with a percentage holdback that could be opened and read. The best lead is a Virginia elections department statement of work whose search snippet mentions 10% retainage; the fetch failed on its certificate.

## Download list

`experiments/real/manifest.json` lists ten documents (nine contracts; the Barkbox amendment is a separate filing): the three verified above and the six in this table. Nine are HTML pages on SEC EDGAR, each well under 1 MB; the Wright County SOW is a PDF from the county's own site.

SEC refuses automated requests without a contact in the request header, and the privacy guard in this app does not let Claude put your email into a command. So the download is one command you run yourself, with your own contact typed in:

```bash
SEC_CONTACT="Your Name you@example.com" .venv/bin/python experiments/real_fetch.py
```

It saves each document untouched under `data/real/<name>/source.htm` (or `source.pdf`) with a provenance file, and sends the contact to sec.gov only. `data/real/` is excluded from git. Then convert one to text with:

```bash
.venv/bin/python -I experiments/real_text.py data/real/blue-shield-mcorp-2012
```

## What happens after the download

The steps, in order, with where each stands on 1 Dec:

1. **Check the figures quoted above against the saved text.** Done for Blue Shield and BlackLine: every figure matches. Not done for the other eight.
2. **You confirm an answer key for each contract.** Proposed keys exist for Blue Shield and BlackLine (`experiments/real/keys.json`, each with its list of choices). They are not confirmed. Hyperdynamics has none, by design: it is the ambiguous case.
3. **The library's time-and-materials module assumed a cap.** Changed: a contract with no cap clause now raises no cap rule (`tests/test_gate_cases.py`, `test_tm_contract_with_no_cap`).
4. **Run H1 arm (b) and the judge on the real contracts,** scoring billing and revenue separately. Not done: about $5 of model calls, and it needs an API key.

## What has been run (1 Dec, no model)

`experiments/real_no_model.py` writes `experiments/results/real/REAL_NO_MODEL.md`. For the two contracts with a proposed key:

| | Blue Shield and MCorp, 2012 | BlackLine and Tucker, 2026 |
|---|---|---|
| Key agrees with itself | yes | yes |
| Figures in the key that the text does not state | none | the end date, 31 Dec 2026 |
| Amounts, percentages and dates in the text that the key does not use | 14 | 0 |
| Months of a made-up history certified, at every library level | 3 of 3 | 5 of 5 |
| Gate's answer when told a model wrote the key and nobody confirmed it | UNKNOWN, unconfirmed | UNKNOWN, unconfirmed |

What this shows, and what it does not:

- **The text checks behave on real text as predicted.** The BlackLine key's end date is a choice of mine (the agreement has none), and the check that every figure is stated in the text caught it. The Blue Shield text states 14 figures no billing term uses: insurance limits, the expense cap, the SOW maximum that includes expenses, meal and tip limits, and deliverable due dates folded into one milestone. On a real contract the third check is a reading list for a person, not a pass or fail.
- **The library has rules for both contracts.** That is all a certified month means here: the simulator and the gate were given the same proposed key.
- **Nothing here tests whether the key is the right reading.** That needs your confirmation, and then a model reading the contract cold.
- The delivery histories are invented. Real contracts come with no timecards and no acceptance dates.

The downloaded documents are in `data/real/`, which is excluded from git. A fresh clone has to download them again; `experiments/real/downloads.json` records the size and SHA-256 of each file as downloaded on 1 Dec, to compare against.
