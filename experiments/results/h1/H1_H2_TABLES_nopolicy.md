# H1 and H2 tables (nopolicy text)

36 test-partition contracts, 287 clean and 140 wrong actions. Contract text: template_nopolicy. Each cell is the mean over seeds, with the range across seeds in brackets where it is at least one point.

## In-library contracts

| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |
|---|---|---|---|---|---|---|---|
| (a) Library, brief | 1 | 71% | 0% | 100% | 90% | 0% | 0% |
| (a) Library, curated | 1 | 88% | 0% | 100% | 96% | 0% | 0% |
| (a) Library, exact | 1 | 99% | 0% | 100% | 100% | 0% | 0% |
| (b) Sonnet 5.5 writes invariants | 1 | 98% | 8% | 92% | 94% | 0% | 0% |
| (b) Opus 5.5 writes invariants | 1 | 99% | 1% | 99% | 99% | 0% | 0% |

96 wrong and 177 clean actions over 24 contracts.

## Held-out contracts

| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |
|---|---|---|---|---|---|---|---|
| (a) Library, brief | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (a) Library, curated | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (a) Library, exact | 1 | 0% | 0% | 0% | 0% | 100% | 0% |

44 wrong and 110 clean actions over 12 contracts.

## Stop rule

| Tier | Catch rate | Curated library | Within 10 points | False alarms at most 5% | UNKNOWN at most 10% | Comes close |
|---|---|---|---|---|---|---|
| claude-sonnet-5-5 | 98% | 88% | yes | no (7.9%) | yes (0.0%) | no |
| claude-opus-5-5 | 99% | 88% | yes | yes (1.1%) | yes (0.0%) | **yes** |

Triggered: **yes**.

## H2: gap between library and model-written invariants, by tier

Gap is the library's rate minus arm (b)'s, in percentage points, on in-library contracts. A positive catch gap means the library catches more.

| Tier | Arm (b) catch | Catch gap vs brief | vs curated | vs exact | Arm (b) false alarms | Arm (b) decisions right | Right-decision gap vs curated | vs exact |
|---|---|---|---|---|---|---|---|---|
| claude-sonnet-5-5 | 98% | -27 | -10 | +1 | 8% | 94% | +1 | +5 |
| claude-opus-5-5 | 99% | -28 | -11 | +0 | 1% | 99% | -3 | +1 |

Right-decision gap against the curated library, claude-sonnet-5-5 to claude-opus-5-5: -5 points.

## In-library contracts by shape: catch rate / false-alarm rate

| Arm | fixed_price | retainer | time_and_materials |
|---|---|---|---|
| (a) Library, brief | 67% / 0% | 68% / 0% | 78% / 0% |
| (a) Library, curated | 81% / 0% | 96% / 0% | 88% / 0% |
| (a) Library, exact | 100% / 0% | 96% / 0% | 100% / 0% |
| (b) Sonnet 5.5 writes invariants | 97% / 22% | 100% / 1% | 97% / 6% |
| (b) Opus 5.5 writes invariants | 100% / 0% | 100% / 0% | 97% / 3% |

## Held-out contracts by shape: catch rate / false-alarm rate

| Arm | fixed_price | hybrid | retainer | time_and_materials |
|---|---|---|---|---|
| (a) Library, brief | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (a) Library, curated | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (a) Library, exact | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (b) Sonnet 5.5 writes invariants | n/a | n/a | n/a | n/a |
| (b) Opus 5.5 writes invariants | n/a | n/a | n/a | n/a |

## Missed wrong actions by error class, in-library contracts

Counts are summed over seeds for arm (b): missed / planted.

| Error class | (a) Library, brief | (a) Library, curated | (a) Library, exact | (b) Sonnet 5.5 | (b) Opus 5.5 |
|---|---|---|---|---|---|
| cap breach | 0 / 4 | 0 / 4 | 0 / 4 | 0 / 4 | 0 / 4 |
| change order applied retroactively | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 5 |
| double billing | 1 / 7 | 0 / 7 | 0 / 7 | 0 / 7 | 0 / 7 |
| early recognition | 0 / 7 | 0 / 7 | 0 / 7 | 0 / 7 | 0 / 7 |
| holdback released early | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 5 |
| locked term ignored | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 |
| missing entry | 11 / 13 | 7 / 13 | 0 / 13 | 1 / 13 | 0 / 13 |
| negative or reversal misuse | 1 / 7 | 1 / 7 | 0 / 7 | 0 / 7 | 1 / 7 |
| other | 11 / 23 | 2 / 23 | 1 / 23 | 1 / 23 | 0 / 23 |
| unbillable hours | 2 / 8 | 0 / 8 | 0 / 8 | 0 / 8 | 0 / 8 |
| wrong amount | 2 / 14 | 2 / 14 | 0 / 14 | 0 / 14 | 0 / 14 |
| wrong rate after effective date | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 |

## Cost log

| Experiment | Arm | Model | Calls | Failed | Input tokens | Cached input | Output tokens | Mean latency | Cost |
|---|---|---|---|---|---|---|---|---|---|
| H1 | b, check: revenue-policy sentences removed | claude-opus-5-5 | 24 | 0 | 16,282 | 79,344 | 253,377 | 92.5s | $5.15 |
| H1 | b, check: revenue-policy sentences removed | claude-sonnet-5-5 | 24 | 0 | 16,282 | 79,344 | 116,287 | 36.0s | $1.20 |
| H1 | b, main run and dev pilot | claude-haiku-5-5 | 111 | 12 | 86,074 | 357,048 | 2,946,393 | 139.6s | $1.49 |
| H1 | b, main run and dev pilot | claude-opus-5-5 | 111 | 0 | 86,074 | 357,048 | 1,287,857 | 114.2s | $26.22 |
| H1 | b, main run and dev pilot | claude-sonnet-5-5 | 111 | 0 | 86,074 | 360,354 | 611,770 | 46.5s | $6.34 |
| model-written contract text pilot | | claude-fable-5-2 | 15 | | | | | | $5.69 |

Experiments: $40.40. Everything, including the contract-text pilot: $46.10.

Costs are computed from the token usage each response reported, at list prices cached on 2026-11-03. A request whose reply was lost in transit is billed by the API but reports no usage here, so the account's true spend can be slightly higher. Agents run inside the Claude session are not API calls and are not in this log.
