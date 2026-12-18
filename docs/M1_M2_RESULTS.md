# Milestones 1 and 2: results

21 Nov 2026. Dataset `data/v1` (hash `34dd5d92…`), Z3 5.4.1, Python 3.9.6. Rerun with `make all`; every number below comes from `experiments/results/m2_checks.json` and the `m2_redteam_*.json` files beside it.

## Summary

The generator, the invariant library and the gate are built and agree with each other. On 946 correct month-end postings the gate raised no false alarm at any library level, and it certified 549 of the 553 that fall inside the library's coverage. The other four were routed to a person because a judgment clause was unresolved. Everything outside coverage returned UNKNOWN, as designed.

The library now comes in three nested levels, and the first independent measurement compares them. An isolated author planted 308 wrong postings and 40 correct-but-unusual controls:

| Library level | Blocked | Routed to a person | Missed | Controls wrongly blocked |
|---|---|---|---|---|
| Brief: only the brief's section 5 rules | 211 (69%) | 2 | 95 (31%) | 0 of 40 |
| Curated: brief plus 9 guards I added | 266 (86%) | 2 | 40 (13%) | 0 of 40 |
| Exact: curated plus 7 rules that what is due is posted when due | 300 (97%) | 2 | 6 (2%) | 0 of 40 |

On the five error types the brief names, all three levels are identical: 77 of 78 blocked, 1 routed to a person.

The exact level's 97% is not an out-of-sample figure. I wrote those seven rules after reading which planted errors the curated level missed. A fresh planted set from a new isolated author is needed before that number can be quoted (section 7).

Two things are not done. Model-written contract text exists for 12 pilot contracts only. No real contract has been downloaded; that needs the author's go-ahead on specific files. (Ten were downloaded on 1 Dec: `REAL_CONTRACTS.md`.)

## 1. What was built

| Milestone | Piece | Where |
|---|---|---|
| 1 | Seeded sampler for terms and delivery history, four base shapes plus a hybrid | `generator/sampler.py`, `generator/catalog.py` |
| 1 | Ledger simulator: the correct billing and revenue for any contract and history | `generator/oracle.py` (isolated author) |
| 1 | Answer key, deterministic contract text, dataset command | `data/v1`, `generator/termsheet.py`, `generator/cli.py` |
| 1 | Model-written contract text and a fidelity check against the answer key | `generator/author.py`, `generator/fidelity.py` |
| 1 | Held-out split at two levels | `meta.json` per contract: `library_status`, `partition` |
| 2 | Invariant library in Z3, three nested levels | `invariants/` |
| 2 | Gate with counterexamples, certificates and three UNKNOWN routes | `gate/gate.py` |
| 2 | Hand-built cases, two differential tests, planted-error scorer | `tests/` |

**Library levels.** `Library(level=…)` selects one; the gate's default is `curated`.

| Level | Invariants | What it adds |
|---|---|---|
| `brief` | 12 | the brief's section 5, restated in Z3 |
| `curated` | 21 | 9 guards: no double billing, a milestone billed only once approved, entry types valid for the billing type, revenue not ahead of billing, retainer revenue in its month, well-formed change orders |
| `exact` | 28 | 7 rules: an approved milestone is invoiced and recognised in full in its month; the holdback likewise at final acceptance; every approved hour is invoiced unless the cap leaves no room; T&M revenue equals billing each month and is recognised against its own billing event; a schedule recognises revenue in the month it is earned |

The precedence rule between change orders is not a separate invariant: it is part of how every invariant reads a term. The exact rules deliberately do not fix the day of an invoice within its month.

## 2. Dataset

120 contracts, seed 20261121.

| Shape | In library (dev / test) | Held-out variation (dev / test) | Held-out shape (dev / test) |
|---|---|---|---|
| Fixed price | 19 / 9 | 6 / 2 | |
| Time and materials | 19 / 8 | 6 / 3 | |
| Retainer | 15 / 7 | 6 / 2 | |
| Hybrid (fixed-price phase, then T&M) | | | 13 / 5 |

- **Difficulty:** 44 simple, 46 with one change order, 30 with two or three.
- **Judgment clauses:** 17 contracts (14%), set by `judgment_rate`. This setting moves the certification rate directly.
- **Held-out variations:** upfront deposit, late-delivery credit, milestone removal, volume discount, monthly minimum, annual escalator.
- **Precedence cases:** 13 contracts have a locked term; in 3 a later change order expressly overrides it and in 1 it tries to and fails.
- **Text:** a deterministic rendering for all 120; model-written text for 12.

## 3. Checks

| Check | Result |
|---|---|
| Simulator's own hand-computed tests | 27 of 27 pass |
| Hand-built gate cases (36 test functions, 103 verdicts) | 36 of 36 pass |
| Ledger differential: every month-end posting the simulator calls correct, through the gate | 946 actions, 0 disagreements at each of the three levels |
| Forward differential: safe schedules, bad schedules, reference change orders, T&M plans | 336 actions, 0 disagreements at the curated and exact levels |
| Z3 against the independent evaluator on every obligation with no unknowns | no disagreement |

**Ledger differential by coverage** (the same at all three levels)

| Contract status | Certified | Routed to a person | UNKNOWN, not covered |
|---|---|---|---|
| In library | 549 | 4 | 0 |
| Held-out variation | 2 | 0 | 252 |
| Held-out shape | 0 | 0 | 139 |

The two certified actions on held-out contracts are dated before the change order that removes a milestone was signed. On those dates the contract was still inside coverage, so certifying is correct.

Overall 551 of 946 clean postings are certified (58%). That figure mostly reflects how much of the dataset was held out by design; it is not yet a finding about agents.

**Forward differential**

| Case | Count | Result |
|---|---|---|
| Safe fixed-price schedule (revenue on approval, holdback at final acceptance) | 116 | all proved for every future |
| Same schedule with one milestone's revenue on a fixed date | 116 | all rejected with a counterexample |
| Each change order proposed on its signing date | 28 | all proved |
| T&M plan against the cap | 76 | gate and simulator agree on all: 54 over the cap, 22 within |

The T&M row compares two different methods: a Z3 proof over all futures, and the simulator run on the single future in which everyone logs their scheduled hours.

**Mutation sweep (wiring check only).** I wrote these mutators and the library, so this shows the library is connected, not that it is good. Nine rule-breaking mutations: 1,649 of 1,649 blocked at the curated level. Three understatement mutations (revenue left for a later month, approved hours left unbilled, a milestone under-invoiced): 355 of 355 passed at the curated level and 355 of 355 were blocked at the exact level.

## 4. Planted errors from an isolated author

A separate Claude Sonnet context wrote `tests/redteam/plant.py` without access to `invariants/`, `gate/` or `tests/`. It starts from the simulator's correct month-end posting and plants one error per record: 308 wrong postings and 40 controls over all 77 in-library contracts (fixed price 112 wrong, time and materials 108, retainer 88). `make redteam` re-plants and re-scores.

Each cell is blocked / routed to a person / missed.

| Error class | Planted | Brief | Curated | Exact |
|---|---|---|---|---|
| Early recognition | 19 | 19 / 0 / 0 | 19 / 0 / 0 | 19 / 0 / 0 |
| Wrong rate after an effective date | 12 | 12 / 0 / 0 | 12 / 0 / 0 | 12 / 0 / 0 |
| Cap breach | 13 | 12 / 1 / 0 | 12 / 1 / 0 | 12 / 1 / 0 |
| Holdback released early | 13 | 13 / 0 / 0 | 13 / 0 / 0 | 13 / 0 / 0 |
| Change order applied retroactively | 21 | 21 / 0 / 0 | 21 / 0 / 0 | 21 / 0 / 0 |
| Locked term ignored | 4 | 4 / 0 / 0 | 4 / 0 / 0 | 4 / 0 / 0 |
| Double billing | 34 | 23 / 0 / 11 | 34 / 0 / 0 | 34 / 0 / 0 |
| Unbillable hours | 27 | 21 / 0 / 6 | 27 / 0 / 0 | 27 / 0 / 0 |
| Negative line or misused reversal | 14 | 12 / 0 / 2 | 13 / 0 / 1 | 14 / 0 / 0 |
| Wrong amount | 44 | 33 / 0 / 11 | 33 / 0 / 11 | 44 / 0 / 0 |
| Other (the planter's own inventions) | 73 | 31 / 0 / 42 | 62 / 0 / 11 | 67 / 0 / 6 |
| Missing entry | 34 | 10 / 1 / 23 | 16 / 1 / 17 | 33 / 1 / 0 |
| **All wrong postings** | **308** | **211 / 2 / 95** | **266 / 2 / 40** | **300 / 2 / 6** |
| Clean controls wrongly blocked | 40 | 0 | 0 | 0 |

**Reading the three levels**

- **The brief's own error types are fully covered by the brief's own rules.** The first five rows do not change across levels.
- **Brief to curated (95 misses to 40)** comes from five kinds of guard the brief's list does not have: entries of the wrong kind for the contract, such as hours on a fixed-price project or an unsupported deposit (19 more blocked); retainer revenue in the wrong month or left out (17); hours billed twice (9); a milestone invoiced before approval (7); and revenue ahead of billing (3).
- **Curated to exact (40 to 6)** is understatement and omission. Of the 40 curated misses, 15 understate (a milestone invoiced at half, revenue "deferred", a lower stale amount), 17 omit something due (an approved milestone not posted, a whole month-end run skipped, the holdback not released), and 8 have the right amounts on the wrong date or record. The brief's rules are upper bounds and "not before" rules, so they cannot see any of this until the contract is complete.
- **The 6 that remain at the exact level** are invoices dated on the wrong day within the right month: a milestone billed at month end instead of on approval (4), and an in-advance retainer fee billed at month end (2). Whether these are errors is arguable, and the exact rules leave the day of the month alone on purpose.
- **No false alarm at any level**, including on controls built to look unusual: hours regrouped into different items, events split or merged, and a reasoned reversal followed by a correcting line.

**The planter's own view** of what is hardest for a checker: hours shifted between two timecards at the same rate, a fixed-price invoice dated on the claim or target date, and revenue attributed to a different milestone. All three were blocked every time at the curated level.

## 5. Ambiguities and disagreements

The simulator's author, working only from `docs/SEMANTICS.md`, logged 29 ambiguities and 6 statements it judged wrong or self-contradictory. They are in `docs/DISAGREEMENTS.md`, with rulings in `SEMANTICS.md` section 12. Most are edge cases the sampler never generates; the gate rejects a proposed action that would create them.

One disagreement reached the tests: the spec did not say whether a true-up's `quarter_end` is a date or a month. The simulator wrote a date, the library expected a month, and 25 true-ups failed until the spec was fixed. This is the kind of error the two-author design exists to catch.

One bug of mine was caught by the hand-built cases: counterexample text could read a stale cached value. It affected wording, not verdicts.

The exact rules agreed with the simulator on all 946 postings the first time they were run.

## 6. What real contracts showed

A research agent read 14 real services contracts filed with the SEC (list in `generator/style/real_contract_candidates.json`, digest in `real_contract_style_digest.md`). Points that bear on realism:

- Amendments almost never restate the new total; it has to be derived. The current term sheet states increases but not totals, which matches.
- The first fixed-fee payment is often due on signing, not on delivery. That is the held-out `upfront_deposit` variation, which may deserve to be in the library.
- Several documents that say "cap" have no hard cap, only an estimate settled at the end. The generator has no such shape.
- No readable document had a percentage holdback, and retainers with visible figures were scarce. Public-sector PDFs are the likely source, and the agent's fetch tool could not read them.
- Real documents are inconsistent: drifting names, wrong cross-references, a table total 50 cents off its rows. The generator's answer key is always self-consistent.

## 7. Open items when this was written

1. **An out-of-sample test for the exact level.** The exact rules were written after seeing the curated misses, so 97% is in-sample. Milestone 4's planted errors should come from a new isolated author who has seen neither this planter's script nor the library, and H1 should report all three levels on that set.
2. **Model-written text.** The forked session ran the pilot with the author's go-ahead: 12 contracts written by Claude Fable 5.2 in isolated calls from the term sheet and the real-contract style digest, all passing the fidelity check, $5.69 spent. The full 120 would cost about $57 and has not been run.
3. **Real contracts as test data.** The 14 candidates are listed with links. Downloading any of them needs the author's go-ahead per file, and each needs a hand-confirmed answer key, which fits the milestone 3 confirm step. Seven have visible figures.
4. **Realism additions.** Cap-as-estimate contracts and deliberately inconsistent documents would make extraction harder and are not in the brief.

## 8. What these results cannot show

Zero false alarms is measured on postings from a simulator built from the same specification as the library, so it shows the two agree, not that either matches how real contracts are billed. The exact level in particular restates more of what the simulator does, so its agreement with the simulator is weaker evidence than the curated level's. All authors are Anthropic models, so a blind spot shared across the family is not controlled. Nothing here tests slow real-world outcomes, drift, willingness to pay, or whether an auditor would accept a proof as controls evidence; synthetic data reaches only what can be checked quickly from the action itself.
