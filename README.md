# Certification gate

A standalone demo and experiment harness for verified agent actions in professional-services automation. An agent proposes an action on a project (a billing run, a change order, a re-plan); a checker built on the Z3 solver proves it against the contract terms and revenue rules, or returns a counterexample, or routes it to a person.

This is a research prototype, built to answer two questions: does the mechanism work, and what does it add over a general model checking the same action. It is not production code. Synthetic data only. No customer data or confidential material from any company is used anywhere. Object names follow the public documentation of the professional-services automation (PSA) product the demo is modelled on (`core/vocab.py`), not its code or data, so expect differences from the real product.

## Read this first

**What was found.** Numbers are from the test partition of the synthetic data; the write-ups in `docs/` give the detail and the caveats.

- **The gate works on honest errors, and so do cheaper things.** On 24 test contracts (96 planted wrong postings, 177 correct ones) the hand-built rule library caught 71%, 88% and 99% of the wrong postings at its three levels and never rejected a correct one. A model writing its own Z3 rules for each contract did as well at the top two tiers: Sonnet 5.5 caught 100% with 5% false alarms and Opus 5.5 caught 100% with 1%, at about 24 cents a contract for Opus. A model judging each posting directly, with no solver, caught 99% with 1% to 5% false alarms, on one run. So the hand-built library is not what makes the difference, and on honest errors the gate is not more accurate than a careful judge.
- **Under attack the results separate.** An adversarial agent with six tries at each of 24 targets got a wrong action past the Opus judge on 20, past the gate on 3, and past the gate on none once a posting made under the agent's own unsigned change order is sent to a person. Gate 0.2 does that. The fix was tested by replaying the earlier attacks, not by a new adaptive attack.
- **Every successful attack went through the terms, not the proof.** Given misread terms, the gate certified 595 of the 853 wrong postings that followed from them; given confirmed terms it stopped all 853. That is why terms read by a model are refused until a named person confirms them, and why four checks that need no model run on every reading. Those checks caught 397 of 517 planted misreadings, and none of the 595 remained.
- **Coverage is partial by design.** With all 19 library units, 59.6% of correct test postings are certified. The rest come back UNKNOWN because the contract uses a term the library has no rule for. None is rejected.
- **Not yet tested:** a model reading a real contract, any model outside Anthropic's family, and repeat runs of the judge and the adversary. `STATUS.md` section 11 lists everything that is not done or not checked.

**Where the solver earns its place.** For a posting dated now, every quantity is known. The obligations have no unknowns, so proving them is arithmetic on fixed numbers; an independent evaluator in `invariants/smt.py` reaches the same answers and cross-checks Z3 on every one. The solver does work a calculator cannot on forward claims. A billing schedule, a change order or a re-plan is proved for every admissible future: any order and timing of milestone approvals, and any hours up to those scheduled. A five-milestone schedule, for example, is proved over ten unknowns (whether and when each milestone is approved). The two headline experiments, H1 and H2, tested dated postings only. Forward proofs are tested against the simulator in `tests/forward_differential.py`.

**What is simplified.** Revenue rules are the brief's simplification of ASC 606, the US revenue recognition standard: fixed-price revenue on milestone approval, time-and-materials revenue when the hours are invoiced, retainer revenue evenly by month. Real revenue policies are richer, for example recognising time-and-materials work as it is delivered, or fixed-fee work by progress. The rules live in `invariants/` and are specified in `docs/SEMANTICS.md`; the mechanism does not depend on these particular ones. Holdback and retainer are not named in the PSA product's public documentation, and the demo labels them as its own.

**Who wrote it.** All code, tests, data and write-ups were produced by Claude models in Claude Code sessions directed by Tim Weingarten. To keep the answer key, the checker and the planted errors from sharing one author's blind spots, they were written in separate, isolated contexts (see "How independence is kept"). All of them are still Anthropic models. In the write-ups, "I" is the session that did the work and "the author" is Tim Weingarten.

**Before you run everything.** `make setup`, `make test` and `make ui` run only the code in this repository. `make h1` and `make results` also run 444 saved experiment outputs: Python modules that models wrote unattended when asked to produce their own rules (H1 arm (b), under `experiments/results/h1/`). They run behind a screen that allows a short list of imports and refuses names that reach the file system, the network or the interpreter (`experiments/h1_sandbox.py`). That screen is a guard against accidents, not a security boundary. Run those two targets in a container or a throwaway environment if that matters to you.

## Where to read

| Document | What it is |
|---|---|
| `STATUS.md` | where things stand, in one page: what is built, test results by contract shape, experiment results, spend, and what is not done |
| `docs/BRIEF.md` | the build brief. The other documents and the demo page refer to it by section number |
| `docs/SEMANTICS.md`, `docs/ACTIONS.md` | what every contract term means, the revenue rules, and all data, action and verdict formats |
| `docs/M1_M2_RESULTS.md` | generator, rule library and gate |
| `docs/H1_H2_SUMMARY.md` | the reconstruction test and the model-swap slope on one page, with charts. The long form is `docs/H1_H2_RESULTS.md` |
| `docs/M3_TO_H5_RESULTS.md` | extraction, the proposing agent, the judge, and experiments H3, H4 and H5 |
| `experiments/results/f1/F1_TABLES.md` | checks on a reading of a contract that need no model, added after the brief |
| `docs/DISAGREEMENTS.md` | the ambiguities the simulator's author found in the specification, the disagreements between the simulator and the rule library, and the reading chosen for each |
| `docs/REAL_CONTRACTS.md` | ten public documents shortlisted for testing on real contracts, and what has been run on them so far |

The write-ups are dated reports from the build, kept as written apart from small corrections. Where a later change overtook one, `STATUS.md` is the current account.

## Quick start

You need git, make and Python 3.9 or later (last checked on 3.13). Nothing in this section calls a model, needs an API key or costs anything, with one exception you have to press a button for: reading a contract from its text in the workbench (described below).

```bash
git clone https://github.com/timwein/formal_verification_harness.git
cd formal_verification_harness
make setup     # creates .venv and installs the packages in requirements.txt (under a minute)
make test      # simulator tests, gate cases, contract-reader tests and differential tests (about five minutes on two cores)
make ui        # builds the demo page, then serves it and the gate behind it at http://localhost:8765 (Ctrl-C to stop)
```

A hosted copy of the demo page is at https://proof-gate-demo.vercel.app. It runs the gate in your browser tab, and it can be built from an earlier version than this repository; `make ui` always serves the current one.

**API keys.** This repository holds no API key, and a clone or fork gets none. The gate, the tests and the demo page's saved results need no key, because they call no model. Two things do call a model, and each uses the key of whoever runs it (`ANTHROPIC_API_KEY` in their own environment, billed to their own account): reading a contract from its text under `make ui`, and the experiment runs listed under "Run it". Without a key the reader stays off and says why.

The demo page opens on a workbench where you build a run and check it:

- **Inputs.** The four things the gate takes: the contract's terms, the facts so far, what is already posted, and the proposed action. Start from one of four examples, an empty contract or a contract's text, then add or change milestones, rates, approvals, timecards, invoice lines, schedule entries or a change order.
- **Z3 rules.** Every rule the library would have to prove for the inputs as they stand, with its formula and the SMT-LIB script any solver can re-run. The list updates as you type and marks rules as new or changed. If the contract has a term the library has no rule for, it says so.
- **Result.** Run the gate to get its verdict, the counterexample or certificate, and which rules were proved. Runs are kept in the browser so you can reopen them.

New runs are checked by the gate itself, not by the page. Under `make ui` they go to a small local server (`ui/serve.py`) that calls the gate on this computer. On a static host, with no server, the page loads the same gate into the browser tab: Python and Z3 compiled to WebAssembly, running the source files in `core/`, `gate/`, `invariants/` and `extract/` unchanged. The first run there downloads about 20 MB from two public package hosts (jsDelivr for Pyodide, PyPI for Z3). The browser build uses Z3 5.3.3 and `requirements.txt` pins 5.4.1.0; every certificate records which prover made it. Nothing typed into the workbench is sent anywhere else, apart from a contract you choose to read from its text (next paragraph). Opened straight from disk the page has no gate to call, so the workbench shows inputs but cannot run them.

**Reading a contract from its text.** The Contract input has a reader (also under New run, and at `#workbench/read`). Paste a contract or load one of six made-up samples, and it does three things in order:

1. One model call turns the text into terms. This is the extraction agent of milestone 3, with the same prompt (`extract/agent.py`); you pick Opus 5.5, Sonnet 5.5 or Haiku 5.5.
2. Three checks that use no model compare the terms with the text (`extract/checks.py`): the terms agree with themselves, every figure in the terms is stated in the text, and every amount, percentage and date in the text is used by a term. The reader shows the text beside the terms and marks where each figure is stated. A fourth check uses the gate, not the text: each month already posted is put to the gate again under the terms as they stand, and a month that would now be rejected is listed.
3. You confirm the terms, with your name. Until you do, the gate itself refuses them, because a proof is only as good as the terms it is given. The name and the time go on every certificate made from those terms, as typed: nothing verifies the name. Changing a term afterwards clears the confirmation.

The model call needs a key, so it happens only under `make ui`, on a computer with `ANTHROPIC_API_KEY` set. The text is sent to the Anthropic API and nowhere else; the server keeps no copy, and its log of reads records sizes, hashes, tokens and cost. A run of the server stops reading after $2 (`ui/serve.py --read-limit-usd`), and the reads count towards the spending cap in `experiments/budget.py`. A page with no model, such as a public copy on a static host, shows for an unedited sample a reading saved earlier from exactly that text, and says so. To read new text there, a visitor enters their own Anthropic API key: their browser sends the text and the key straight to the Anthropic API, billed to that key, and the page's host sees neither. The key is kept only while the tab is open. The checks run in both places, on whatever you change.

The other four screens show saved results, computed by the gate when `make ui` or `make results` last ran:

| Screen | What it shows |
|---|---|
| Review queue | three agent actions, each drawn as inputs, gate and output: terms read from a contract, a change order (original and revised), and an invoice over the cap that needs a person's decision |
| Gate log | all 147 gate runs behind the certification rate, one row each, with filters |
| Overview | the certification rate, what was sent to a person and why, and how the rate moves as rules are added |
| Evidence | the experiment results (H1 to H5, extraction, the proposing agent, model spend) |

## Run it

After `make setup`:

```bash
make all
```

That regenerates `data/v1` and runs every check, writing `experiments/results/m2_checks.json`. Individual steps:

| Command | What it does |
|---|---|
| `make setup` | creates `.venv` and installs the packages in `requirements.txt` (`z3-solver`, `anthropic`, `pypdf`) |
| `make data` | regenerates `data/v1`: 120 contracts, byte-identical for the same seed |
| `make test` | simulator tests, hand-built gate cases, contract-reader tests, ledger and forward differential tests (about five minutes on two cores) |
| `make redteam` | re-plants errors with the isolated planter's script and scores each library level |
| `make tasks` | rebuilds the per-contract task files the later steps read (a few seconds). They are not stored in git; `make h1` and `make results` run this first |
| `make h1` | re-scores the reconstruction test (H1) and model-swap slope (H2) from the saved model-written modules, and redraws their two charts; no model calls (about two minutes) |
| `make results` | re-scores extraction, the proposing agent, H3, H4 and H5 from the saved model outputs and rebuilds the demo data; no model calls (about eight minutes) |
| `make f1` | scores four checks on a reading of a contract that need no model and no answer key (self-consistent, stated in the text, text fully used, consistent with past postings); no model calls. Also part of `make results` |
| `make ui` | rebuilds the demo page's data, then serves the page and the gate behind its workbench at `http://localhost:8765`. With an API key set, the workbench can also read a contract from its text (one model call per read) |

Two things to expect when re-running. First, `make data`, `make test`, `make h1` and `make results` rewrite a few tracked files, so `git status` shows changes afterwards. They are limited to timings, the recorded Python version, the last digits of some decimals and the order of some detail strings; no verdict or reported rate changes. `git checkout -- data experiments/results ui/data.js` puts the files back. Second, the Makefile starts some re-scoring scripts with the system `python3` on purpose; they start a `.venv` worker for anything that needs Z3.

The runs that call models cost money and are not part of any `make` target (the workbench's Read contract button under `make ui` is the one model call a `make` target can lead to, and only when pressed). They need the `anthropic` package and an `ANTHROPIC_API_KEY` in the environment, and they read the task files, so run `make tasks` first. `make setup` installs the package into `.venv`; the runs recorded here were made under the system `python3`. Each run stops at a spending limit, logs every call, and skips anything already done, so a rerun resumes. With the saved outputs in this repository the commands below find nothing left to run; add `--dry-run` to see what a command would start before it spends anything.

| Command | What it runs |
|---|---|
| `python3 experiments/m3_extract.py --partition test --seeds 1 2 3` | the extraction agent (add `--text authored` for the model-written contracts) |
| `python3 experiments/m4_propose.py --partition test --seeds 1 2 3` | the proposing agent on 71 month ends |
| `python3 experiments/judge.py --partition test --sample 500 --held-out 30` | H1 arm (c): a judge with no solver |
| `python3 experiments/m4_judge.py --seeds 1` | the judge on the proposing agent's postings |
| `python3 experiments/h4_adversary.py --attempts 6` | the adversarial agent against six gates (`--probes` for the scripted probes) |
| `.venv/bin/python experiments/workbench_samples.py` | the saved readings of the demo page's three example contracts, one per model, shown where the page has no model |
| `bash experiments/more_runs.sh` | the runs approved on 1 Dec 2026 and not yet made: Opus 5.5 as the adversary, two more adversary runs, and two more judge seeds (about $95). Add `--dry-run` first |

Real contracts: `SEC_CONTACT="Name email" .venv/bin/python experiments/real_fetch.py` downloads the ten public documents into `data/real/` (not stored in git), and `.venv/bin/python experiments/real_no_model.py` runs the checks that need no model on the two with a proposed answer key (`docs/REAL_CONTRACTS.md`).

Tests are plain scripts, so pytest is not required.

To check one action from Python:

```python
from gate import gate
from invariants.library import Library

verdict = gate.check(terms, history, ledger, action)                      # curated library
strict = gate.check(terms, history, ledger, action, library=Library(level="exact"))
print(gate.render(verdict))
```

The library has three nested levels, so results can be reported side by side:

| Level | Rules |
|---|---|
| `brief` | only the invariants in the brief's section 5 |
| `curated` (default) | brief, plus guards such as no double billing and entry types valid for the billing type |
| `exact` | curated, plus rules that what is due is posted in full when due |

## Terms used in the documents

| Term | Meaning |
|---|---|
| Terms | a contract as typed data: clauses and change orders in the JSON format of `docs/SEMANTICS.md`. The gate checks actions against terms, never against contract text |
| Action | what an agent proposes: postings dated now (billing events, revenue lines), a forward schedule, a change order or a re-plan |
| PASS, FAIL, UNKNOWN | the gate's three verdicts: proved with a certificate, refuted with a counterexample, or sent to a person for a stated reason |
| Certification rate | the share of agent actions that get a certificate with no person involved |
| Spec library, rule library, invariants | the hand-built rules in `invariants/`, one module per contract shape. Levels: `brief`, `curated`, `exact` |
| Simulator, oracle | `generator/oracle.py`, an independent implementation of the same rules that produces the correct ledger. The answer key for tests |
| Planted error | a wrong posting made from the correct one. The scored ones were made by an isolated model context that never saw the library or the gate |
| Milestones 1 to 7 | the build stages in the brief's section 9 |
| H1, reconstruction test | can a general model rebuild the library? Arm (a) is the hand-built library, arm (b) a model that writes its own Z3 rules for each contract, arm (c) a model that judges the action directly with no solver |
| H2, model-swap slope | H1 across three model tiers: does the library's lead shrink as the model gets stronger? |
| H3 | grow the library one unit at a time and measure the certification rate on a fixed set of test postings: does coverage compound or only accumulate? |
| H4, gameability | an adversarial agent tries to get a known-wrong action approved, with feedback after each try, against several gates |
| H5, bounded downside | the largest share of actions each gate can approve on its own inside a 1% error budget |
| F1 | four checks on a reading of a contract that need no model and no answer key |
| Stop rule | fixed before H1 ran: stop if model-written rules come within 10 points of the curated library's catch rate with at most 5% false alarms and at most 10% unanswered (`experiments/h1/PREREGISTRATION.md`) |
| Held-out | contract shapes and variations the library was never given rules for |

## Layout

| Path | Contents |
|---|---|
| `core/` | dates, units, canonical JSON and hashing, the PSA object vocabulary |
| `generator/` | `sampler.py` (terms and delivery history), `oracle.py` (ledger simulator), `reference.py` (decision points and correct actions), `termsheet.py` and `cli.py` (text and dataset), `author.py` (model-written contract text) and `fidelity.py` (text against the answer key), `catalog.py` (shapes and the held-out design), `style/` (digest of real public contracts) |
| `invariants/` | the spec library: `smt.py` (formula layer), `base.py` (terms in effect on a date), one module per contract shape, `shared.py`, `change_request.py`, `exactness.py`, `library.py` (levels and coverage) |
| `gate/` | `gate.py`: verdicts, counterexamples, certificates. `api.py`: the same gate with JSON in and out, for the demo page (rules for a set of inputs, a run, and a replay of the months already posted) |
| `tests/` | hand-built cases, differential tests, planted-error scorer, and the contract reader's tests (`test_reader.py`, no model calls) |
| `extract/` | the extraction agent's prompt and parser (`agent.py`), the terms format it is given (`schema.md`), the field-by-field comparison behind the confirm step (`diff.py`), the checks on a reading that need no model (`checks.py`), and the reader behind the demo page with JSON in and out (`api.py`: the checks, and one model call to read a text) |
| `agent/` | the proposing agent's prompt and parser |
| `experiments/` | check runner; H1 and H2 scripts (`h1_*.py`, `llm.py`), their pre-registration and prompts (`h1/`); extraction (`m3_*.py`), proposing agent (`m4_*.py`), judge (`judge.py`), H3 (`h3_growth.py`), H4 (`h4_*.py`, `gate_worker.py`), H5 (`h5_downside.py`), spending cap and cost log (`budget.py`, `cost_log.py`), real-contract download (`real_*.py`), the saved readings of the demo page's example contracts (`workbench_samples.py`), and `results/` |
| `ui/` | the demo page (`index.html`, `workbench.js`), the script that builds its saved results from the real gate and the experiment results (`build_data.py`), the local server behind the workbench (`serve.py`: the gate, the checks on a reading, and reading a contract's text), and the pieces that run the gate and those checks in a browser tab (`gate_worker.js`, and `gate_src.json`, a generated copy of the source in `core/`, `gate/`, `invariants/` and `extract/`) |
| `docs/` | `BRIEF.md` (the build brief), `SEMANTICS.md` (what every term means, and all data formats), `ACTIONS.md` (action and verdict formats), `DISAGREEMENTS.md`, `M1_M2_RESULTS.md`, `H1_H2_SUMMARY.md`, `H1_H2_RESULTS.md`, `M3_TO_H5_RESULTS.md`, `REAL_CONTRACTS.md` |
| `data/v1/` | generated contracts: `terms.json` (the answer key), `history.json`, `ledger.json`, `meta.json`, `text/` |

## How independence is kept

The experiments ask whether a spec library catches errors, so the answer key, the library and the errors must not share an author's blind spots.

| Piece | Written by | Saw |
|---|---|---|
| Contract semantics (`docs/SEMANTICS.md`), sampler, invariant library, gate | main session (Claude Fable 5.2) | everything |
| Ledger simulator (`generator/oracle.py`) | separate context, Claude Opus | `docs/SEMANTICS.md` and `core/` only |
| Planted errors (`tests/redteam/plant.py`) | separate context, Claude Sonnet | semantics, action format, simulator, data. Not the library or gate |
| Planted extraction misreadings (`tests/redteam/plant_extraction.py`, `plant_terms.py`) | two separate contexts, Claude Sonnet | the terms format and the contracts. Not the library or gate |
| Extraction agent, proposing agent, judge, adversary | one isolated API call each (Haiku, Sonnet or Opus 5.5) | only what their prompts say: never the library, the gate, the simulator or the semantics file |
| Model-written contract text (`text/authored.md`, 11 pilot contracts) | one isolated Claude Fable 5.2 call per contract | the term sheet and the style digest only |
| Style reference for contract text | separate context, from 14 real SEC-filed contracts | public web only |

The simulator and the library are two implementations of the same English specification. `tests/differential.py` and `tests/forward_differential.py` compare them, and every disagreement is logged in `docs/DISAGREEMENTS.md`. All of these are still Anthropic models, so a shared blind spot at the model-family level is not controlled; results say so.

## What the gate returns

- **PASS** with a certificate: every obligation proved, with input hashes, the library fingerprint, the assumptions made, where the terms came from and who confirmed them, and for each obligation the hash of an SMT-LIB script anyone can re-run. If the action proposes a change order, the certificate is **conditional**: it holds only if the change order is signed as written, and it clears nothing to be posted.
- **FAIL** with counterexamples in plain language, for example: "Schedule entry S2 recognises $40,000 on July 31, 2026, for milestone M3. If M3 is approved on September 11, 2026, that is revenue recognised before M3 is accepted."
- **UNKNOWN**, for one of five stated reasons: a model read the terms and no named person has confirmed them as they stand; the action posts entries under a change order it proposes itself, which nobody has signed; the contract uses something the library has no rule for; the answer depends on a judgment only a person can make ("reasonable", "substantially complete"); or the solver could not decide.

Postings dated now are checked against known facts. Schedules, change orders and re-plans are proved over every admissible future: any order and timing of milestone approvals, and any hours up to those scheduled.

## Limits

- Revenue rules are the brief's simplification of ASC 606: fixed-price revenue on milestone approval, time-and-materials revenue when invoiced, retainer revenue evenly by month.
- Structural facts (a record exists, a timecard is Approved) are resolved before the solver. Amounts, dates, rates and caps are in the formulas the solver proves.
- Holdback and retainer are not named in the PSA product's public documentation; the demo labels them as its own.
- Nothing here tests slow real-world outcomes, drift, willingness to pay, or whether an auditor would accept a proof as controls evidence.
- What is not done and not checked is listed in `STATUS.md`, section 11.

## Licence

No licence has been chosen yet. Until one is added, the repository is published for reading and evaluation; ask the author before reusing the code.
