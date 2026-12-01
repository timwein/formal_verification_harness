# STATUS: Certification gate

As of 1 Dec 2026. Everything is on the `m3-h5` branch; the work of 1 Dec is on `claude/jolly-brown-s12aeb` (pull request 1 against `m3-h5`). The full record is `docs/BUILD_LOG.md`. This file is the short version.

## Where things stand

| Brief milestone | Status |
|---|---|
| 1. Generator, four shapes, ground truth, held-out split | Done |
| 2. Invariant library and gate with counterexamples | Done |
| 3. Extraction agent and confirm step | Done. The workbench reads a contract from its text and a named person confirms the terms |
| 4. Proposing agent and error planting | Done: 71 month ends, three seeds; errors planted at both layers |
| 5. H1 and H2 | Done, all three arms. Charts and a one-page summary: `docs/H1_H2_SUMMARY.md` |
| 6. H3, H4, H5 | Done. H4 used one adversary model, one run per target |
| 7. Demo UI | Done: workbench, review queue, gate log, overview, evidence |
| Real contracts | Ten downloaded on 1 Dec. Two have proposed answer keys and a no-model run. No model has read one yet |

## What changed on 1 Dec

| Change | Where |
|---|---|
| **A posting under a change order the action itself proposes goes to a person.** Before, the gate treated the proposal as in force, and an adversary used that to get three wrong postings certified. A change order with nothing to post still gets a proof, as a conditional certificate that clears nothing to be posted. Gate version 0.2 | `gate/gate.py`, `docs/ACTIONS.md` |
| **Every certificate says where its terms came from and who confirmed them.** Terms a model read are refused until a named person confirms exactly those terms; editing them clears the confirmation. The name is recorded as typed and is not verified | `gate/gate.py`, `ui/workbench.js` |
| **Time-and-materials contracts need not have a cap.** The first real contract has none | `invariants/` |
| **A fourth check on a reading, in the workbench:** each month already posted is put to the gate again under the terms as they stand | `gate/api.py` (`replay`) |
| **The public page can read new text with the visitor's own API key.** The browser calls the Anthropic API directly; no key is hosted | `extract/api.py` (`request`, `parsed`), `ui/workbench.js` |
| **Charts and a one-page summary for H1 and H2** | `experiments/h1_charts.py`, `docs/charts/` |
| **Real contracts downloaded; no-model checks run on two** | `experiments/real_no_model.py`, `experiments/results/real/` |

## Checks, as last run on 1 Dec

| Check | Result |
|---|---|
| Simulator's own tests | 27 of 27 |
| Hand-built gate cases | 42 of 42 test functions (Z3 5.4.1) |
| Independent review of the two new gate rules | no way round either from the action alone; one hole through the terms (a change order with a blank or oddly written signed date read as signed) and three smaller faults, all fixed |
| Contract reader | 11 of 11 |
| Correct postings from the simulator through the gate | 946 actions at each of three levels, 0 disagreements |
| Forward proofs against the simulator | 336 actions at two levels, 0 disagreements |
| Planted wrong postings blocked (of 308): brief / curated / exact | 211 / 266 / 300, with 0 of 40 controls wrongly blocked |
| Workbench in a browser, against the local server | confirm by name; an edit clears the confirmation; an unsigned change order with postings goes to a person; the replay check; reading with a visitor's key (the API call was intercepted, not real) |

## Results in one screen

- **H1, H2.** On in-library contracts, rules written by Opus 5.5 caught 100% of planted errors with 1% false alarms and Sonnet 5.5's caught 100% with 5%, against the curated library's 88% and 0%. The library's lead in right decisions is +30 points over Haiku, −1 against Sonnet and −4 against Opus. On held-out contracts the library answers UNKNOWN and the models wrongly reject about a quarter of correct postings.
- **Extraction.** 519 readings by three model tiers, no misread values. The three text checks caught 322 of 517 planted misreadings with no false alarm on 660 correct readings.
- **H4.** Every success against the certification gate attacked the terms, not the proof: 3 of 24 targets, all through the agent's own change order. With such postings sent to a person: 0 of 24. That policy is now the gate itself.
- **Real contracts, no model.** Both proposed keys agree with themselves; the gate certifies every simulated month under them (3 of 3 and 5 of 5 at each level); and it refuses both when told a model wrote the key and nobody confirmed it. The text checks listed 14 figures in one contract that no billing term uses (insurance limits, expense caps), as predicted.

## Spend

$144.27 in all at list prices; $90.97 of that since H1, against a cap raised on 1 Dec from $120 to $190. No model was called on 1 Dec.

## Not done

- **The runs approved on 1 Dec** (about $95): Opus 5.5 as the adversary against the gate as it is now and as it was; two more runs of the Sonnet adversary; two more seeds of the judge on H1 and on the proposing agent's postings. They are one command, `experiments/more_runs.sh`, and need an API key, which the session of 1 Dec did not have.
- **Real contracts with a model.** No model has read a real contract or written rules for one. The two answer keys are proposals a model wrote: they need a person's confirmation. The ambiguous third contract (Hyperdynamics) has no key by design. Seven others have none.
- **A change order that introduces a cap** on a contract without one goes to a person; the library has no rule for it.
- **The fix for the change-order attack has been tested only on the attack that motivated it**, until the Opus adversary run above is done.
- **Who confirmed.** The certificate records a name as typed. Nothing authenticates it, and the whole record of where terms came from is supplied by the caller: the gate keeps it from being lost or carried over to changed terms, and cannot make it true.
- **Reading with a visitor's own key** was tested with the API call intercepted, not against the real API, and not on the deployed public page.
- **Human minutes** for the confirm step and per library template: not measured. Nobody has timed the demo walkthrough.
- Model-written text exists for 12 of 120 contracts. No contract with missing or inconsistent terms has been tested, apart from what the real ones show.
- Not checked: Safari and Firefox; a screen reader; the public deployment.
