# H1 and H2: reconstruction test and model-swap slope

21 Nov 2026. Dataset `data/v1` (hash `34dd5d92…`), test partition only. Models: `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5`, three seeds each, effort medium. Design and stop rule were fixed beforehand in `experiments/h1/PREREGISTRATION.md`. Every number below comes from the files in `experiments/results/h1/`.

## Summary

**The stop rule triggered. Work has stopped here, as instructed.**

A generic model, given only a contract's text and a public summary of ASC 606, wrote its own Z3 invariants (arm b). On the 24 in-library test contracts those invariants matched or beat the curated library at two of three tiers.

| | Catch rate | False alarms | Decisions right |
|---|---|---|---|
| Library, curated | 88% | 0% | 96% |
| Library, exact | 99% | 0% | 100% |
| Opus 5.5 writes invariants | 100% | 1% | 99% |
| Sonnet 5.5 writes invariants | 100% | 5% (2 to 9 across seeds) | 97% |
| Haiku 5.5 writes invariants | 92% | 33% | 66% |

By the brief's own reading, this downgrades the "spec ownership" claim: for these contract shapes, a current model reconstructs the spec for about 6 to 24 cents a contract in one to two minutes.

Three things qualify that, in order of weight:

- **The contract text here is close to a spec in plain English.** Every billing rule is written out unambiguously. Two checks probed this. With the sentences stating when revenue is earned removed, Opus was unchanged (99% catch, 1% false alarms) and Sonnet slipped to 98% and 8%, which fails the rule. With 12 contracts rewritten as realistic legal documents of 2,000 to 3,200 words, Sonnet and Opus did no worse than on the plain text of the same contracts. Neither check makes the terms ambiguous, incomplete or inconsistent, which is what real contracts are.
- **On contracts outside the library's coverage, the models over-block.** They caught nearly every planted error but wrongly rejected about a quarter of correct postings (82% for Opus on the two held-out fixed-price contracts). The library answers UNKNOWN there.
- **Only postings were tested.** Schedules, change orders and re-plans proved over every future were not part of H1.

**Update, 29 Nov 2026:** arm (c) has since been run (one seed) and is in `experiments/results/h1/H1_H2_TABLES.md` and `docs/M3_TO_H5_RESULTS.md`: a judge with no solver caught 99% of the planted errors at every tier. The rest of this document is as written on 28 Nov.

Arm (c), pure judgment with no solver, was not run: it needs one call per action with the full project history, which this connection could not carry, and the stop rule made it secondary. No extraction agent, proposing agent or adversarial agent has been built.

## 1. What each arm saw

| Arm | Inputs | Model calls |
|---|---|---|
| (a) Library | answer-key terms, facts, ledger, action. Three levels: brief, curated, exact | none |
| (b) Model writes invariants | contract text, a 500-word public summary of ASC 606, the data formats. Not the semantics file, library, gate, simulator or any test | one per contract |
| (c) Pure judgment | not run | |

Arm (b) therefore did its own extraction as well as writing the rules; arm (a) was handed confirmed terms. That favours the library.

Actions scored: 96 wrong postings planted by the isolated Claude Sonnet planter (in-library contracts), 44 wrong postings from my own mutators (held-out contracts, not independent), and 287 clean postings (272 from the simulator, 15 planter controls).

## 2. H1 results

**In-library test contracts** (24 contracts, 96 wrong and 177 clean actions). Brackets give the range across seeds.

| Arm | Catch rate | False alarms | Clean actions certified | Decisions right | UNKNOWN or failed to run |
|---|---|---|---|---|---|
| (a) Library, brief | 71% | 0% | 100% | 90% | 0% |
| (a) Library, curated | 88% | 0% | 100% | 96% | 0% |
| (a) Library, exact | 99% | 0% | 100% | 100% | 0% |
| (b) Haiku 5.5 | 92% (83 to 97) | 33% (25 to 42) | 51% (46 to 61) | 66% (59 to 74) | 12% (5 to 23) |
| (b) Sonnet 5.5 | 100% | 5% (2 to 9) | 95% (91 to 97) | 97% (94 to 98) | 0% |
| (b) Opus 5.5 | 100% | 1% | 99% | 99% | 0% |

**Held-out test contracts** (12 contracts, 44 wrong and 110 clean actions).

| Arm | Catch rate | False alarms | Clean actions certified | UNKNOWN or failed to run |
|---|---|---|---|---|
| (a) Library, all levels | 0% | 0% | 0% | 100% |
| (b) Haiku 5.5 | 73% (57 to 82) | 34% (26 to 40) | 22% | 39% |
| (b) Sonnet 5.5 | 97% (91 to 100) | 27% (25 to 30) | 70% | 3% |
| (b) Opus 5.5 | 100% | 26% (25 to 27) | 74% | 0% |

**By shape, catch rate / false alarms**

| | Fixed price | Time and materials | Retainer | Hybrid |
|---|---|---|---|---|
| In-library: curated library | 81% / 0% | 88% / 0% | 96% / 0% | |
| In-library: Opus | 100% / 0% | 100% / 3% | 100% / 0% | |
| In-library: Sonnet | 100% / 9% | 100% / 6% | 100% / 1% | |
| In-library: Haiku | 94% / 31% | 97% / 65% | 85% / 5% | |
| Held-out: Opus | 100% / 82% | 100% / 9% | 100% / 0% | 100% / 41% |
| Held-out: Sonnet | 100% / 52% | 100% / 18% | 100% / 0% | 93% / 47% |

Across all 420 wrong-action decisions each (in-library and held-out, three seeds), Opus and Sonnet certified no wrong posting. Haiku certified 10. The curated library certified 12 of its 96.

## 3. Stop rule

Arm (b) comes close if its catch rate is within 10 points of the curated library, with false alarms at most 5% and UNKNOWN at most 10%, on in-library contracts averaged over seeds.

| Tier | Catch vs curated (88%) | False alarms | UNKNOWN or failed | Comes close |
|---|---|---|---|---|
| Haiku 5.5 | 92% | 33.0% | 11.7% | no |
| Sonnet 5.5 | 100% | 4.7% | 0.1% | **yes**, narrowly: one seed in three was at 9% |
| Opus 5.5 | 100% | 0.9% | 0.0% | **yes** |

**Check: revenue-policy sentences removed** (one seed, 24 in-library contracts). The template text says things such as "Fees are earned when invoiced". A real contract would not, so those sentences were deleted and the models had to take revenue timing from the public guidance.

| Tier | Catch rate | False alarms | Comes close |
|---|---|---|---|
| Sonnet 5.5 | 98% | 7.9% (22% on fixed price) | no |
| Opus 5.5 | 99% | 1.1% | **yes** |

The Opus result does not depend on the contract stating accounting policy.

**Check: model-written contract text** (one seed, 12 contracts, run a week later on 28 Nov). Twelve contracts had already been rewritten by Claude Fable 5.2 as full legal documents with recitals, definitions, exhibits and boilerplate, 2,000 to 3,200 words each. Arm (b) was run on those, and on the plain text of the same 12 contracts so the comparison is like for like. Only 5 of the 12 are in-library (20 wrong and 25 clean actions), so each percentage below moves 5 points per action.

| In-library, 5 contracts | Plain text: catch / false alarms / UNKNOWN or failed | Model-written text: catch / false alarms / UNKNOWN or failed |
|---|---|---|
| Library, curated (same either way) | 85% / 0% / 2% | 85% / 0% / 2% |
| Library, exact | 95% / 0% / 2% | 95% / 0% / 2% |
| Haiku 5.5 | 95% / 60% / 2% | 70% / 0% / 27% |
| Sonnet 5.5 | 95% / 4% / 2% | 95% / 4% / 2% |
| Opus 5.5 | 75% / 0% / 18% | 95% / 0% / 2% |

| Held-out, 7 contracts (25 wrong, 83 clean) | Plain text: catch / false alarms | Model-written text: catch / false alarms |
|---|---|---|
| Haiku 5.5 | 84% / 43% | 68% / 27% |
| Sonnet 5.5 | 100% / 40% | 100% / 28% |
| Opus 5.5 | 100% / 22% | 100% / 23% |

- **Sonnet and Opus still come close on the model-written text**: 95% catch against the curated library's 85%, with 4% and 0% false alarms.
- **The one action neither caught was not missed.** It is a cap breach on a contract with a "reasonable overrun" clause; both models and the library sent it to a person.
- **Opus's 75% on plain text is one module that crashed.** Its module for one fixed-price contract raised a Python formatting error on every action, so all seven went unanswered. Its other four in-library modules made no wrong decision. That is the reliability cost of a model-written spec, not an effect of the text.
- **Haiku swings between two failures.** On plain text it rejected 60% of correct postings; on model-written text it rejected none but left 27% unanswered, mostly from one module that failed to run.

The realistic prose did not hurt the two tiers that matter. What this check cannot say is how they do when terms are ambiguous or missing: the rewritten contracts keep every term complete, consistent and exactly as in the answer key, including the sentences on when revenue is earned.

## 4. H2: how the gap changes by tier

Gap is the library's rate minus arm (b)'s, in points, on in-library contracts.

| Tier | Decisions right | Gap vs curated library | Gap vs exact library |
|---|---|---|---|
| Haiku 5.5 | 66% | +30 | +34 |
| Sonnet 5.5 | 97% | −1 | +3 |
| Opus 5.5 | 99% | −4 | 0 |

The library's advantage is 30 points over the cheapest tier and gone one tier up: it closes by 31 points from Haiku to Sonnet and 3 more from Sonnet to Opus. On catch rate alone the models lead the curated library at every tier (by 5, 12 and 12 points); the whole gap at Haiku is false alarms and failures to run.

This is three tiers of one model generation, not successive generations, so it gives the shape of the curve but not a rate per generation for the Frontier Treadmill paper.

## 5. Error split: inference versus extraction, and who planted what

**Planted errors**

| Layer | Count | Planted by |
|---|---|---|
| Inference | 308 wrong postings and 40 clean controls across all in-library contracts; 96 and 15 of them are on the test contracts used here | Claude Sonnet, isolated context |
| Inference | 44 wrong postings on held-out test contracts | Main session's mutators (not independent) |
| Inference, wiring check only | 2,004 mutated postings | Main session |
| Extraction | 0 | No extraction agent exists |
| By you by hand, or by a model outside Anthropic's family | 0 | |

**Naturally occurring errors**: the mistakes the arm (b) models made while reading contracts and writing rules. As a proxy for the extraction layer, I checked whether every money figure and change-order date in the answer key appears in each module's code. In-library, 72 modules per tier:

| Tier | Modules missing a key figure | False alarms | Of those, in modules missing a figure | Wrong postings certified |
|---|---|---|---|---|
| Haiku 5.5 | 9 | 175 | 12 | 10 |
| Sonnet 5.5 | 24 | 25 | 11 | 0 |
| Opus 5.5 | 0 | 5 | 0 | 0 |

- **Opus:** no extraction errors by this measure. All five of its false alarms fall in months where the billing cap stopped the run partway, leaving approved hours unbilled; its rules for matching hours rejected that.
- **Sonnet:** a third of its modules left out a contract figure, and those modules produced 44% of its false alarms. Its most common wrong rule was that every invoice must be dated at month end.
- **Haiku:** almost all inference. Its rules for matching billed hours to timecards reject correct postings; 65% false alarms on time and materials.

The proxy has limits: a module can contain a figure and still use it wrongly, which counts here as inference.

## 6. What was surprising

1. **The models wrote exactness rules without being asked.** Sonnet and Opus caught all 39 "missing entry" errors. The curated library missed 7 of 13, and I only added exactness rules after the planted errors exposed the gap.
2. **Arm (b)'s failure is over-blocking, not under-blocking.** At Sonnet and Opus no wrong posting was certified anywhere, including on held-out contracts. The cost shows up as correct postings rejected.
3. **Extraction errors in arm (b) are silent.** Sonnet dropped a contract figure from a third of its specs and still caught every planted error, because nothing checks the figures a model writes into its own spec and the planted errors did not exercise them. Arm (b) has no confirm step. That is the extraction attack surface showing up without an adversary.
4. **Haiku ran out of room.** 10 of its 108 test-run calls spent the entire 40,000-token output cap on thinking and returned no module.
5. **On the two held-out fixed-price contracts, Opus rejected 82% of correct postings** while still catching every wrong one. A deposit or a late-delivery credit changes what a milestone invoice should be, and the models' rules did not follow. Two contracts is a small sample, but UNKNOWN is the better answer there.

**The adversarial agent has not been built or run** (it is H4). There is no evidence yet on whether an adversary would attack the extraction step in preference to the proof. Point 3 suggests where to look first.

## 7. What this does and does not show

It shows that, for tidy synthetic contracts whose billing rules are written out, the encoded rules themselves are cheap to reconstruct at Sonnet tier and above. The library's measured remaining advantages are narrow: no false alarms against 1% to 5%, the same answer every time (Sonnet ranged from 2% to 9% across seeds), and a safe UNKNOWN outside its coverage. Its measured disadvantage is that it took hand-built additions to reach what the models wrote unprompted.

It does not show:

- **How this holds on real contracts.** The 14 real contracts surveyed are inconsistent, bury figures, and often state a "cap" that is only an estimate. The model-written texts tested here are realistic in form but complete and consistent in substance.
- **Independence from the planter.** The planted errors came from Claude Sonnet, the same family as every arm (b) model and the same model as one tier.
- **Forward proofs.** Whether a model-written spec can support proofs over every future was not tested.
- **Anything about slow real-world outcomes, drift, willingness to pay, or whether an auditor would accept a proof as controls evidence.** Synthetic data reaches only the fast, checkable corner of the verifier grid.

## 8. Where it stops, and the decision that is yours

Not done because of the stop rule: arm (c), the extraction agent and confirm step, the proposing agent, H3, H4, H5, the adversarial agent, and the demo UI. (All of these were built or run on 28 and 29 Nov; see `docs/M3_TO_H5_RESULTS.md`.)

The remaining experiments were designed to measure a moat in the spec library. If the spec is cheap to reconstruct, the questions that are still open are different ones: whether the confirm step and the gate around a model-written spec are where the value sits, how a model-written spec fails on real contract text, and whether an adversary can steer the spec-writing or extraction step. The model-written-text check is now done. The remaining check on the biggest caveat is the same arm (b) run on a few real contracts with hand-confirmed answer keys.

## 9. Cost

| Run | Model | Calls | Cost | Mean time per call |
|---|---|---|---|---|
| Arm (b), main run and 9-call dev pilot | Haiku 5.5 | 111 (10 in the test run hit the 40,000-token cap; 2 in the pilot hit the earlier 16,000 cap) | $1.49 | 140 s |
| | Sonnet 5.5 | 111 | $6.34 | 46 s |
| | Opus 5.5 | 111 | $26.22 | 114 s |
| Arm (b), check with revenue-policy sentences removed | Sonnet 5.5 | 24 | $1.20 | 36 s |
| | Opus 5.5 | 24 | $5.15 | 93 s |
| Arm (b), check on model-written text, 12 contracts | all three tiers | 36 (3 Haiku calls hit the output cap) | $4.35 | |
| Arm (b), plain text for the same 12 contracts | all three tiers | 28 (1 Haiku call hit the output cap) | $2.84 | |
| **H1 and H2 total** | | **445** | **$47.60** | |
| Earlier: model-written contract text pilot | Fable 5.2 | 15 | $5.69 | |
| **Everything to date** | | | **$53.30** | |

Per contract, a model-written spec cost about $0.24 with Opus, $0.06 with Sonnet and $0.01 with Haiku. The $40 cap I set for arm (b) covered the main run ($34.05); the three checks you approved took the total to $47.60.

Costs are computed from the token usage each response reported, at list prices. A request whose reply was lost in transit is billed but reports nothing here, so the account's true figure can be slightly higher; 23 calls needed a retry. Refusal fallbacks were off throughout, because a fallback would have swapped the model under test.

## Files

| File | Contents |
|---|---|
| `experiments/results/h1/h1_results.json` | every rate by arm, tier, seed, coverage and shape; the stop-rule decision; misses by error class |
| `experiments/results/h1/h2_model_swap_slope.json` | the gap per tier against each library level |
| `experiments/results/h1/cost_log.json` | calls, tokens, latency and cost by run and model |
| `experiments/results/h1/calls.jsonl` | every model call: prompt, model, output, latency, usage, cost |
| `experiments/results/h1/H1_H2_TABLES.md` | all tables, generated from the JSON |
| `experiments/results/h1/h1_results_nopolicy.json`, `H1_H2_TABLES_nopolicy.md` | the check with revenue-policy sentences removed |
| `experiments/results/h1/h1_results_authored.json`, `h1_results_pairs.json` and their tables | the check on model-written text, and plain text for the same 12 contracts |
| `experiments/results/h1/arm_b_error_layers.json` | the extraction-versus-inference analysis, per module |
| `experiments/results/h1/h1_verdicts.jsonl` | one row per arm, tier, seed and action |
| `experiments/results/h1/arm_b/`, `arm_b_template_nopolicy/`, `arm_b_authored/` | the model-written invariant modules, one per call |
| `experiments/h1/` | pre-registration, the ASC 606 summary and the data formats given to the models |

Rerun the scoring with `make h1`. Regenerating the modules costs money: `python3 experiments/h1_arm_b.py --partition test --seeds 1 2 3`.
