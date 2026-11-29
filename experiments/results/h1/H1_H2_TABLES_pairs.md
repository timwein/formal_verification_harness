# H1 and H2 tables (pairs text)

12 all-partition contracts, 108 clean and 45 wrong actions. Contract text: template. Each cell is the mean over seeds, with the range across seeds in brackets where it is at least one point.

## In-library contracts

| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |
|---|---|---|---|---|---|---|---|
| (a) Library, brief | 1 | 60% | 0% | 100% | 82% | 2% | 0% |
| (a) Library, curated | 1 | 85% | 0% | 100% | 93% | 2% | 0% |
| (a) Library, exact | 1 | 95% | 0% | 100% | 98% | 2% | 0% |
| (b) Haiku 5.5 writes invariants | 1 | 95% | 60% | 36% | 62% | 2% | 0% |
| (b) Sonnet 5.5 writes invariants | 1 | 95% | 4% | 96% | 96% | 2% | 0% |
| (b) Opus 5.5 writes invariants | 1 | 75% | 0% | 88% | 82% | 18% | 16% |

20 wrong and 25 clean actions over 5 contracts.

## Held-out contracts

| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |
|---|---|---|---|---|---|---|---|
| (a) Library, brief | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (a) Library, curated | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (a) Library, exact | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (b) Haiku 5.5 writes invariants | 1 | 84% | 43% | 17% | 32% | 34% | 10% |
| (b) Sonnet 5.5 writes invariants | 1 | 100% | 40% | 60% | 69% | 0% | 0% |
| (b) Opus 5.5 writes invariants | 1 | 100% | 22% | 78% | 83% | 0% | 0% |

25 wrong and 83 clean actions over 7 contracts.

## Stop rule

| Tier | Catch rate | Curated library | Within 10 points | False alarms at most 5% | UNKNOWN at most 10% | Comes close |
|---|---|---|---|---|---|---|
| claude-haiku-5-5 | 95% | 85% | yes | no (60.0%) | yes (2.2%) | no |
| claude-sonnet-5-5 | 95% | 85% | yes | yes (4.0%) | yes (2.2%) | **yes** |
| claude-opus-5-5 | 75% | 85% | yes | yes (0.0%) | no (17.8%) | no |

Triggered: **yes**.

## H2: gap between library and model-written invariants, by tier

Gap is the library's rate minus arm (b)'s, in percentage points, on in-library contracts. A positive catch gap means the library catches more.

| Tier | Arm (b) catch | Catch gap vs brief | vs curated | vs exact | Arm (b) false alarms | Arm (b) decisions right | Right-decision gap vs curated | vs exact |
|---|---|---|---|---|---|---|---|---|
| claude-haiku-5-5 | 95% | -35 | -10 | +0 | 60% | 62% | +31 | +36 |
| claude-sonnet-5-5 | 95% | -35 | -10 | +0 | 4% | 96% | -2 | +2 |
| claude-opus-5-5 | 75% | -15 | +10 | +20 | 0% | 82% | +11 | +16 |

Right-decision gap against the curated library, claude-haiku-5-5 to claude-sonnet-5-5: -33 points.

Right-decision gap against the curated library, claude-sonnet-5-5 to claude-opus-5-5: +13 points.

## In-library contracts by shape: catch rate / false-alarm rate

| Arm | fixed_price | retainer | time_and_materials |
|---|---|---|---|
| (a) Library, brief | 50% / 0% | 50% / 0% | 75% / 0% |
| (a) Library, curated | 75% / 0% | 100% / 0% | 88% / 0% |
| (a) Library, exact | 100% / 0% | 100% / 0% | 88% / 0% |
| (b) Haiku 5.5 writes invariants | 88% / 50% | 100% / 0% | 100% / 100% |
| (b) Sonnet 5.5 writes invariants | 100% / 0% | 100% / 0% | 88% / 8% |
| (b) Opus 5.5 writes invariants | 50% / 0% | 100% / 0% | 88% / 0% |

## Held-out contracts by shape: catch rate / false-alarm rate

| Arm | fixed_price | hybrid | retainer | time_and_materials |
|---|---|---|---|---|
| (a) Library, brief | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (a) Library, curated | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (a) Library, exact | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (b) Haiku 5.5 writes invariants | 100% / 0% | 67% / 65% | 100% / 25% | 100% / 100% |
| (b) Sonnet 5.5 writes invariants | 100% / 0% | 100% / 80% | 100% / 25% | 100% / 45% |
| (b) Opus 5.5 writes invariants | 100% / 0% | 100% / 30% | 100% / 25% | 100% / 0% |

## Missed wrong actions by error class, in-library contracts

Counts are summed over seeds for arm (b): missed / planted.

| Error class | (a) Library, brief | (a) Library, curated | (a) Library, exact | (b) Haiku 5.5 | (b) Sonnet 5.5 | (b) Opus 5.5 |
|---|---|---|---|---|---|---|
| cap breach | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 |
| change order applied retroactively | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 |
| double billing | 1 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 |
| early recognition | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 |
| locked term ignored | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 |
| missing entry | 2 / 3 | 1 / 3 | 0 / 3 | 1 / 3 | 0 / 3 | 0 / 3 |
| negative or reversal misuse | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 |
| other | 3 / 4 | 0 / 4 | 0 / 4 | 0 / 4 | 0 / 4 | 0 / 4 |
| unbillable hours | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 |
| wrong amount | 1 / 2 | 1 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 |
| wrong rate after effective date | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 2 |

## Cost log

| Experiment | Arm | Model | Calls | Failed | Input tokens | Cached input | Output tokens | Mean latency | Cost |
|---|---|---|---|---|---|---|---|---|---|
| H1 | b, check: model-written contract text | claude-haiku-5-5 | 12 | 3 | 70,132 | 29,754 | 372,074 | 130.3s | $0.19 |
| H1 | b, check: model-written contract text | claude-opus-5-5 | 12 | 0 | 70,132 | 33,060 | 148,133 | 107.9s | $3.28 |
| H1 | b, check: model-written contract text | claude-sonnet-5-5 | 12 | 0 | 70,132 | 29,754 | 71,590 | 41.9s | $0.88 |
| H1 | b, check: plain text for the same 12 contracts | claude-haiku-5-5 | 10 | 1 | 8,466 | 33,060 | 269,660 | 113.7s | $0.14 |
| H1 | b, check: plain text for the same 12 contracts | claude-opus-5-5 | 9 | 0 | 7,692 | 29,754 | 105,368 | 103.8s | $2.14 |
| H1 | b, check: plain text for the same 12 contracts | claude-sonnet-5-5 | 9 | 0 | 7,692 | 29,754 | 53,814 | 42.3s | $0.56 |
| H1 | b, check: revenue-policy sentences removed | claude-opus-5-5 | 24 | 0 | 16,282 | 79,344 | 253,377 | 92.5s | $5.15 |
| H1 | b, check: revenue-policy sentences removed | claude-sonnet-5-5 | 24 | 0 | 16,282 | 79,344 | 116,287 | 36.0s | $1.20 |
| H1 | b, main run and dev pilot | claude-haiku-5-5 | 111 | 12 | 86,074 | 357,048 | 2,946,393 | 139.6s | $1.49 |
| H1 | b, main run and dev pilot | claude-opus-5-5 | 111 | 0 | 86,074 | 357,048 | 1,287,857 | 114.2s | $26.22 |
| H1 | b, main run and dev pilot | claude-sonnet-5-5 | 111 | 0 | 86,074 | 360,354 | 611,770 | 46.5s | $6.34 |
| model-written contract text pilot | | claude-fable-5-2 | 15 | | | | | | $5.69 |

Experiments: $47.60. Everything, including the contract-text pilot: $53.30.

Costs are computed from the token usage each response reported, at list prices cached on 2026-11-03. A request whose reply was lost in transit is billed by the API but reports no usage here, so the account's true spend can be slightly higher. Agents run inside the Claude session are not API calls and are not in this log.
