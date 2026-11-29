# Build log: everything done so far

Certinia proof gate, sessions of 21 and 28 Nov 2026. Milestones 1 and 2 are committed as `a18d9cf` on branch `milestones-1-2`; the H1 and H2 work described at the end is not yet committed. This file is the record of what was done, by whom, what was checked, and what was not done.

## Status at a glance

| Brief milestone | Status |
|---|---|
| 1. Generator, four shapes, ground truth, held-out split | Done |
| 2. Invariant library and gate with counterexamples, tested on hand-built cases | Done |
| 3. Extraction agent and confirm step | Not started |
| 4. Proposing agent and error planting | Error planting done for the inference layer only; no proposing agent |
| 5. H1 (reconstruction test) and H2 (model-swap slope) | Run on the test partition for arms (a) and (b), with three checks on the contract text. Arm (c) not run. **The stop rule triggered, so work stopped here** |
| 6. H3, H4, H5 | Not started. No adversarial agent has been built or run |
| 7. Demo UI | Not started |

## What you decided

| When | Decision |
|---|---|
| Alignment, Q1 | The gate does both: checks postings dated now, and proves schedules, change orders and re-plans over every future |
| Q2 | Two-level holdout: a contract-level test split, plus held-out variations and a held-out hybrid shape |
| Q3 | Use real contracts found online for realism; otherwise generate contract text in a separate context |
| Q4 | Include errors the spec does not forbid; plant errors with a different model and context |
| Q5 | Anthropic models only |
| After milestone 2 | Add exactness rules as a second library, and run both |
| During the session | Go-ahead for the 12-contract authoring pilot (given in the forked session) |
| Before H1 | If arm (b) comes close to the curated library, stop and bring it back before building the rest |
| During H1 | Go-ahead for the check with revenue-policy sentences removed |
| After H1, 28 Nov | Go-ahead to rerun arm (b) on the 12 model-written contracts, and on the plain text of the same contracts so the comparison is like for like |

## What was done, in order

1. **Read the brief and checked the environment.** Python 3.9.6, no Z3, only an Anthropic key.
2. **Verified Certinia's object names** against its public documentation (a research agent, 49 page reads). Findings: the label is "Assignment", not "Resource Assignment"; there is no Change Order object, the documented concept is a Change Request; holdback and retainer are not documented. Recorded in `core/vocab.py`.
3. **Wrote the contract semantics** (`docs/SEMANTICS.md`): every data format and what each term means for billing and revenue.
4. **Wrote the sampler** (`generator/sampler.py`, `catalog.py`): seeded terms and delivery history for fixed price, time and materials, retainer and a hybrid; change orders with effective dates and locked terms; judgment clauses; six held-out variations; a stratified dev/test split.
5. **Had the ledger simulator written in isolation** (`generator/oracle.py`, Claude Opus, saw only the semantics file and `core/`). It passed 27 hand-computed tests of its own and logged 29 ambiguities in the spec, which I ruled on (`SEMANTICS.md` section 12).
6. **Wrote the invariant library** (`invariants/`): a small formula layer that compiles to Z3 and can also be evaluated directly; the rules for which term is in effect on a date; one module per shape; shared identities; change-order rules.
7. **Wrote the gate** (`gate/gate.py`): PASS with a certificate, FAIL with plain-language counterexamples, UNKNOWN for uncovered terms, unresolved judgments or solver limits.
8. **Tested.** Hand-built cases; a differential test putting every correct month-end posting from the simulator through the gate; a second differential test for the forward proofs; a mutation sweep as a wiring check.
9. **Had errors planted in isolation** (`tests/redteam/plant.py`, Claude Sonnet, could not read the library, gate or tests): 308 wrong postings and 40 controls.
10. **Added library levels** after you chose to run both: `brief`, `curated`, `exact`.
11. **In a forked session at your request:** the term-sheet renderer and dataset command, the fidelity checker, and the model-written contract text pilot.
12. **Wrote up and committed milestones 1 and 2.**
13. **Ran H1 and H2** (next section).

## H1 and H2

Full results are in `docs/H1_H2_RESULTS.md`.

1. **Fixed the design first** (`experiments/h1/PREREGISTRATION.md`): arms, models, seeds, data, measures, the stop rule and a $40 cap.
2. **Wrote what arm (b) is allowed to see:** a 500-word public summary of ASC 606 and a description of the data formats with no rules in it (`experiments/h1/`).
3. **Built the harness:** a logged API client (`experiments/llm.py`), the action set (`h1_tasks.py`), the arm (b) generator (`h1_arm_b.py`), a sandbox that runs model-written invariant modules with a restricted import list (`h1_sandbox.py`), the scorer with the stop rule (`h1_evaluate.py`), a table generator and an error-layer analysis.
4. **Piloted on three dev contracts** (9 calls, $0.96). Two harness faults surfaced and were fixed before the test run: my sandbox blocked an import that Python's own date library makes internally, and a 16,000-token output cap left Haiku no room. The prompt was not changed after the pilot.
5. **Ran arm (b) on the 36 test contracts:** three tiers, three seeds, 324 calls, $33.09.
6. **Ran the check you approved:** contract text with every "earned when" sentence removed, Sonnet and Opus, one seed, 24 in-library contracts, 48 calls, $6.35.
7. **Scored and applied the stop rule.** It triggered for Sonnet and Opus, and for Opus it survived the check. Work stopped.
8. **A week later, ran the check on realistic contract text** (28 Nov): arm (b) on the 12 contracts rewritten as full legal documents (36 calls, $4.35), and on the plain text of the same 12 (28 calls, $2.84). Sonnet and Opus did no worse on the realistic text. Only 5 of the 12 are in-library, so the sample is small.

Result in one line: on in-library contracts Opus-written invariants caught 100% of planted errors with 1% false alarms and Sonnet's caught 100% with 5%, against the curated library's 88% and 0%. Haiku's did not come close (33% false alarms).

## Who wrote what

| Piece | Author | What it could see |
|---|---|---|
| Semantics, sampler, invariant library, gate, hand-built tests, mutation sweep, H1 harness and prompts | Main session (Claude Fable 5.2) | Everything |
| Ledger simulator and its 27 tests | Separate context, Claude Opus | `docs/SEMANTICS.md`, `core/` |
| Planted errors (308 wrong, 40 controls) | Separate context, Claude Sonnet | Semantics, action format, simulator, data. Not the library, gate or tests |
| Certinia vocabulary check; real-contract style digest | Separate research contexts | Public web only |
| Term sheet, dataset command, fidelity checker, authoring script | Forked session (Claude Fable 5.2) | The project, at your direction |
| Model-written contract text, 12 contracts | One isolated Claude Fable 5.2 API call each | The term sheet and the style digest only |
| Arm (b) invariant modules: 445 calls, of which 15 returned no module | One isolated API call each: Haiku 5.5, Sonnet 5.5 or Opus 5.5 | The contract text, the ASC 606 summary and the data formats only |

Nothing was planted by hand by you, and nothing by a model outside Anthropic's family.

## Errors so far, by layer and author

| Layer | Count | Made or planted by |
|---|---|---|
| Inference, planted | 308 wrong postings, plus 40 correct controls | Claude Sonnet, isolated context |
| Inference, planted on held-out test contracts for H1 | 44 wrong postings | Main session's mutators (not independent) |
| Inference, wiring check only | 2,004 mutated postings across 12 mutators | Main session (same author as the library) |
| Extraction, planted | 0 | No extraction agent exists |
| Extraction, natural, inside arm (b) | Modules missing a contract figure, in-library: Haiku 9 of 72, Sonnet 24 of 72, Opus 0 of 72 | The arm (b) models, while reading contracts |
| Inference, natural, inside arm (b) | False alarms on 531 clean in-library decisions per tier: Haiku 175, Sonnet 25, Opus 5 | The arm (b) models, while writing rules |
| Natural errors by an agent proposing actions | 0 | No proposing agent has run |

## What was checked, and the numbers

| Check | Result |
|---|---|
| Simulator's hand-computed tests | 27 of 27 |
| Hand-built gate cases | 36 of 36 (103 verdicts) |
| Simulator's correct postings through the gate | 946 actions, 0 disagreements at all three library levels |
| Forward proofs against the simulator | 336 actions, 0 disagreements at curated and exact |
| Planted errors, brief level | 211 of 308 blocked, 2 to a person, 95 missed, 0 of 40 controls wrongly blocked |
| Planted errors, curated level | 266 blocked, 2 to a person, 40 missed, 0 false alarms |
| Planted errors, exact level | 300 blocked, 2 to a person, 6 missed, 0 false alarms (in-sample: those rules were written after seeing the curated misses) |
| H1 scoring reproduces from saved modules | `make h1` gives the same tables |

Detail is in `docs/M1_M2_RESULTS.md` and `docs/H1_H2_RESULTS.md`.

## Problems hit

- **Aircraft connection.** Z3's 45 MB download ran at about 300 bytes a second and first arrived corrupted; pip refused it on checksum. I re-downloaded with resume, verified the SHA-256 against PyPI's, and installed from the local file. H1 requests were sent unstreamed to keep bytes down; 23 needed a retry.
- **Dropped agents.** The research agent dropped twice and the error planter three times. Each was resumed; the planter finished on the fourth attempt.
- **One spec disagreement** between simulator and library (the format of a true-up's quarter end), found by the differential test and fixed in the spec.
- **Bugs of mine, each found before it affected a reported number:** stale cached values in counterexample wording; a cap test that did not test what it claimed; the sandbox import fault; and a shell quoting slip that made the queued check run on no contracts, so I reran it.
- **Arm (c) not run.** One call per action with the full project history was too heavy for the aircraft connection, and the stop rule made it secondary.
- **A go-ahead I dropped.** On 21 Nov your "Yes, run it" for the model-written-text check arrived alongside a background notification and I answered the notification, doing nothing. The check ran on 28 Nov after you prompted again.

## Money spent

| Item | Calls | Cost |
|---|---|---|
| Model-written contract text pilot (Claude Fable 5.2) | 15 logged, 12 texts accepted | $5.69 |
| H1 arm (b): dev pilot and test run | 333 | $34.05 |
| H1 arm (b): check with revenue-policy sentences removed | 48 | $6.35 |
| H1 arm (b): check on model-written text, 12 contracts | 36 | $4.35 |
| H1 arm (b): plain text for the same 12 contracts | 28 | $2.84 |
| **Total** | **460** | **$53.30** |

Logs: `data/v1/logs/author_calls.jsonl` and `experiments/results/h1/calls.jsonl`, summarised in `experiments/results/h1/cost_log.json`. Costs are computed from the usage each response reported; a reply lost in transit is billed but not logged, so the account's figure can be slightly higher. Agents run inside this Claude session (the simulator author, the planter, the research agents) are not API calls from the harness and are not in these logs.

## Not done

- Arm (c) of H1.
- No extraction agent, confirm screen, proposing agent or adversarial agent. There is therefore no evidence yet on attacks against the extraction step.
- H3, H4 and H5 have not been run.
- Model-written text exists for 12 of 120 contracts; the full set would cost about $57. No contract with ambiguous, missing or inconsistent terms has been tested.
- No real contract has been downloaded. 14 SEC-filed candidates are listed in `generator/style/real_contract_candidates.json`.
- No demo UI.

## How to rerun

`make all` regenerates `data/v1` and reruns every milestone 1 and 2 check. `make redteam` re-plants and re-scores at each library level. `make h1` re-scores H1 and H2 from the saved modules at no cost.
