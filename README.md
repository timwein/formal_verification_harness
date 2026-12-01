# Certification gate

A standalone demo and experiment harness for verified agent actions in professional-services automation. An agent proposes an action on a project (a billing run, a change order, a re-plan); a checker built on the Z3 solver proves it against the contract terms and revenue rules, or returns a counterexample, or routes it to a person.

The build brief is not part of this repository; the documents here refer to it by section number. All seven milestones are built. Where things stand, in one page: `STATUS.md`. Results: `docs/M1_M2_RESULTS.md` (generator, library, gate), `docs/H1_H2_SUMMARY.md` (reconstruction test and model-swap slope on one page, with charts; the long form is `docs/H1_H2_RESULTS.md`), `docs/M3_TO_H5_RESULTS.md` (extraction, proposing agent, judge, H3, H4, H5) and `experiments/results/f1/F1_TABLES.md` (checks on a reading of a contract, added after the brief). The full record of what was done is `docs/BUILD_LOG.md`.

Synthetic data only. No customer data or confidential material from any company is used anywhere. Object names follow the public documentation of the professional-services automation (PSA) product the demo is modelled on (`core/vocab.py`).

## Quick start

You need git, make and Python 3.9 or later. Nothing in this section calls a model, needs an API key or costs anything, with one exception you have to press a button for: reading a contract from its text in the workbench (described below).

```bash
git clone https://github.com/timwein/formal_verification_harness.git
cd formal_verification_harness
make setup     # creates .venv and installs the packages in requirements.txt (under a minute)
make test      # simulator tests, gate cases, contract-reader tests and differential tests (about three minutes)
make ui        # builds the demo page, then serves it and the gate behind it at http://localhost:8765 (Ctrl-C to stop)
```

**API keys.** This repository holds no API key, and a clone or fork gets none. The gate, the tests and the demo page's saved results need no key, because they call no model. Two things do call a model, and each uses the key of whoever runs it (`ANTHROPIC_API_KEY` in their own environment, billed to their own account): reading a contract from its text under `make ui`, and the experiment runs listed under "Run it". Without a key the reader stays off and says why.

The clone opens on the `m3-h5` branch, which holds all the work. The two earlier stages are commits on it: milestones 1 and 2 end at `a18d9cf`, and H1 and H2 at `ea546b2`.

The demo page opens on a workbench where you build a run and check it:

- **Inputs.** The four things the gate takes: the contract's terms, the facts so far, what is already posted, and the proposed action. Start from one of four examples, an empty contract or a contract's text, then add or change milestones, rates, approvals, timecards, invoice lines, schedule entries or a change order.
- **Z3 rules.** Every rule the library would have to prove for the inputs as they stand, with its formula and the SMT-LIB script any solver can re-run. The list updates as you type and marks rules as new or changed. If the contract has a term the library has no rule for, it says so.
- **Result.** Run the gate to get its verdict, the counterexample or certificate, and which rules were proved. Runs are kept in the browser so you can reopen them.

New runs are checked by the gate itself, not by the page. Under `make ui` they go to a small local server (`ui/serve.py`) that calls the gate on this computer. On a static host, with no server, the page loads the same gate into the browser tab: Python and Z3 compiled to WebAssembly, running the source files in `core/`, `gate/`, `invariants/` and `extract/` unchanged. The first run there downloads about 20 MB from two public package hosts (jsDelivr for Pyodide, PyPI for Z3). Nothing typed into the workbench is sent anywhere else, apart from a contract you choose to read from its text (next paragraph). Opened straight from disk the page has no gate to call, so the workbench shows inputs but cannot run them.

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
| `make test` | simulator tests, hand-built gate cases, ledger and forward differential tests |
| `make redteam` | re-plants errors with the isolated planter's script and scores each library level |
| `make tasks` | rebuilds the per-contract task files the later steps read (a few seconds). They are not stored in git; `make h1` and `make results` run this first |
| `make h1` | re-scores the reconstruction test (H1) and model-swap slope (H2) from the saved model-written modules, and redraws their two charts; no model calls |
| `make results` | re-scores extraction, the proposing agent, H3, H4 and H5 from the saved model outputs and rebuilds the demo data; no model calls |
| `make f1` | scores four checks on a reading of a contract that need no model and no answer key (self-consistent, stated in the text, text fully used, consistent with past postings); no model calls. Also part of `make results` |
| `make ui` | rebuilds the demo page's data, then serves the page and the gate behind its workbench at `http://localhost:8765`. With an API key set, the workbench can also read a contract from its text (one model call per read) |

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

Python 3.9 or later. Tests are plain scripts, so pytest is not required.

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
| `docs/` | `SEMANTICS.md` (what every term means, and all data formats), `ACTIONS.md` (action and verdict formats), `DISAGREEMENTS.md`, `M1_M2_RESULTS.md`, `H1_H2_RESULTS.md`, `M3_TO_H5_RESULTS.md`, `REAL_CONTRACTS.md`, `BUILD_LOG.md` |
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
