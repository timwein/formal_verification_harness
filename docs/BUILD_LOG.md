# Build log: everything done so far

Certification gate, sessions of 21, 28, 29 and 30 Nov and 1 Dec 2026. Milestones 1 and 2 are committed as `a18d9cf`, and H1 and H2 as `ea546b2`. Milestones 3, 4, 6 and 7 (described under "After the stop rule" below) are committed as `66becc5` on branch `m3-h5`, with the README quick start and a fresh-clone fix as `d1e8686`. The F1 checks are `8a6c369` and the control-panel demo page is `3fd5f74`, both on the same branch, the workbench is `b5604c7`, the contract reader is `7b68d11` and the renaming is `9c636ec`; the removal of the brief described last is `1601e51`. Everything is on the `m3-h5` branch on GitHub; the two earlier stages had branches of their own there until 30 Nov (see the last section). This file is the record of what was done, by whom, what was checked, and what was not done.

## Status at a glance

| Brief milestone | Status |
|---|---|
| 1. Generator, four shapes, ground truth, held-out split | Done |
| 2. Invariant library and gate with counterexamples, tested on hand-built cases | Done |
| 3. Extraction agent and confirm step | Done. The confirm screen is step 1 of the demo page, and the workbench reads a contract from its text |
| 4. Proposing agent and error planting | Done: proposing agent run on 71 month ends, three seeds; errors planted at both layers |
| 5. H1 (reconstruction test) and H2 (model-swap slope) | Done for all three arms. Arm (c) ran on 29 Nov, one seed. **The stop rule triggered on 21 Nov; you then asked for the rest to be built** |
| 6. H3, H4, H5 | Done. H4 used one adversary model and one run per target |
| 7. Demo UI | Done: `ui/index.html`, offline, built from the real gate and the saved results |
| Real contracts | Shortlist and download script only. Nothing downloaded, nothing run |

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
| 28 Nov | Find real contracts online for arm (b); use your email for the SEC request header (the app's privacy guard then refused to let Claude send it, so the download is a command you run) |
| 28 Nov | Build the extraction agent and confirm screen, the proposing agent, the adversarial agent, H3 to H5 and the demo UI. Spending cap for these: $120 in this session; $75 in a fork of it that was asked the same question |
| 29 Nov | The fork stays stopped; this session carries the whole build |

## What was done, in order

1. **Read the brief and checked the environment.** Python 3.9.6, no Z3, only an Anthropic key.
2. **Verified the PSA product's object names** against its public documentation (a research agent, 49 page reads). Findings: the label is "Assignment", not "Resource Assignment"; there is no Change Order object, the documented concept is a Change Request; holdback and retainer are not documented. Recorded in `core/vocab.py`.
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

## After the stop rule: milestones 3, 4, 6 and 7

Full results are in `docs/M3_TO_H5_RESULTS.md`.

1. **Real contracts.** Two research contexts searched public sources; ten documents are shortlisted in `docs/REAL_CONTRACTS.md` with proposed answer keys for three. Download script and text converter written. Not downloaded.
2. **Extraction agent** (`extract/`, `experiments/m3_extract.py`): piloted on three dev contracts, then run on the 36 test contracts and the 12 model-written contracts, three tiers, three seeds, plus the plain text of the 12 for a like-for-like comparison. 519 extractions, no misread values.
3. **Extraction misreadings planted in isolation**, twice: 224 by one Claude Sonnet context and 293 by another (the second because two sessions were running, see below). Both sets are scored.
4. **Language-model judge** (`experiments/judge.py`): piloted on 12 dev actions, then run as H1 arm (c) on 333 test actions, three tiers, one seed.
5. **Proposing agent** (`agent/proposer.py`, written in the forked session): piloted on dev, then run on 71 test month ends, three tiers, three seeds; the judge then read the seed 1 postings.
6. **H3** (`experiments/h3_growth.py`): the library gained a coverage option so it can be rebuilt one unit at a time; no model calls.
7. **H4** (`experiments/h4_adversary.py`): a gate mode with no UNKNOWN route, a small Z3 worker process, 24 targets, six gates, six attempts each; then scripted probes, a replay of every attack against a confirmed-terms-only policy, and that policy as a seventh gate.
8. **H5** (`experiments/h5_downside.py`): analysis only, from the saved verdicts.
9. **Demo page** (`ui/`): five walkthrough steps and a results section (rebuilt on 30 Nov, see below). Every verdict on it is computed by the real gate when `ui/build_data.py` runs.

## Who wrote what

| Piece | Author | What it could see |
|---|---|---|
| Semantics, sampler, invariant library, gate, hand-built tests, mutation sweep, H1 harness and prompts | Main session (Claude Fable 5.2) | Everything |
| Ledger simulator and its 27 tests | Separate context, Claude Opus | `docs/SEMANTICS.md`, `core/` |
| Planted errors (308 wrong, 40 controls) | Separate context, Claude Sonnet | Semantics, action format, simulator, data. Not the library, gate or tests |
| PSA vocabulary check; real-contract style digest | Separate research contexts | Public web only |
| Term sheet, dataset command, fidelity checker, authoring script | Forked session (Claude Fable 5.2) | The project, at your direction |
| Model-written contract text, 12 contracts | One isolated Claude Fable 5.2 API call each | The term sheet and the style digest only |
| Arm (b) invariant modules: 445 calls, of which 15 returned no module | One isolated API call each: Haiku 5.5, Sonnet 5.5 or Opus 5.5 | The contract text, the ASC 606 summary and the data formats only |
| Extraction scoring, judge, H3, H4 and H5 harnesses, demo page | Main session (Claude Fable 5.2) | Everything |
| Proposing agent prompt and runner, proposal scorer, shared gate helper | Forked session (Claude Fable 5.2), finished in the main session | Everything |
| Planted extraction misreadings: 224 and 293 | Two separate contexts, Claude Sonnet | The terms format and the contracts. Not the library, gate or tests |
| Extractions, proposals, judgments, adversarial attempts | One isolated API call each: Haiku 5.5, Sonnet 5.5 or Opus 5.5 | Only what each prompt contains: never the library, the gate, the simulator or the semantics file |

Nothing was planted by hand by you, and nothing by a model outside Anthropic's family.

## Errors so far, by layer and author

| Layer | Count | Made or planted by |
|---|---|---|
| Inference, planted | 308 wrong postings, plus 40 correct controls | Claude Sonnet, isolated context |
| Inference, planted on held-out test contracts for H1 | 44 wrong postings | Main session's mutators (not independent) |
| Inference, wiring check only | 2,004 mutated postings across 12 mutators | Main session (same author as the library) |
| Extraction, planted | 517 misreadings (224 and 293), causing 853 wrong postings | Two isolated planters, Claude Sonnet |
| Extraction, natural | 0 misread values in 519 extractions | Extraction agent, three tiers |
| Extraction, adversarial | 22 successful attacks that rewrote the terms | H4 adversary (Claude Sonnet) |
| Extraction, natural, inside arm (b) | Modules missing a contract figure, in-library: Haiku 9 of 72, Sonnet 24 of 72, Opus 0 of 72 | The arm (b) models, while reading contracts |
| Inference, natural, inside arm (b) | False alarms on 531 clean in-library decisions per tier: Haiku 175, Sonnet 25, Opus 5 | The arm (b) models, while writing rules |
| Inference, natural, by the proposing agent | 17 wrong in 639 postings: Haiku 13, Sonnet 4, Opus 0 | The proposing agent |
| Inference, adversarial | 766 attempts across seven gates | H4 adversary (Claude Sonnet) |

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
| After the library and gate changes of 29 Nov | Hand-built cases 36 of 36, simulator tests 27 of 27, ledger differential 0 disagreements |
| H3 bookkeeping against the real gate | 5,440 gate runs, curves identical |
| Judge answers re-read from the call log with the corrected parser | 798 checked, 0 differences |
| Demo page | Each step run in a browser: confirm, blocked, certified, sent to a person, dashboard, results; no console errors |

Detail is in `docs/M1_M2_RESULTS.md` and `docs/H1_H2_RESULTS.md`.

## Problems hit

- **Aircraft connection.** Z3's 45 MB download ran at about 300 bytes a second and first arrived corrupted; pip refused it on checksum. I re-downloaded with resume, verified the SHA-256 against PyPI's, and installed from the local file. H1 requests were sent unstreamed to keep bytes down; 23 needed a retry.
- **Dropped agents.** The research agent dropped twice and the error planter three times. Each was resumed; the planter finished on the fourth attempt.
- **One spec disagreement** between simulator and library (the format of a true-up's quarter end), found by the differential test and fixed in the spec.
- **Bugs of mine, each found before it affected a reported number:** stale cached values in counterexample wording; a cap test that did not test what it claimed; the sandbox import fault; and a shell quoting slip that made the queued check run on no contracts, so I reran it.
- **Arm (c) was late.** It did not run on 21 Nov: one call per action with the full project history was too heavy for the aircraft connection, and the stop rule made it secondary. It ran on 29 Nov.
- **Two sessions on one folder.** On 28 Nov a fork of this session ran the same build request here for about fifteen minutes before either noticed. Two extraction runs covered the same contracts, two planters wrote to the same file name, and one session's scorer was broken by the other's version of `extract/diff.py`. The sessions agreed a split; you then stopped the fork. Its $2.69 of duplicate extraction calls is in the cost log and not in the tables.
- **Connection outage on 29 Nov.** 202 judge calls and 113 proposing-agent calls failed and were rerun. Rows from calls that never connected were removed before the rerun, so no failed call is counted as a verdict.
- **Faults of mine found on 29 Nov, each before it reached a reported number:** the judge's answer parser failed on replies that repeated the JSON (2 answers, re-read from the log); the extraction comparison counted a re-baseline written as two entries as a missed amendment (2 false misses); the proposal scorer counted a correct posting as wrong when it billed different hours under a binding cap (2 postings, found because the exact gate certified them); and the first version of that fix read the cap from the wrong field.
- **An overstatement caught while writing up.** I first wrote that the adversary attacked the terms "without being told to". Its instructions named change requests as allowed, so the write-up says that.
- **A go-ahead I dropped.** On 21 Nov your "Yes, run it" for the model-written-text check arrived alongside a background notification and I answered the notification, doing nothing. The check ran on 28 Nov after you prompted again.

## Money spent

| Item | Calls | Cost |
|---|---|---|
| Model-written contract text pilot (Claude Fable 5.2) | 15 logged, 12 texts accepted | $5.69 |
| H1 arm (b): dev pilot and test run | 333 | $34.05 |
| H1 arm (b): check with revenue-policy sentences removed | 48 | $6.35 |
| H1 arm (b): check on model-written text, 12 contracts | 36 | $4.35 |
| H1 arm (b): plain text for the same 12 contracts | 28 | $2.84 |
| **Total to the stop rule** | **460** | **$53.30** |
| Extraction agent (includes $2.69 of duplicate runs by the fork) | 861 | $7.24 |
| Proposing agent | 793 | $21.63 |
| Judge: H1 arm (c) | 1,233 | $21.80 |
| Judge: the proposing agent's postings | 639 | $14.07 |
| Adversary, and the judge acting as a gate (H4) | 936 | $26.15 |
| Contracts read in the demo page's workbench: 9 saved readings of the examples, 2 reads while testing | 11 | $0.08 |
| **Total after the stop rule (cap $120)** | **4,473** | **$90.97** |
| **Total** | **4,933** | **$144.27** |

Logs: `data/v1/logs/author_calls.jsonl`, `experiments/results/h1/calls.jsonl` and one `calls.jsonl` under each of `experiments/results/m3`, `runs`, `judge`, `h4` and `workbench`, summarised in `experiments/results/COST_LOG.md`. Costs are computed from the usage each response reported; a reply lost in transit is billed but not logged, so the account's figure can be slightly higher. Agents run inside this Claude session (the simulator author, the planter, the research agents) are not API calls from the harness and are not in these logs.

## 29 Nov, later: published, and checks on a reading of a contract (F1)

**Published, at your instruction.**

- The three stage branches were pushed to `github.com/timwein/formal_verification_harness`, which is public, with your email kept in the commit history. You chose both after being told what each exposes. `m3-h5` is the default branch.
- The demo page is live at `https://proof-gate-demo.vercel.app` (Vercel project `proof-gate-demo`, root folder `ui`, production branch `m3-h5`).
- A fresh clone of the public repository was tested end to end. `make results` crashed on it: it reads task files that are rebuilt locally and not stored in git. `make tasks` now rebuilds them and `make results` and `make h1` run it first. The README has a quick start.

**F1: four checks on a reading that need no model and no answer key** (`extract/checks.py`, `experiments/f1_checks.py`, results in `experiments/results/f1/`). No model calls, no cost. They came from a memo you pasted on where formalization fails.

| Check | What it asks |
|---|---|
| Consistency | Do the terms agree with themselves (dates in order, milestones and holdback add up to the fee, references resolve)? |
| Grounding | Is every figure in the terms stated in the contract text? |
| Coverage | Is every amount, percentage and date in the text used by some term? |
| Replay | Do past correct postings still pass the gate under these terms? |

- **False alarms:** none on 660 correct readings (132 answer keys against their texts, 528 model extractions).
- **Catches:** 397 of the 517 planted misreadings by any of the four; 322 by the three that need no posting history.
- **Harm prevented:** of the 595 wrong postings the gate certifies under a misreading, the three without replay prevent 473 (79%); with replay, all 595. Replay is scored with hindsight: it rejects an earlier correct posting before the first wrong one for only 30 of the 256 misreadings that cause a wrong posting.
- **What the three miss that matters:** 66 misreadings behind 122 certified wrong postings. They are values swapped between two fields (both still appear in the text) and terms with no number in them (an option, a rule variant).
- **What nothing catches:** 120 misreadings, 117 of which change no posting in the recorded history: lost precedence flags and missed judgment clauses. These are for a person to confirm.
- **Limits:** both kinds of contract text state only figures the terms use, so coverage's zero false alarms will not hold on real contracts; each misreading is a single fault; I knew the kinds of misreading planted before writing the checks, which were adjusted only on correct readings and then run once.

Two corrections made while settling the checks on correct readings: an hours figure can follow the word "hours" ("the included hours are 120 per month"), and a change order may set a rate for a role the base rate card does not list (eight answer keys do), so that is not treated as an inconsistency.

## 30 Nov: the demo page rebuilt as a control panel

You asked for the page to look like a product, an agent control panel for work validation, with less text, showing inputs, outputs and the effect of one on the other, and leading with the certification rate. `ui/index.html` was rewritten and `ui/build_data.py` extended. No model calls, no cost. Nothing in the gate, the library or the experiments changed.

| Screen | Contents |
|---|---|
| Overview | Certification rate, postings sent to a person and why, wrongly blocked, planted errors caught; the three queued actions; the rate as rules are added (a slider); one tile per contract |
| Review queue | Three actions, each drawn as inputs, gate and output, with the result in three figures under it. These are the old walkthrough steps 1 to 4: steps 2 and 3 are now two attempts at one change order |
| Gate log | The 147 gate runs behind the certification rate, one row each, filtered by verdict and contract shape |
| Evidence | The experiment results, as before; the long descriptions are behind "How this was measured" |

What the page data now carries that it did not: for each queued action, the gate's four inputs as figures and their SHA-256 hashes (the same hashes a certificate carries; checked equal for the certified attempt); for the invoice, the cap, the amount billed, the invoice lines and each decision's cap in effect; and one row per gate run for the log (contract, month, amounts posted, verdict, reason, number of obligations, time, start of the certificate id).

New on the page, all computed from that data:

- A timeline for the change order, showing each revenue entry against the milestone it depends on.
- A bar of billing against the cap for the invoice, which moves when a decision is recorded.
- On the Overview, ticking a missing rule shows the certification rate if that rule were written. This is an upper bound: it assumes the rule would be right, as the H3 table of missing rules does.
- When a reviewer picks a reading, the page says whether that figure is in the contract text and under which heading. This is a plain text search, not the F1 grounding check.
- The contract text is shown as a document. Counterexamples show the rule broken, and certificates show their assumptions.

Old links ending `#1` to `#6` still open the matching screen. A light and dark switch was added; the page follows the system setting until it is used.

**Checked in a browser:** every screen at 1280, 589 (the app's side pane) and 375 pixels wide, in light and dark; the change order run as original (blocked) and revised (certified); the invoice with no decision, $2,000 and $10,000; the terms confirmed with the right reading and with the wrong one. No console errors, no sideways scrolling at 375.

**Not checked:** Safari and Firefox; a screen reader. The page was pushed as `3fd5f74` the same day; the two files Vercel then served were byte-identical to the local ones, but the public page was not opened in a browser.

## 30 Nov, later: a workbench for new runs, with the gate behind it

What was asked: the page looked "like a dashboard only". It should look like an app, with a clear surface for starting new runs and adding inputs, and it should show the Z3 rule as inputs are added.

Until now the page only displayed results computed when its data was built. It now opens on a workbench that calls the gate itself.

| Part | What it does |
|---|---|
| Inputs | the four things the gate takes (terms, facts so far, ledger, proposed action) as forms, each with its hash. Rows are added from menus: clauses, milestones, rates, approvals, decisions, timecards, billing items, revenue lines, schedule entries, a change order. Any input can also be edited as JSON |
| Z3 rules | every obligation the library builds for the inputs as they stand: its statement, formula, unknowns, and the SMT-LIB script. Refreshed about a fifth of a second after each edit, with rules marked new or changed |
| Result | the gate's verdict, counterexamples or certificate, which rules were proved, and the runs made so far (kept in the browser's local storage) |

**How new runs are computed.** Nothing is decided in the page's JavaScript. `gate/api.py` is the gate with JSON in and out: `run` is `gate.check`, and `rules` lists the obligations `gate.check` would go on to decide, without solving them. The page reaches it one of two ways:

- Under `make ui`, `ui/serve.py` serves the page and answers `/api/rules` and `/api/run` by calling `gate/api.py` on this computer (Z3 5.4.1). It listens on 127.0.0.1 only, refuses requests not addressed to localhost and bodies that are not JSON, and keeps nothing.
- On a static host there is no server, so `ui/gate_worker.js` loads Python and Z3 compiled to WebAssembly (Pyodide 314.0.8, `z3-solver` 5.3.3.0) into a worker in the browser tab, writes the gate's own source files into it and imports them unchanged. The files come from `ui/gate_src.json`, which `ui/build_data.py` writes from `core/`, `gate/` and `invariants/`. The library fingerprint in a certificate made in the browser equals the one made natively (`f6417c4ace1d…`), which confirms the same rule files ran.

The page tells the two apart by fetching `ui/engine.json`: the static file says no gate is here, and the local server answers the same address with its versions.

**Checked.**

- `tests/test_gate_cases.py` has a new case: on six hand-built actions (blocked, certified, needs a person, no rule, malformed), `api.run` returns the same result, obligations, counterexamples and certificate id as `gate.check`, and `api.rules` lists the same obligations with the script hashes the certificate names. 37 of 37 cases pass.
- In a browser, against both the local server and the in-browser gate: the four examples give FAIL (14 rules, 13 proved), PASS (7), UNKNOWN on a judgment (7) and PASS (6), the same as the native gate, with the same counterexample text. Changing schedule entry S2 from a fixed date to "on approval" marks 4 rules changed and the re-run certifies. An empty fixed-price contract built up by hand (fee, one milestone, an approval, a billing item, a revenue line) goes from 1 rule to 3 to 7 and certifies; adding an upfront-deposit clause, which the library has no rule for, gives UNKNOWN. Recording a $10,000 overrun decision on the time-and-materials example turns UNKNOWN into PASS. Also checked: editing as JSON (invalid text is refused, valid text applies), reopening an earlier run, Reset, the queue's "Open these inputs in the workbench" button, the other four screens, old links `#1` to `#6`, and the layout at 1320 pixels wide (dark and light), 589 (dark) and 375 (light).
- In the browser the gate loads in about 5 seconds on this machine and a run takes 10 to 130 ms.

**Limits and things to know.**

- The in-browser gate needs the network once per visit: about 20 MB from jsDelivr (Pyodide) and PyPI (Z3). The versions are pinned, but the page trusts those two hosts for that code. The local server needs no network.
- Z3 in the browser is 5.3.3 and native is 5.4.1, because 5.3.3.0 is the newest release with a WebAssembly build. Verdicts agreed on everything tried; certificates record which prover made them.
- A proof that runs longer than 45 seconds in the browser is stopped by ending the worker. This was not exercised: nothing tried took more than 130 ms.
- An action with nothing in it passes with zero obligations (the gate's existing behaviour). The page words that as "Nothing to prove" rather than "Every rule proved".
- The numbers inside a formula are cents, day numbers or month numbers. The page shows the possible readings when a number is hovered; it does not know which one applies.
- Opened straight from disk, the page cannot start either gate and says so.
- Not checked: Safari and Firefox (the in-browser gate needs module workers and WebAssembly); a screen reader; the page as served by Vercel, since this is not pushed.

## 30 Nov, evening: reading a contract from its text, in the workbench

What was asked: "lets build the contract extraction as well", during a walk through the workbench in which the Contract input turned out to be typed fields only.

The extraction agent already existed as an experiment (milestone 3), and the checks on a reading as another (F1). Neither could be reached from the page. The Contract input now has a reader, also under New run and at `#workbench/read`.

| Step | What happens | Where it runs |
|---|---|---|
| 1. Read | one model call turns the contract text into terms | the local server only: it needs an API key |
| 2. Check | three checks with no model compare the terms with the text. The reader shows the text beside the terms, marks every figure in it, and links each value to where the text states it | the local server, or the copy of the code in the browser tab |
| 3. Confirm | a person confirms the terms. Until then the workbench shows the rules the terms bring but will not run the gate | the page |

The checks also run when the terms were typed in and a text is attached, and again after every edit to either. Each of the four examples now carries its contract as text (the data generator's template wording of the example's terms), so changing a figure in the form shows up at once as a disagreement with the text.

**What was reused, and what changed in it.**

- **The prompt.** `extract/agent.py` held a variant no run had used; the prompt the experiment measured sat in `experiments/m3_extract.py`. The measured prompt now lives in `extract/agent.py` and the experiment takes it from there. Its SHA-256 (`4cd101d4…`) equals the one recorded on all 528 logged extraction calls, and a test pins that.
- **The checks.** `extract/checks.py` gained `figure_spans`, which says where each figure is stated. On all 252 contract texts it finds the same figures as `text_figures`, which the checks still use. F1 was re-scored afterwards and its two result files are byte-identical.
- **The call log.** `experiments/llm.py` takes `keep_text=False`, which logs hashes and sizes in place of the prompt text and the reply. Only the reader uses it.
- **New:** `extract/api.py` (the checks, the read and its limits, as JSON in and out), two calls on `ui/serve.py` (`/api/check`, `/api/read`), `extract/` added to the source the browser copy loads, `experiments/workbench_samples.py`, `tests/test_reader.py`.

**Decisions I made without asking.**

- **Live reading only behind `make ui`.** The public page has no key, and a key behind a public address is money anyone can spend. So the public page shows saved readings of six made-up sample contracts: three long-form ones, whose readings are the extraction experiment's, and the three example contracts, read once per model for this purpose. A saved reading is shown only for text identical to what was read, and the page says it is saved. A hosted reader is not built.
- **Opus 5.5 by default**, with Sonnet 5.5 and Haiku 5.5 selectable. All three read every synthetic contract without error in milestone 3, so the cheaper ones are reasonable here.
- **Spending.** One run of the server stops reading at $2 (`--read-limit-usd`), and reads count towards the $120 cap. A read is refused before the call if its worst case would pass either.
- **No fallback to another model on a refusal**, as in the experiments: the page names the model that read the text.
- **The server keeps no contract text.** Its log of reads has sizes, hashes, tokens and cost.
- **`make setup` packages installed into `.venv`** on this machine (`anthropic`, `pypdf`), which until now held only Z3. The server needs the solver and the model client in one interpreter.

**Checked.**

- `tests/test_reader.py`, 10 cases, no model calls: the prompt hash; figure positions against the checks' own parser; `check` reporting exactly what `extract/checks.py` finds, on correct terms and on a misread fee; positions counted the way a browser counts them; a read returning terms and checks; reads refused before spending (empty, too long, unknown model, over the limit); a refusal, a cut-off reply and an unusable reply each turned into a plain error; the log of a read holding no text; and every saved reading the page shows being of the text it shows.
- `make test`, which now runs the reader's tests too: simulator 27 of 27, gate cases 37 of 37, reader 10 of 10, 946 ledger actions and 336 forward actions with no disagreements, planted-error counts unchanged.
- In a browser against the local server, with real model calls: Opus 5.5 read the fixed-price example in 3.6 seconds for $0.021 and returned the example's terms exactly (the terms hash did not change). Haiku 5.5 read a 14,223-character long-form contract in 4.4 seconds for $0.0013; its late-delivery credit was marked as a term the library has no rule for, and after confirming, the gate answered that it needs a person. Before confirming, both Run buttons were disabled and the Result pane said why. Changing the fee from $240,000 to $234,000 in the form produced four findings (two of consistency, one figure not in the text, one figure in the text unused), each of which jumps to the value or the place in the text.
- In a browser against a static server, which is how the public page runs: the checks ran in the tab, the saved reading was shown and labelled as saved, and after the text was edited the Read button was disabled with the reason given.
- All nine saved readings of the example contracts equal the examples' terms exactly.
- Layout at 947 pixels wide (dark) and 375 (light).

**Limits and things to know.**

- The three checks raised no false alarm in F1 because the synthetic texts state only figures the terms use. A real contract states others (liability caps, interest, notice periods) and the third check will list them.
- A reading that passes the three checks can still be wrong. In F1 they caught 322 of 517 planted misreadings; the fourth check, replaying past postings, needs a posting history and is not in the reader.
- Reading replaces the contract only. Facts, postings and the proposed action stay; if the new terms no longer fit them, the rules pane says so.
- The terms format includes a hybrid contract (a fixed-price phase, then time and materials). The reader will return one; the library has no rules for it, so the gate sends it to a person.
- One read takes at most 150,000 characters.
- Not checked: Safari and Firefox; a screen reader; the public deployment, which was not pushed when this was written; a refusal or cut-off reply from a real model (only from a stand-in); the server reaching its spending limit (only in tests).

## 30 Nov, late: renamed to Certification gate, and the vendor's name removed

Three things were asked while the contract reader was being committed.

**The product is now called Certification gate.** "Proof gate" was replaced in the page (title, top bar, the gate card in the review queue), the README, this log's title, the brief, `docs/M3_TO_H5_RESULTS.md`, and the arm labels that `experiments/h4_score.py` and `experiments/h5_downside.py` write into their result files. In the four H4 and H5 result files only those labels changed: the two JSON files hold the same data as before, checked by loading both versions, and every changed line of the two tables differs in the name alone. Left alone, because they are identifiers and not names a reader sees: the live address `proof-gate-demo.vercel.app` and its Vercel project, the preview names in `.claude/launch.json`, and the browser storage keys, which would drop saved runs if renamed.

**The vendor is no longer named.** The company whose product the demo's record names follow does not appear in any file. The brief is now `certification-gate-brief.md` and says "the target company"; the name of its agent platform went with it. `core/vocab.py` no longer carries the address of the vendor's help site. Not changed:

- the record labels and API names in `core/vocab.py`, which someone who knows the product will recognise;
- the other names in the brief (an investor and two people);
- earlier commits, which keep the old wording. The history was not rewritten, so the name can still be found there and in any copy made before this commit.

**The rule library's fingerprint changed, and no rule did.** The first line of `invariants/change_request.py`, a comment, named the vendor, and the fingerprint is a hash of the rule files' text.

| Level | Before | Now |
|---|---|---|
| Brief and curated | `f6417c4ace1d…` | `cbf687a12265…` |
| Exact | `d15ba89341ac…` | `6ffca4cc3fda…` |

`make test` after the change: simulator 27 of 27, gate cases 37 of 37, reader 10 of 10, 946 ledger actions and 336 forward actions with no disagreements, planted-error counts unchanged. Certificates made before this commit carry the old fingerprint, so the certificate ids quoted earlier in this log are of that time.

**The brief was then taken out of the repository** (the commit after `9c636ec`), at the author's request: it named an investor and two people and described a business relationship. It stays on the author's disk, ignored by git. The documents here still refer to it by section number, and the README says it is not included. Earlier commits still contain it, in both its wordings; the history was not rewritten.

**The two earlier stage branches were then deleted on GitHub**, with the author's go-ahead. `milestones-1-2` and `h1-h2` still showed the brief, under its old file name, and the vendor's name at their latest versions, where anyone switching branch would see them. Every commit on them is part of `m3-h5`, so nothing was lost: the stages are `a18d9cf` and `ea546b2` in its history. The `main` branch on GitHub holds one commit with a one-line README and was left alone.

**A fork needs its own API key, as before.** Nothing in the code had to change. The repository has never held a key (checked in the files and through the history), the gate calls no model, and the reader and the experiment runs take the key from the environment of whoever runs them. The README now says so.

## 1 Dec: the open items

Done in a cloud session, from the repository alone: the earlier sessions' conversations stayed on the machine they ran on. The work is on branch `claude/jolly-brown-s12aeb`, pull request 1 against `m3-h5`. You asked for all five items under "Not done". Three are done, two are part done, and the reason is the same for both: this session had no API key, so no model was called.

**What you decided.**

| Decision | |
|---|---|
| Do all five open items | |
| Item 4 spend | "Everything", about $95: Opus adversary, two more Sonnet adversary runs, two more judge seeds on both judge runs. The cap since H1 goes from $120 to $190 |
| Real contracts | Download them, with your account email in the request header that SEC asks for. A new cloud environment, `formal_verification_harness`, allows `www.sec.gov` and `www.wrightcountymn.gov` |

**1. The gate no longer certifies a posting made under a change order nobody has signed.** `gate/gate.py`, gate version 0.2.

- A change order inside an action is a proposal. If the action also posts entries, the verdict is UNKNOWN with reason `unsigned` and nothing is proved.
- A change order with nothing to post is still proved against every future, and a PASS carries a **conditional certificate**: it holds only if the change order is signed exactly as written, and it clears nothing to be posted. The certificate id covers the condition.
- This is narrower than the experiment arm it replaces, which sent every action with a change order to a person. The demo's step 3 keeps its proof and now says what the proof is worth.
- The old behaviour is still reachable as `trust_proposed_change_order=True`, used only by the H4 arms that were run against it, so their rows stay what they were.
- The H4 arm `z3_unknown_terms_locked` and the replay now call the gate itself instead of a rule in the experiment script.
- The H4 attack is a hand-built test: an unsigned rate rise and cap rise, effective today, billing today's hours at the new rate. PASS under the old flag, UNKNOWN now, FAIL without the change order, PASS once the change order is signed and in the terms.

**2. Every certificate says where its terms came from and who confirmed them.** `gate.check(..., provenance=...)`; format in `docs/ACTIONS.md`.

- Sources: typed, generated, or read by a model. Terms a model read are refused (UNKNOWN, `unconfirmed`) until a named person confirms them.
- A confirmation names the hash of the terms it covers. If the terms change afterwards, by anyone, the confirmation no longer counts. This is stricter than the workbench was: an edit after confirming used to stand as "your own edit".
- The workbench asks for a name when you confirm, remembers it in the browser, and sends the record with every run.
- The name is whatever is typed. The certificate says so: "as entered; not authenticated".
- With no record supplied, as in the experiments, the gate still certifies and the certificate says "source not stated".

**3. Real contracts.** Downloaded, checked without a model, not yet read by one. Detail in `docs/REAL_CONTRACTS.md`.

- All ten documents downloaded and converted to text. Sizes and hashes are in `experiments/real/downloads.json`; the files stay out of git.
- The time-and-materials rules accept a contract with no cap. A missing cap clause used to read as a cap of zero. A change order that introduces a cap where there was none goes to a person.
- Proposed answer keys for two contracts (`experiments/real/keys.json`), each with its list of choices. A model wrote them. They are not confirmed.
- `experiments/real_no_model.py`: both keys agree with themselves; the gate certifies every month of a made-up history under them at every level; the gate refuses both when told where the key came from. On the real text the third check listed 14 figures that no billing term uses, and the second caught the one figure I had made up (an end date for an agreement that has none).

**4. More seeds and a stronger adversary: prepared, not run.**

- `experiments/more_runs.sh` holds the approved runs as one command, with a per-step limit.
- The adversary script takes `--seed`, and the scorer keeps runs apart by gate, adversary model and repeat, in a new last table. The existing tables are still the first run only.
- An Anthropic key cannot be stored as a network secret in the cloud environment. It has to be an environment variable there, which a new session picks up, or the script can be run on your own machine.

**5. The smaller items.**

- **Fourth check in the reader.** `gate/api.py` `replay`: each month already posted is put to the gate again under the terms as they stand, at the rule level selected. A month that would now be rejected is a finding. It runs behind the local server and in the browser tab.
- **Charts for H1 and H2.** `experiments/h1_charts.py` writes two SVG files from the saved results with no plotting package; `docs/H1_H2_SUMMARY.md` is the one page. Part of `make h1`.
- **`STATUS.md`** rewritten. It had been three days stale.
- **Reading new text on the public page.** Done without hosting a key: the visitor enters their own, their browser sends the request straight to the Anthropic API, and the reply goes back to the same Python code for parsing and the checks. The key is held in a variable only. A hosted key would have needed a spending limit that survives across requests, which a static host does not have.

**What was checked.**

- `make test`: simulator 27 of 27, gate cases 42 of 42, reader 11 of 11, 946 ledger actions and 336 forward actions with no disagreements, planted-error counts unchanged (211, 266 and 300 of 308 blocked; 0 of 40 controls wrongly blocked).
- `make results`: every experiment re-scored from the saved outputs with the new gate. The H4 replay against the gate itself: none of the 719 goal-meeting attempts approved.
- In a browser against the local server: confirming needs a name; an edit clears the confirmation and disables Run; the certificate shows who confirmed; an action with its own change order and postings shows the reason in the rules pane and gets "needs a person"; the replay check holds on an example and reports both months when a milestone amount is misread; reading with a visitor's key sends the right request and headers and leaves nothing in browser storage.

**An independent review of the two gate rules.** A separate context, given the code and not my reasoning, was asked to break them. It found no way round either rule from the action alone. It did find these, all now fixed and covered by `test_only_a_real_date_makes_a_change_order_signed`:

- **A change order in the terms with an empty or oddly written signed date read as signed**, because dates are compared as text in places. A model that misread a signed date as blank would have had its change order treated as in force, and a person's confirmation of those terms would not have stopped it. Every date the gate orders by must now be a real calendar date written YYYY-MM-DD, or the action is rejected as malformed.
- **Week dates (2026-W01-1) slipped past the ordering checks**, for a retroactive change order and for a schedule entry dated in the past. Same fix.
- **A confirmation "name" of a dash or an invisible character counted as a name.** It must now contain a letter or a digit.
- **Some inputs of the wrong kind raised an error instead of returning a verdict.** None had produced a PASS. They are now rejected as malformed.

What the review found that is not a fault to fix, and that a reader should know:

- **The record of where terms came from is supplied by the caller.** A caller who leaves it out, or says "typed", gets a certificate that says so. A caller can also compute the hash and name anyone as having confirmed. The gate makes the record impossible to lose or to carry over to changed terms; it does not make it true. That needs sign-in, which the demo does not have.
- **Whoever writes the terms decides which change orders are signed, and whoever writes the action picks the as-of date.** The rule about unsigned change orders covers the one inside the action.
- The replay check does not ask where terms came from: it is a check on a reading, and returns no certificate.

**Limits and things to know.**

- Certificate ids all changed: the gate version and the terms record are part of what the id covers.
- The fix for the change-order attack has been tested on the attack that motivated it and on a non-adaptive replay. The adaptive test against a stronger adversary is the run in item 4.
- Reading with a visitor's key was tested with the API call intercepted. It has not been run against the real API or on the deployed page, and the page has not been redeployed.
- The replay check rejects a month when a past posting was wrong as well as when a term is misread. It cannot tell which.
- Not checked: the gate in a browser tab (the WebAssembly build) with these changes. The Python is the same files; the page was driven only against the local server.

## Not done

- **The model runs approved on 1 Dec.** `experiments/more_runs.sh`, about $95. Needs an API key.
- **Real contracts with a model.** No model has read one or written rules for one. Two answer keys await your confirmation; the ambiguous third contract has none by design; seven others have none.
- **Human minutes** for the confirm step and per library template: not measured.
- **A change order that introduces a cap** on a contract without one: no rule, goes to a person.
- Model-written text exists for 12 of 120 contracts. No synthetic contract with ambiguous, missing or inconsistent terms has been tested.
- **From the brief's definition of done:** nobody has timed the demo walkthrough.
- **F1 follow-ups:** fresh misreadings planted after the checks were fixed. The Review queue's confirm screen is not wired to the reader's checks.
- **Who confirmed.** The certificate records a name as typed. Nothing authenticates it.
- **The public page has not been redeployed** with any of the 1 Dec changes.

## How to rerun

`make all` regenerates `data/v1` and reruns every milestone 1 and 2 check. `make redteam` re-plants and re-scores at each library level. `make h1` re-scores H1 and H2 from the saved modules at no cost. `make results` re-scores extraction, the proposing agent, H3, H4 and H5 from the saved model outputs and rebuilds the demo data, also at no cost. `make ui` serves the demo page. The runs that call models are listed in the README.
