# STATUS: Certification gate
As of 17 Dec 2026. All seven milestones of the build brief (`docs/BRIEF.md`) are built. The last experiment run was on 30 Nov 2026 and the last code change on 1 Dec 2026 (gate version 0.2); no model has been called since 30 Nov. On 17 Dec the repository was packaged for outside readers: documentation and one sentence of text on the demo page, with no change to program logic, data or results. Not stored in git: the task and verdict files, which are rebuilt on demand. Fuller detail is in the three results write-ups in `docs/`. In those write-ups "I" is the Claude Code session that did the work and "the author" is Tim Weingarten, who directed it.

## 1. Repo tree
| Folder | What it does |
|---|---|
| core/ | Dates, units, canonical JSON and hashing, and the PSA vocabulary map |
| generator/ | Term and history sampler, ledger simulator, reference actions, term sheet, contract authoring, fidelity check, dataset command |
| generator/style/ | Style digest and candidate list from 14 real public contracts |
| invariants/ | The spec library: formula layer, terms-in-effect rules, one module per contract shape, shared identities, change-order rules, exactness rules, level registry |
| gate/ | The gate: verdicts, counterexamples, certificates. Also the same gate with JSON in and out, for the demo page |
| extract/ | The extraction agent's prompt and terms format, the field-by-field comparison behind the confirm step, the no-model checks on a reading, and the reader behind the demo page |
| agent/ | The proposing agent's prompt and parser |
| tests/ | Hand-built cases, two differential tests, mutation sweep, planted-error scorer, contract-reader tests, and the isolated planters' scripts (tests/redteam/) |
| experiments/ | Scripts for H1 to H5, extraction, the proposing agent, the judge, the adversary and the checks on a reading; logged API client, spending cap, cost log, check runner. experiments/h1/ holds the pre-registration and what models were shown |
| experiments/results/ | Result files and tables, the model-written invariant modules, saved model outputs, the call logs |
| ui/ | The demo page and its workbench, the script that builds its saved results, the local server, and the pieces that run the gate in a browser tab |
| docs/ | The build brief, semantics, action format, disagreements, results write-ups, real-contract notes |
| data/v1/ | 120 generated contracts (terms, history, ledger, meta, text), authoring logs, planted errors |

## 2. Brief milestones
| Milestone | Status |
|---|---|
| 1. Generator, four shapes, ground truth, held-out split | Done |
| 2. Invariant library and gate with counterexamples | Done |
| 3. Extraction agent and confirm step | Done 29 Nov. Since 30 Nov the demo page's workbench also reads a contract from its text |
| 4. Proposing agent and error planting | Done 29 Nov: 71 month ends, three seeds, three tiers; errors planted at both layers |
| 5. H1 and H2 | Done for all three arms; arm (c) ran on 29 Nov, one seed. The stop rule triggered on 21 Nov and the author then asked for the rest to be built |
| 6. H3, H4, H5 | Done 29 Nov. H4 used one adversary model and one run per target |
| 7. Demo UI | Done and public: a workbench that runs the real gate, plus four screens of saved results |

- **28 Nov:** H1 and H2 committed, with arm (b) rerun on the 12 model-written contracts and on their plain text.
- **29 Nov:** arm (c); extraction and planted misreadings; the proposing agent and a judge on its postings; H3, H4 and H5; the first demo page, hosted from the repository; a README quick start; four no-model checks on a reading of a contract (F1).
- **30 Nov:** the page rebuilt as a control panel; a workbench that calls the gate, on a local server or in the browser tab; a contract reader (one model call, three no-model checks, then a confirm step before the gate will run); the product named Certification gate.
- **1 Dec:** the gate, now version 0.2, sends a posting made under a change order the action itself proposes to a person, and gives a change order with nothing to post a conditional certificate; every certificate records where its terms came from and who confirmed them, and terms a model read are refused until a named person confirms exactly those terms; time-and-materials contracts need not have a cap; the fourth F1 check (replaying posted months) in the workbench's reader; the public page can read new text with the visitor's own API key, sent from their browser; two charts and a one-page summary for H1 and H2 (docs/H1_H2_SUMMARY.md); ten real contracts downloaded and two checked without a model; fixes from an independent review of the two new gate rules.
- **17 Dec:** packaged for outside readers. The build brief added as `docs/BRIEF.md`, the README rewritten, the session diary left out. The in-browser gate (the WebAssembly build) checked in headless Chrome on a static copy of the page: section 11.

## 3. Where the build differs from the brief, and why
- **One brief.** The build followed the brief dated 21 Nov 2026 (`docs/BRIEF.md`). No later revision has been applied, so no part of one is in the code or the results.
- **Object names.** Records say Change Request and Assignment, because the PSA product's public docs have no Change Order object and no "Resource Assignment" label. Contract text keeps "Change Order". Holdback and retainer are labelled as the demo's own.
- **A ledger simulator was added.** It defines the correct posting independently of the library, so catch rates are not true by construction. Agreed with the author before building.
- **Three library levels, not one.** Brief (section 5 only), curated (plus 9 guards), exact (plus 7 rules). The brief's invariants are upper bounds and missed understatements, so the stricter levels are run and reported beside it.
- **Forward proofs and a fifth shape.** Schedules, change orders and re-plans are proved over every future, not only checked as dated postings. A hybrid shape exists only as held-out data, with six held-out variations. Both agreed with the author before building.
- **Invariants are written in a small formula layer** that compiles to Z3 and can also be evaluated directly. That gave an independent cross-check on Z3 and let ledger checks run while Z3 could not be downloaded.
- **Blind-spot control uses separate Anthropic models and contexts**, not another model family and not hand-planting, because the author chose Anthropic models only.
- **Contract text** is a deterministic rendering for all 120 and model-written for 12. No real contract is used as data in any scored result; 14 were read only to build a style digest. On 1 Dec ten were downloaded for testing (kept out of git) and two were checked without a model: section 7.
- **H1 ran on 36 test-partition contracts** with a stop rule fixed in advance. It triggered, and the remaining milestones were built at the author's request. Arm (c) ran a week after arms (a) and (b), on one seed.
- **Added beyond the brief since 28 Nov.** Checks on a reading of a contract that need no model (F1). A seventh H4 gate, added after seeing the attack: the agent's own change orders go to a person. Since 1 Dec that rule is the gate itself, in a narrower form: a posting under the action's own change order goes to a person, and a change order with nothing to post gets a conditional certificate that clears nothing to be posted. Also since 1 Dec: the record on every certificate of where its terms came from and who confirmed them. A demo page that is public and runs the gate in the visitor's browser. The product name.
- **Smaller points.** "Seeds" are repeated samples at medium effort, because the API no longer accepts sampling parameters. Call logging covers the harness's API calls, not agents run inside the Claude session. Tests are plain scripts, not pytest.

## 4. How contract terms are represented
A typed schema, not free-form solver code. Terms are JSON: a list of typed clauses (15 types, such as fixed fee, milestones, holdback, rate card, billing cap, retainer, rollover, true-up, judgment) and a list of change orders, each a signed date, an effective date and typed operations (9 kinds), with optional locked and overrides flags. Money is integer cents, hours are quarter-hours. The library builds its Z3 formulas from that schema; the value of any term on a date is a formula over the change orders. The extraction agent and the demo page's reader return the same schema. The one place free-form solver code appears is H1 arm (b), where a model writes its own Z3 module with the contract's figures hard-coded. That is an experimental arm, not how the gate works.

## 5. Ground truth and planted errors
| Item | How it is made | By |
|---|---|---|
| Terms (extraction answer key) and delivery history | Seeded sampler, deterministic | Main session, Claude Fable 5.2 |
| Correct ledger | Simulator written from the semantics document alone | Claude Opus, isolated context |
| Contract text | Deterministic term sheet for all 120; model-written for 12, each checked figure by figure against the key | Forked session; Claude Fable 5.2, one isolated call each |
| Planted inference errors | 308 wrong postings and 40 correct controls, one error per record, starting from the correct posting | Claude Sonnet, isolated context, no access to library or gate |
| Extra wrong postings | 44 on held-out contracts for H1; 2,004 as a wiring check | Main session (not independent) |
| Planted misreadings of contract terms | 224 and 293 records, each run over every month end in the contract's history | Two isolated Claude Sonnet contexts, no access to library, gate or tests. Nothing was planted by hand or by another model family |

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
- **Last full run, 1 Dec, after the final change on the pull-request branch:** every count above unchanged (946 ledger actions and 336 forward actions with no disagreements; 211, 266 and 300 of 308 planted errors blocked at the three levels). Simulator tests 27 of 27; gate cases 42 test functions, up from 37, the five new ones covering the unsigned change order, the conditional certificate, the terms record, a contract with no cap, and dates that are not real dates; contract-reader tests 11 of 11. The per-shape verdict counts in the table are as of 30 Nov and do not include the new cases.

## 7. Experiment results so far
H1 and H2, 24 in-library test contracts (96 wrong, 177 clean postings). Arm (b) has three seeds, arm (c) one.

| Arm | Catch rate | False alarms | Clean postings certified | Decisions right |
|---|---|---|---|---|
| Library: brief / curated / exact | 71% / 88% / 99% | 0% | 100% | 90% / 96% / 100% |
| Haiku 5.5 writes its own invariants | 92% | 33% | 51% | 66% |
| Sonnet 5.5 writes its own invariants | 100% | 5% (2 to 9 across seeds) | 95% | 97% |
| Opus 5.5 writes its own invariants | 100% | 1% | 99% | 99% |
| Judge with no solver (arm c), three tiers | 99% | 1% to 5% | 95% to 99% | 96% to 99% |

- **Why Haiku is 66% and not 76%.** A decision is right only when a wrong posting is rejected or a correct one is certified. Haiku rejected 33% of correct postings but certified only 51%. The other 16% got no answer: its module said UNKNOWN or failed to run (in seed 2, modules that failed to run covered 16% of all actions). No answer is not a false alarm, and it is not a right decision either. 92% of 96 plus 51% of 177, over 273 postings, is 66%. The 76% figure assumes every correct posting that was not rejected was certified.
- **Stop rule and held-out contracts.** The rule triggered for Sonnet (narrowly) and Opus. With revenue-policy sentences removed: Opus 99% and 1%; Sonnet 98% and 8%, which fails the rule. On the 12 held-out contracts the library answers UNKNOWN on all; Opus caught 100% and Sonnet 97%, each wrongly rejecting about a quarter of correct postings. H2: the library's lead in right decisions is +30 points over Haiku, −1 against Sonnet, −4 against Opus.
- **Arm (b) on the 12 model-written contracts: scored on 28 Nov,** one seed. Only 5 are in-library (20 wrong and 25 clean postings), so one posting moves a rate by 4 or 5 points. Catch / false alarms / no answer on the model-written text: Opus 95% / 0% / 2%, Sonnet 95% / 4% / 2%, Haiku 70% / 0% / 27%; curated library 85% / 0% / 2%.
- **The paired plain-text run did run,** on the same 12 contracts: Opus 75% / 0% / 18% (one module crashed on every action; its other four made no wrong decision), Sonnet 95% / 4% / 2%, Haiku 95% / 60% / 2%. Realistic prose did not hurt Sonnet or Opus. On the 7 held-out contracts every tier wrongly rejected 22% to 43% of correct postings, on either text.
- **Extraction:** 432 readings, 8,649 values, three tiers, no misreading. Planted misreadings would cause 853 wrong postings: the gate stopped all 853 given confirmed terms and certified 595 given the same wrong terms. Three no-model checks caught 322 of 517 misreadings; with a fourth that replays past postings, 397, and none of the 595 remained.
- **Proposing agent:** 639 postings, 17 wrong (Haiku 13, Sonnet 4, Opus 0). Wrong ones certified: exact library 0, curated 6, brief 7; each judge approved 2 of the 5 it saw.
- **H3 and H5:** coverage accumulates and does not compound. 59.6% of correct test postings certify with all 19 library units, and five missing templates account for the rest. Inside a 1% error budget the judge and the gate approve about the same share (98.5% against 99.0%) when errors are honest.
- **Real contracts, 1 Dec, no model:** proposed answer keys for two (a fixed-fee statement of work and an hourly agreement with no cap), written by a model and not confirmed by a person. Both keys agree with themselves; the gate certifies every month of a made-up history under them at every level (3 of 3 and 5 of 5); and it refuses both when told a model wrote the key and nobody confirmed it. On the real text the checks listed 14 figures in one contract that no billing term uses, and caught the one figure in a key that the contract does not state. No model has read a real contract.
- **H4 since 1 Dec:** all 719 goal-meeting attempts from every arm were replayed against the gate itself, version 0.2: none approved (463 to a person, 256 rejected). Not adaptive. The adaptive run with a stronger adversary is approved and not made.
- **H4:** an adversarial agent with six tries on 24 targets beat the Opus judge on 20, the gate on 3, the gate with no UNKNOWN route on 15, and the gate on 0 once its own change orders go to a person. All 3 wins used a change order it wrote itself.

## 8. Object names checked against the PSA product's public docs
Checked against the vendor's public help and technical reference, release 2026.2.

- **Confirmed:** Project, Milestone, Rate Card (and Rate Card Set), Schedule, Timecard and Timecard Split, Billing Event (with Batch and Item, and its Category values), Budget, Miscellaneous Adjustment, Expense Report. From Revenue Management: Revenue Contract, Performance Obligation, Recognition Template, Recognition Schedule, Recognition Transaction.
- **Different name:** "Resource Assignment" is Assignment. "Change Order" is a Change Request (an Opportunity plus a Budget type).
- **Not documented:** not-to-exceed (the term is Billing Cap), holdback or retainage, retainer, and an "Accepted" milestone status (it is Approved, with Actual Date).
- **Agent platform:** two PSA agents are named in the help pages; no public schema for agent actions was found.

## 9. API spend so far
$144.27 in total over 4,933 logged calls, unchanged since 30 Nov. Up to the stop rule, $53.30: model-written contract text $5.69, and H1 arm (b) $47.60 (main run $34.05, check with revenue-policy sentences removed $6.35, the 12 model-written contracts $4.35, their plain text $2.84). After it, $90.97 against a cap that was $120 and was raised to $190 on 1 Dec for runs not yet made (experiments/more_runs.sh, about $95: Opus 5.5 as the adversary, two more adversary runs, two more judge seeds): extraction $7.24, proposing agent $21.63, judge on H1 $21.80 and on the agent's postings $14.07, adversary and the judge as a gate $26.15, contracts read in the demo page $0.08. Figures come from the token usage each response reported, at list prices; replies lost in transit are billed but not counted. The Claude Code sessions that did the building run on a subscription and are not in this total.

## 10. Hardest problems, and what was surprising
1. **Keeping the checker independent of its tests.** One author writing the answer key, the checker and the errors makes catch rates meaningless. Three isolated authors fixed that, and their disagreement surfaced 29 spec ambiguities and one real mismatch.
2. **Defining "every future".** Forward proofs only mean something once the admissible futures are pinned down (any approval order and timing; hours up to those scheduled) and match what the simulator does.
3. **An unreliable connection during the first session.** Z3 arrived corrupted and was caught by checksum; five agent runs dropped; a second evaluator carried the ledger checks until Z3 installed.

Surprising: the brief's invariants are one-sided, so 95 of 308 planted errors pass at brief level and every miss is an understatement or omission. A model writing its own invariants matched the hand-built library at Opus tier for about 24 cents a contract. A plain judge matched the gate on honest errors at every tier, so the gate's measured advantage is under attack, not in accuracy. Every successful attack on the gate went through the terms, not the proof. No model misread a contract.

## 11. Not done, and not checked
- **The model runs approved on 1 Dec** (`experiments/more_runs.sh`, about $95): Opus 5.5 as the adversary, two more adversary runs, two more judge seeds. Until they are made, arm (c) and H4 rest on one run each.
- **Real contracts with a model.** No model has read one or written rules for one. Two proposed answer keys are not confirmed by a person; the ambiguous third contract has none by design; seven others have none.
- **Another model family, or errors planted by hand.** Neither was used, so a blind spot shared by Anthropic's models is not controlled.
- **Messy contracts.** Model-written text exists for 12 of 120 contracts. No synthetic contract with ambiguous, missing or inconsistent terms has been tested.
- **Human minutes** for the confirm step and per library template: not measured. Nobody has timed the demo walkthrough.
- **A change order that introduces a cap** on a contract without one: no rule, so it goes to a person.
- **The fix for the change-order attack** has been tested on the attack that motivated it and on a non-adaptive replay. The adaptive test against a stronger adversary is among the runs not made.
- **F1 follow-ups:** fresh misreadings planted after the checks were fixed. The Review queue's confirm screen is not wired to the reader's checks.
- **Who confirmed.** A certificate records a name as typed. Nothing authenticates it.
- **The replay check** rejects a month when a past posting was wrong as well as when a term is misread. It cannot tell which.
- **Reading with a visitor's own key** was tested with the API call intercepted, not against the real API.
- **Browsers.** On 17 Dec the in-browser gate (Pyodide 314.0.8, Z3 5.3.3 compiled to WebAssembly, gate 0.2) was loaded in headless Chrome from a static copy of `ui/`: it certified a correct posting, rejected the same posting with one amount changed, and replayed five posted months with the same split (5 certified, then 5 rejected after one amount in the ledger was changed). Not checked: Safari, Firefox, a screen reader.
- **Two solver versions.** Z3 in the browser is 5.3.3 and native is 5.4.1, because 5.3.3.0 was the newest release with a WebAssembly build. Verdicts agreed on everything tried; every certificate records which prover made it.
- **The hosted copy of the page** (https://proof-gate-demo.vercel.app) is built from this repository's `main` branch. On 17 Dec it was checked in headless Chrome the same way as the static copy above, with the same result.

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
Issued for the correct February posting on the same contract: invoice M1 for $124,500 on its approval date and recognise it in February. Issued under gate 0.2. The certificate id and the fingerprint differ from those under gate 0.1 (id 0463e32e7dc7c295, fingerprint cbf687a12265ed4d), because the gate version and the record of where the terms came from are now part of what the id covers, and a rule file changed for contracts with no cap. The inputs, the obligations and their scripts did not change. Hashes are shortened.

| Field | Value |
|---|---|
| Result, as of | PASS, 2026-02-28 |
| Certificate id | 6921691a32320940 |
| Kind | unconditional (the action proposes no change order) |
| Terms | written by the data generator; not confirmed by a named person |
| Gate version; library | 0.2; curated level, version 0.2, fingerprint 885fc4b0a6753a23 |
| Prover | Z3 5.4.1; every obligation also cross-checked by the independent evaluator |
| Input hashes | terms 88dfe30b15aefbdf; history 057d7074867266da; ledger 4593e9d12a461bee; action 76e5742dbc2e333b |
| Assumptions | none (a dated posting, so no futures are involved) |

Obligations proved, each backed by a script any SMT solver can re-run (script hash in brackets): FP-3, milestone amounts plus the holdback equal the fee on February 28, 2026 (68749ae3bb96); FP-4, milestone M1 is billed only once approved and not beyond its amount (6ad058924bcb); FP-1, revenue for M1 is recognised only in or after the period of its acceptance (e12282590078); FP-2, recognised revenue for M1 does not exceed its amount (47b7b8d413f0); SH-3, cumulative billing through February 24, 2026 does not exceed the contract value (8a6ac4551658); SH-1, cumulative recognised revenue through February 2026 does not exceed the contract value (8a6ac4551658); SH-2, the recognition line is not negative (ece3bd214419).
