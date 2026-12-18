# Real professional-services contracts: style digest

Based on the 14 documents in `real_contract_candidates.json`, all SEC EDGAR exhibits (consulting SOWs, an ERP engagement letter with a rate card, managed-services block-time SOWs, outsourced-CFO and other retainer letters, MSAs, and several amendments). Public-sector portal PDFs could not be read, so the retainage notes are thin.

## 1. Document skeletons

**SOW under a master agreement.** The usual shape is a master agreement body followed by the SOW as an exhibit. The body runs: title and effective-date line; a parties paragraph giving each entity's legal name, state of formation and address, then the short labels used later (Consultant, Client, Company); a few WHEREAS recitals; then numbered sections. Common order is services, project plan and acceptance, personnel, fees and invoicing, term and termination, ownership, warranties and indemnity, confidentiality, governing law, miscellaneous. The signature page comes next, then Exhibit A, Statement of Work #1. The SOW is often only one to four pages: scope by phase, a deliverables table with due dates, fees, an expense cap, invoicing instructions, and a second signature block. Supporting schedules such as a travel policy, an NDA or a blank change order form follow as Schedule 1 or Exhibit B/C. Numbering is decimal (4.1, 4.2) in commercial deals. Federal subcontracts use a flat list of fifty-plus numbered items.

**Large managed-services or implementation SOW.** These run 30 to 60 pages and have their own internal exhibits: Fees (A), Term (B), Service Levels (C). Block-time and rate-card tables sit inside the Fees exhibit. Some open by superseding an earlier SOW as of a stated effective date.

**Retainer.** Small retainers are often engagement letters rather than formal contracts. They open with a letterhead, a personal salutation to the CEO and a services list, then fees and rates, payment terms, term and renewal, and general terms, and they close with an acceptance block signed by the client. Larger retainers are SOWs with recurring monthly fees plus a prepaid annual hour block allocated by team.

**Amendment or change order.** These range from one or two pages to a full amended-and-restated document. A short one has a title naming the base document and amendment number, a parties line, recitals that identify the original and any earlier amendments, then numbered operative sections, each changing one provision. They close with survival of everything else, a conflict rule, counterparts and e-signatures, and signatures. Some carry no recitals at all and simply say the parties agree to change the base terms as follows. Change request forms attached to MSAs are fill-in templates with fields for description, resource impact, cost impact and schedule impact.

## 2. How commercial terms are expressed

- **Fixed fee and milestones.** The fixed fee is stated once as a total. A short payment table then splits it into equal fractions tied to events: for example, one third on execution, one third on acceptance of deliverables 1–4, one third on acceptance of all deliverables. The first payment is often triggered by signature rather than by delivery. The deliverables table (numbered items with due dates) is separate from the payment table, and payments refer to deliverables by number.
- **Acceptance.** A review window (5 business days, 30 days or 45 days of testing) runs after delivery. The client rejects in writing with reasons. The vendor corrects and resubmits within a short period (5 days), sometimes limited to two rejection cycles before termination or refund. Deemed acceptance applies on silence, on productive or commercial use, or when the client unreasonably delays testing. Judgment words cluster here: acceptance in the client's "sole but reasonable discretion", material nonconformities, commercially reasonable efforts.
- **Holdback or retainage.** None of the readable SEC documents had a percentage holdback. Instead, value was back-loaded through a final acceptance payment, or protected by percent-of-completion payment on early termination. A generator should treat a 10% retainage released at final acceptance as plausible for public-sector work, but not as universal.
- **Rate cards.** These are tables of named roles (Engagement Director, Project Manager, Functional Lead, Technical Lead, Application Consultant, Staff Consultant, Report Developer, QA) with a rate, estimated hours and extended fees per row. A total row gives hours, an average blended rate and estimated fees. Rates may be called fully burdened or a "substantially discounted rate". Rows can include unnamed TBD staff. Federal versions have one column per base and option year, with escalation of roughly 2% a year or by CPI.
- **Not-to-exceed caps.** Three styles appear. (a) A hard cap: a fixed fee plus an expense cap, stated only as the combined SOW maximum, with any excess requiring a signed amendment. (b) A ceiling plus a smaller funded amount: work beyond funding is at the vendor's own risk, and the vendor must give notice at 75% of funding. (c) No cap at all: an estimate with a reconciliation at the end, by final bill or credit.
- **Invoicing and payment.** Invoicing is monthly in arrears, or on milestone events for fixed fee. T&M time must be logged weekly, and time older than 30 days is not payable. Invoices must carry the PO number, SOW number, phase and deliverable. Payment ranges from due on presentation to net 15, net 30 and net 45 from receipt of a correct, undisputed invoice. Some add a 2% discount for payment within 10 days. Late interest is 1%–1.5% per month or 12% a year, and some contracts state two different rates in two places.
- **Retainer hours.** Hours are usually described as an estimate per month rather than an entitlement (20 to 30 hours). The fee is paid in advance on the 1st, sometimes with a deposit applied to the last month. A quarterly true-up compares hours worked with amounts billed. The overage rate equals the discounted hourly rate. Block-time SOWs track usage in half-hour units, expire unused time at fiscal year end, and allow only a capped portion to roll over. One retainer letter says nothing about unused hours.
- **Expenses.** Expenses are reimbursed at cost, with no markup, only with prior written approval, and under the client's travel policy. Typical rules are coach airfare, a daily meal limit, receipts above a threshold, and no overhead items such as phone or copying. Expenses may be capped as a percentage of fees (10%) or as a dollar amount, and invoiced separately from fees.

## 3. How amendments are worded

Operative changes delete a named subsection "in its entirety" and replace it with new text, or state that a new attachment "hereby replaces" the old one. A survival sentence follows, saying that all other terms "remain unchanged" or remain in full force. A conflict rule then says this amendment controls; in MSAs the rule more often says the SOW prevails over the body. The effective date is stated and is often earlier than the signature dates. Some amendments become effective only when the client countersigns. Revised totals are usually **not** restated: the new contract value must be derived from the original plus earlier amendments, or it sits in a redacted table. A larger change may be done by amend-and-restate, which supersedes everything and has no patch-style survival clause.

## 4. Realistic messiness

- Key numbers live in exhibits or later schedules while the governing rule (the cap, the funding notice, an excess needing an amendment) sits in the body many pages earlier.
- Some totals must be derived: $55,000 upfront plus 38 × $2,500 is never added up. A table's total was 50 cents off the sum of its rows.
- Party names drift (LLC vs public benefit corporation, two spellings of the same company, Firm vs Consultant). Signatory titles also differ between pages.
- Capitalised terms are used but never defined. Defined terms are used before their definition or in a different form (Effective Date vs SOW Effective Date).
- Cross-references break: they point to the wrong SOW number, a missing section, or an exhibit that is not attached. Clauses are duplicated, and notice or renewal periods conflict.
- Labels for the same thing vary: deliverable, milestone, payment event, phase.
- SEC copies show triple-asterisk placeholders with a legend saying the omitted text is "not material" and would be "competitively harmful if publicly disclosed".
- Boilerplate takes up most of the length (insurance, indemnity, IP, confidentiality, flowdowns), and the commercial terms fit into one or two pages.

## 5. Typical ranges seen

- Milestones: 3 payment events over 7 deliverables, up to 7-row payment schedules.
- Fees: $150K–$170K for small fixed-fee consulting SOWs, about $1.77M for ERP T&M, and federal ceilings of about $620K–$675K per role per year.
- Hourly rates: staff $50–$80, consultants $118–$160, leads $224, PM $256, directors and QA $288, senior executive advisor $450.
- Retainers: about $3.3K–$5K a month.
- Payment terms: net 15 to net 45. Review periods: 5 business days to 45 days, with 5-day resubmission and 60-day correction periods. Cure periods: 10–60 days. Convenience termination: 5 business days to 180 days.
