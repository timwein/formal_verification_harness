# STATUS: Certification gate
As of 28 Nov 2026. Milestones 1 and 2 are committed (a18d9cf, branch milestones-1-2). The H1 and H2 work is on disk but not committed. Fuller detail: docs/BUILD_LOG.md, docs/M1_M2_RESULTS.md, docs/H1_H2_RESULTS.md.

## 1. Repo tree
| Folder | What it does |
|---|---|
| core/ | Dates, units, canonical JSON and hashing, and the PSA vocabulary map |
| generator/ | Term and history sampler, ledger simulator, reference actions, term sheet, contract authoring, fidelity check, dataset command |
| generator/style/ | Style digest and candidate list from 14 real public contracts |
| invariants/ | The spec library: formula layer, terms-in-effect rules, one module per contract shape, shared identities, change-order rules, exactness rules, level registry |
| gate/ | The gate: verdicts, counterexamples, certificates |
| tests/ | Hand-built cases, two differential tests, mutation sweep, planted-error scorer |
| tests/redteam/ | The isolated planter's script |
| experiments/ | H1 and H2 scripts, logged API client, milestone 2 check runner |
| experiments/h1/ | Pre-registration, and the ASC 606 summary and data formats shown to models |
| experiments/results/ | Result files, the model-written invariant modules, the call log |
| docs/ | Semantics, action format, disagreements, results write-ups, build log |
| data/v1/ | 120 generated contracts (terms, history, ledger, meta, text), authoring logs, planted errors |
| extract/, agent/, ui/ | Empty: milestones 3, 4 and 7 |

## 2. Brief milestones
| Milestone | Status |
|---|---|
| 1. Generator, four shapes, ground truth, held-out split | Done |
| 2. Invariant library and gate with counterexamples | Done |
| 3. Extraction agent and confirm step | Not started |
| 4. Proposing agent and error planting | Partly: inference-layer errors planted; no proposing agent, no extraction errors |
| 5. H1 and H2 | Partly: arms (a) and (b) run on the test partition; arm (c) not run. Stopped on your stop rule |
| 6. H3, H4, H5 | Not started; no adversarial agent |
| 7. Demo UI | Not started |

## 3. Where the build differs from the brief, and why
- **Object names.** Records say Change Request and Assignment, because the PSA product's public docs have no Change Order object and no "Resource Assignment" label. Contract text keeps "Change Order". Holdback and retainer are labelled as the demo's own.
- **A ledger simulator was added.** It defines the correct posting independently of the library, so catch rates are not true by construction. Agreed at alignment.
- **Three library levels, not one.** Brief (section 5 only), curated (plus 9 guards), exact (plus 7 rules). The brief's invariants are upper bounds and missed understatements; you chose to run both.
- **Forward proofs.** Schedules, change orders and re-plans are proved over every future, not only checked as dated postings. Agreed at alignment.
- **A fifth, hybrid shape** exists only as held-out data, with six held-out variations. Agreed at alignment.
- **Invariants are written in a small formula layer** that compiles to Z3 and can also be evaluated directly. That gave an independent cross-check on Z3 and let ledger checks run while Z3 could not be downloaded.
- **Blind-spot control uses separate Anthropic models and contexts**, not another model family and not hand-planting, because you asked for Anthropic models only.
- **Contract text** is a deterministic rendering for all 120 and model-written for 12. No real contract is used as data; 14 were read only to build a style digest. Downloads need your go-ahead per file.
- **H1 used 36 test-partition contracts, arms (a) and (b)**, with a stop rule fixed in advance. Arm (c) needs a call per action with full history, which the aircraft connection could not carry.
- **Smaller points.** "Seeds" are repeated samples at medium effort, because the API no longer accepts sampling parameters. Call logging covers the harness's API calls, not agents run inside the Claude session. Tests are plain scripts, not pytest, because PyPI was barely reachable when they were written.

## 4. How contract terms are represented
A typed schema, not free-form solver code. Terms are JSON: a list of typed clauses (15 types, such as fixed fee, milestones, holdback, rate card, billing cap, retainer, rollover, true-up, judgment) and a list of change orders, each a signed date, an effective date and typed operations (9 kinds), with optional locked and overrides flags. Money is integer cents, hours are quarter-hours. The library builds its Z3 formulas from that schema; the value of any term on a date is a formula over the change orders. The one place free-form solver code appears is H1 arm (b), where a model writes its own Z3 module with the contract's figures hard-coded. That is an experimental arm, not how the gate works.

## 5. Ground truth and planted errors
| Item | How it is made | By |
|---|---|---|
| Terms (extraction answer key) and delivery history | Seeded sampler, deterministic | Main session, Claude Fable 5.2 |
| Correct ledger | Simulator written from the semantics document alone | Claude Opus, isolated context |
| Contract text | Deterministic term sheet for all 120; model-written for 12, each checked figure by figure against the key | Forked session; Claude Fable 5.2, one isolated call each |
| Planted inference errors | 308 wrong postings and 40 correct controls, one error per record, starting from the correct posting | Claude Sonnet, isolated context, no access to library or gate |
| Extra wrong postings | 44 on held-out contracts for H1; 2,004 as a wiring check | Main session (not independent) |
| Extraction errors; anything by hand or by another model family | None | |

## 6. Gate test results by contract shape
Curated library, Z3 5.4.1. No timeouts and no solver-undecided answers in any run. No test fails.

| Shape | Hand-built verdicts, all as expected | Correct postings: certified / to a person / not covered | Planted wrong: blocked / to a person / missed | Controls wrongly blocked |
|---|---|---|---|---|
| Fixed price | 56 (21 pass, 33 fail, 2 unknown) | 118 / 0 / 32 | 87 / 0 / 25 | 0 of 13 |
| Time and materials | 29 (10 pass, 18 fail, 1 unknown) | 197 / 0 / 64 | 94 / 1 / 13 | 0 of 16 |
| Retainer | 18 (7 pass, 9 fail, 2 unknown) | 236 / 4 / 156 | 85 / 1 / 2 | 0 of 11 |
| Hybrid (held-out) | 1 (unknown) | 0 / 0 / 139 | none planted | |
| **Total** | **104, in 36 test functions** | **551 / 4 / 391 of 946** | **266 / 2 / 40 of 308** | **0 of 40** |

- **Unknowns are by design:** 391 uncovered (held-out terms), 4 awaiting a judgment. No correct posting was rejected.
- **Other levels, planted wrong:** brief 211 / 2 / 95; exact 300 / 2 / 6 (in-sample: those rules were written after seeing the curated misses).
- **Forward proofs against the simulator:** 116 safe fixed-price schedules proved, 116 with revenue on a fixed date rejected, 28 change orders proved, 76 T&M plans agreeing (54 over the cap, 22 within). 0 disagreements.
- **Simulator's own tests:** 27 of 27.

## 7. Experiment results so far
H1 and H2, 24 in-library test contracts (96 wrong, 177 clean postings), three seeds:

| Arm | Catch rate | False alarms | Decisions right |
|---|---|---|---|
| Library: brief / curated / exact | 71% / 88% / 99% | 0% | 90% / 96% / 100% |
| Haiku 5.5 writes its own invariants | 92% | 33% | 66% |
| Sonnet 5.5 writes its own invariants | 100% | 5% (2 to 9 across seeds) | 97% |
| Opus 5.5 writes its own invariants | 100% | 1% | 99% |

- **Stop rule triggered** for Sonnet (narrowly) and Opus, so nothing further was built.
- **With revenue-policy sentences removed from the text:** Opus 99% and 1%; Sonnet 98% and 8%, which fails the rule.
- **Held-out contracts (12):** the library answers UNKNOWN on all. Opus caught 100% and Sonnet 97%, but each wrongly rejected about a quarter of correct postings.
- **H2:** the library's lead in right decisions is +30 points over Haiku, −1 against Sonnet, −4 against Opus.
- **In progress:** arm (b) on the 12 model-written contracts; 23 of 36 calls logged when this was written, not yet scored. A paired plain-text run for the same contracts is approved and not started.
- **Not run:** arm (c), H3, H4, H5.

## 8. Object names checked against the PSA product's public docs
Checked against the vendor's public help and technical reference, release 2026.2.

- **Confirmed:** Project, Milestone, Rate Card (and Rate Card Set), Schedule, Timecard and Timecard Split, Billing Event (with Batch and Item, and its Category values), Budget, Miscellaneous Adjustment, Expense Report. From Revenue Management: Revenue Contract, Performance Obligation, Recognition Template, Recognition Schedule, Recognition Transaction.
- **Different name:** "Resource Assignment" is Assignment. "Change Order" is a Change Request (an Opportunity plus a Budget type).
- **Not documented:** not-to-exceed (the term is Billing Cap), holdback or retainage, retainer, and an "Accepted" milestone status (it is Approved, with Actual Date).
- **Veda:** two PSA agents are named in the help pages; no public schema for agent actions was found.

## 9. API spend so far
$48.64 when this was written, and rising until the run in section 7 finishes. Model-written contract text pilot (Fable 5.2): 15 calls, $5.69. H1 arm (b), dev pilot and test run: 333 calls, $34.05. H1 check with revenue-policy sentences removed: 48 calls, $6.35. H1 rerun on model-written contracts so far: 23 of 36 calls, $2.54. Figures come from the token usage each response reported, at list prices; replies lost in transit are billed but not counted.

## 10. Hardest problems, and what was surprising
1. **Keeping the checker independent of its tests.** One author writing the answer key, the checker and the errors makes catch rates meaningless. Three isolated authors fixed that, and their disagreement surfaced 29 spec ambiguities and one real mismatch.
2. **Defining "every future".** Forward proofs only mean something once the admissible futures are pinned down (any approval order and timing; hours up to those scheduled) and match what the simulator does.
3. **The aircraft connection.** Z3 arrived corrupted and was caught by checksum; five agent runs dropped; a second evaluator carried the ledger checks until Z3 installed.

Surprising: the brief's invariants are one-sided, so 95 of 308 planted errors pass at brief level and every miss is an understatement or omission. A model writing its own invariants matched the hand-built library at Opus tier for about 24 cents a contract. Sonnet and Opus never certified a wrong posting, but on unfamiliar contracts they wrongly reject about a quarter of correct ones. Sonnet silently left a contract figure out of a third of its specs.

## Appendix A. Sample contract FP-0026 and its ground-truth terms
> **Statement of Work (Fixed Fee).** Project: Customer Portal Redesign. Provider: Brightwater Advisory Partners, Inc. Client: Granite Basin Water District. Agreement Date: January 21, 2026.
> **Term.** The Term begins on January 26, 2026 and ends on September 14, 2026.
> **Fixed Fee.** The total fixed fee for the Services is $873,000.
> **Milestones.** M1 Discovery and Requirements Sign-off, target February 24, 2026, $124,500. M2 Solution Design Approval, April 6, 2026, $124,500. M3 Data Migration Dry Run Complete, May 20, 2026, $166,500. M4 Production Go-Live, July 10, 2026, $249,500. M5 Hypercare Complete, August 28, 2026, $208,000. Each Milestone amount becomes payable, and is earned, when Client accepts that Milestone in writing. Milestones may be accepted in any order.
> **Changes.** This Agreement may be changed only by a signed Change Order. A Change Order applies only from its effective date. Where Change Orders conflict, the later one prevails unless an earlier one states otherwise.

Full wording from data/v1/contracts/FP-0026/text/template.md, with the milestone table run into a sentence; the parties are fictional. Ground-truth terms (schema terms/1, shape fixed_price, currency USD, amounts in cents):

| Field | Value |
|---|---|
| agreement_date, start_date, end_date | 2026-01-21, 2026-01-26, 2026-09-14 |
| clause fixed_fee | total 87300000 |
| clause milestones | M1 12450000, target 2026-02-24; M2 12450000, 2026-04-06; M3 16650000, 2026-05-20; M4 24950000, 2026-07-10; M5 20800000, 2026-08-28 |
| change_orders | none |

## Appendix B. One counterexample
The isolated planter moved milestone M4's revenue line to June on this contract (record P-0018, posting dated 2026-07-31). The gate answered FAIL on invariant FP-1:

> Recognition line RT-0004 recognises $249,500 for milestone M4 in June 2026, before M4 is accepted: it was approved on July 8, 2026.

## Appendix C. One certificate
Issued for the correct February posting on the same contract: invoice M1 for $124,500 on its approval date and recognise it in February. Hashes are shortened.

| Field | Value |
|---|---|
| Result, as of | PASS, 2026-02-28 |
| Certificate id | 57b804e736763ff9 |
| Gate version; library | 0.1; curated level, version 0.2, fingerprint f6417c4ace1dfaa0 |
| Prover | Z3 5.4.1; every obligation also cross-checked by the independent evaluator |
| Input hashes | terms 88dfe30b15aefbdf; history 057d7074867266da; ledger 4593e9d12a461bee; action 76e5742dbc2e333b |
| Assumptions | none (a dated posting, so no futures are involved) |

Obligations proved, each backed by a script any SMT solver can re-run (script hash in brackets): FP-3, milestone amounts plus the holdback equal the fee on February 28, 2026 (68749ae3bb96); FP-4, milestone M1 is billed only once approved and not beyond its amount (6ad058924bcb); FP-1, revenue for M1 is recognised only in or after the period of its acceptance (e12282590078); FP-2, recognised revenue for M1 does not exceed its amount (47b7b8d413f0); SH-3, cumulative billing through February 24, 2026 does not exceed the contract value (8a6ac4551658); SH-1, cumulative recognised revenue through February 2026 does not exceed the contract value (8a6ac4551658); SH-2, the recognition line is not negative (ece3bd214419).
