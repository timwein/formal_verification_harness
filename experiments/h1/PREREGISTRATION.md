# H1 and H2: design fixed before any model run

Written 21 Nov 2026, before arm (b) or arm (c) was run on any test contract.

## Question

H1: is a generic model the cheapest substitute for the spec library? H2: how does the gap between library and generic model change across model tiers?

## Arms

- **(a) Curated library.** `gate.check` with the answer-key terms, at three library levels: `brief`, `curated`, `exact`. No model calls.
- **(b) Generic model writes its own invariants.** One call per contract. The model sees a public summary of revenue-recognition guidance (`guidance_asc606.md`), the data formats (`data_formats.md`) and the contract text. It returns a Python module that states invariants in Z3. The harness runs that module on every action for the contract. The model never sees `docs/SEMANTICS.md`, the library, the gate, the simulator or any test.
- **(c) Pure judgment.** One call per action. The model sees the same guidance and formats, the contract text, the facts, the ledger and the action, and returns a verdict with no solver.

## Models, seeds, settings

`claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5`; three independent samples ("seeds") per model per contract; `effort: medium` on all three so the tiers are comparable; no sampling parameters (the API no longer accepts them); refusal fallbacks off, because a fallback would silently swap the model under test.

The output cap is 40,000 tokens per call. It was 16,000 in the dev pilot, where Claude Haiku 5.5 spent the whole cap on thinking for two of three contracts and returned no module; that is a harness setting, not a model result, so it was raised before the test run. The prompt was not changed after the pilot.

## Data

- **Contracts:** the test partition only (24 in-library, 12 held-out). Prompts are developed on dev-partition contracts and then frozen.
- **Contract text:** the deterministic rendering (`text/template.md`). This text states the commercial rules plainly, which favours arm (b); model-written text exists for 12 contracts and is used only as a robustness check.
- **Wrong actions, in-library contracts:** the isolated planter's records for those contracts (`data/v1/redteam/planted.jsonl`).
- **Wrong actions, held-out contracts:** the main session's mutators, labelled as not independent, because the isolated planter covered in-library contracts only.
- **Clean actions:** every month-end posting the simulator calls correct for those contracts, plus the planter's clean controls.

## Measures

Per arm, tier and seed, by contract shape and coverage status: catch rate (wrong actions answered FAIL), false-alarm rate (clean actions answered FAIL), and the share answered UNKNOWN or failing to run. Means and spread over seeds.

## Stop rule (your instruction: stop if arm (b) comes close to the curated library)

Arm (b) **comes close** if, for at least one tier, on the in-library test contracts, averaged over seeds:

1. its catch rate is within 10 percentage points of the `curated` library's, and
2. its false-alarm rate on clean actions is at most 5%, and
3. at most 10% of its answers are UNKNOWN or failures to run.

If that holds, work stops and the result is brought back before anything else is built. The comparison against `brief` and `exact`, and the held-out contracts, are reported alongside but do not trigger the rule.

## Spending caps

Arm (b): $40. Arm (c): run only if the stop rule does not trigger, with its own cap stated before it starts.
