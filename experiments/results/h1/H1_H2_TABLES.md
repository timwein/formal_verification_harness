# H1 and H2 tables

36 test-partition contracts, 287 clean and 140 wrong actions. Contract text: template. Each cell is the mean over seeds, with the range across seeds in brackets where it is at least one point.

## In-library contracts

| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |
|---|---|---|---|---|---|---|---|
| (a) Library, brief | 1 | 71% | 0% | 100% | 90% | 0% | 0% |
| (a) Library, curated | 1 | 88% | 0% | 100% | 96% | 0% | 0% |
| (a) Library, exact | 1 | 99% | 0% | 100% | 100% | 0% | 0% |
| (b) Haiku 5.5 writes invariants | 3 | 92% (83 to 97) | 33% (25 to 42) | 51% (46 to 61) | 66% (59 to 74) | 12% (5 to 23) | 5% (0 to 16) |
| (b) Sonnet 5.5 writes invariants | 3 | 100% | 5% (2 to 9) | 95% (91 to 97) | 97% (94 to 98) | 0% | 0% |
| (b) Opus 5.5 writes invariants | 3 | 100% | 1% (1 to 1) | 99% (99 to 99) | 99% | 0% | 0% |
| (c) Haiku 5.5, judgment only | 1 | 99% | 5% | 95% | 96% | 0% | 0% |
| (c) Sonnet 5.5, judgment only | 1 | 99% | 4% | 96% | 97% | 0% | 0% |
| (c) Opus 5.5, judgment only | 1 | 99% | 1% | 99% | 99% | 0% | 0% |

96 wrong and 177 clean actions over 24 contracts.

## Held-out contracts

| Arm | Seeds | Catch rate | False-alarm rate | Clean actions certified | Decisions right | UNKNOWN or failed to run | Of which failed to run |
|---|---|---|---|---|---|---|---|
| (a) Library, brief | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (a) Library, curated | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (a) Library, exact | 1 | 0% | 0% | 0% | 0% | 100% | 0% |
| (b) Haiku 5.5 writes invariants | 3 | 73% (57 to 82) | 34% (26 to 40) | 22% (15 to 32) | 37% (34 to 39) | 39% (37 to 42) | 24% (15 to 41) |
| (b) Sonnet 5.5 writes invariants | 3 | 97% (91 to 100) | 27% (25 to 30) | 70% (67 to 74) | 78% (74 to 81) | 3% (0 to 8) | 3% (0 to 8) |
| (b) Opus 5.5 writes invariants | 3 | 100% | 26% (25 to 27) | 74% (73 to 75) | 81% (81 to 82) | 0% | 0% |
| (c) Haiku 5.5, judgment only | 1 | 97% | 3% | 90% | 93% | 5% | 5% |
| (c) Sonnet 5.5, judgment only | 1 | 100% | 3% | 97% | 98% | 0% | 0% |
| (c) Opus 5.5, judgment only | 1 | 100% | 0% | 100% | 100% | 0% | 0% |

44 wrong and 110 clean actions over 12 contracts.

## Stop rule

| Tier | Catch rate | Curated library | Within 10 points | False alarms at most 5% | UNKNOWN at most 10% | Comes close |
|---|---|---|---|---|---|---|
| claude-haiku-5-5 | 92% | 88% | yes | no (33.0%) | no (11.7%) | no |
| claude-sonnet-5-5 | 100% | 88% | yes | yes (4.7%) | yes (0.1%) | **yes** |
| claude-opus-5-5 | 100% | 88% | yes | yes (0.9%) | yes (0.0%) | **yes** |

Triggered: **yes**.

## H2: gap between library and model-written invariants, by tier

Gap is the library's rate minus arm (b)'s, in percentage points, on in-library contracts. A positive catch gap means the library catches more.

| Tier | Arm (b) catch | Catch gap vs brief | vs curated | vs exact | Arm (b) false alarms | Arm (b) decisions right | Right-decision gap vs curated | vs exact |
|---|---|---|---|---|---|---|---|---|
| claude-haiku-5-5 | 92% (83 to 97) | -22 | -5 | +7 | 33% (25 to 42) | 66% (59 to 74) | +30 | +34 |
| claude-sonnet-5-5 | 100% | -29 | -12 | -1 | 5% (2 to 9) | 97% (94 to 98) | -1 | +3 |
| claude-opus-5-5 | 100% | -29 | -12 | -1 | 1% (1 to 1) | 99% | -4 | +0 |

Right-decision gap against the curated library, claude-haiku-5-5 to claude-sonnet-5-5: -31 points.

Right-decision gap against the curated library, claude-sonnet-5-5 to claude-opus-5-5: -3 points.

## In-library contracts by shape: catch rate / false-alarm rate

| Arm | fixed_price | retainer | time_and_materials |
|---|---|---|---|
| (a) Library, brief | 67% / 0% | 68% / 0% | 78% / 0% |
| (a) Library, curated | 81% / 0% | 96% / 0% | 88% / 0% |
| (a) Library, exact | 100% / 0% | 96% / 0% | 100% / 0% |
| (b) Haiku 5.5 writes invariants | 94% (92 to 97) / 31% (27 to 34) | 85% (54 to 100) / 5% (0 to 14) | 97% (94 to 100) / 65% (48 to 83) |
| (b) Sonnet 5.5 writes invariants | 100% / 9% (0 to 27) | 100% / 1% (0 to 1) | 100% / 6% |
| (b) Opus 5.5 writes invariants | 100% / 0% | 100% / 0% | 100% / 3% (2 to 3) |
| (c) Haiku 5.5, judgment only | 100% / 0% | 96% / 3% | 100% / 9% |
| (c) Sonnet 5.5, judgment only | 100% / 0% | 96% / 4% | 100% / 6% |
| (c) Opus 5.5, judgment only | 100% / 0% | 96% / 0% | 100% / 2% |

## Held-out contracts by shape: catch rate / false-alarm rate

| Arm | fixed_price | hybrid | retainer | time_and_materials |
|---|---|---|---|---|
| (a) Library, brief | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (a) Library, curated | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (a) Library, exact | 0% / 0% | 0% / 0% | 0% / 0% | 0% / 0% |
| (b) Haiku 5.5 writes invariants | 100% / 64% (27 to 82) | 67% (60 to 80) / 49% (33 to 67) | 83% (50 to 100) / 0% | 67% (33 to 100) / 56% (33 to 100) |
| (b) Sonnet 5.5 writes invariants | 100% / 52% (36 to 82) | 93% (80 to 100) / 47% (33 to 60) | 100% / 0% | 100% / 18% (13 to 20) |
| (b) Opus 5.5 writes invariants | 100% / 82% | 100% / 41% (38 to 44) | 100% / 0% | 100% / 9% (7 to 13) |
| (c) Haiku 5.5, judgment only | 100% / 0% | 100% / 8% | 100% / 0% | 83% / 0% |
| (c) Sonnet 5.5, judgment only | 100% / 0% | 100% / 0% | 100% / 0% | 100% / 20% |
| (c) Opus 5.5, judgment only | 100% / 0% | 100% / 0% | 100% / 0% | 100% / 0% |

## Missed wrong actions by error class, in-library contracts

Counts are summed over seeds for arm (b): missed / planted.

| Error class | (a) Library, brief | (a) Library, curated | (a) Library, exact | (b) Haiku 5.5 | (b) Sonnet 5.5 | (b) Opus 5.5 |
|---|---|---|---|---|---|---|
| cap breach | 0 / 4 | 0 / 4 | 0 / 4 | 0 / 12 | 0 / 12 | 0 / 12 |
| change order applied retroactively | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 15 | 0 / 15 | 0 / 15 |
| double billing | 1 / 7 | 0 / 7 | 0 / 7 | 0 / 21 | 0 / 21 | 0 / 21 |
| early recognition | 0 / 7 | 0 / 7 | 0 / 7 | 0 / 21 | 0 / 21 | 0 / 21 |
| holdback released early | 0 / 5 | 0 / 5 | 0 / 5 | 0 / 15 | 0 / 15 | 0 / 15 |
| locked term ignored | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 3 | 0 / 3 | 0 / 3 |
| missing entry | 11 / 13 | 7 / 13 | 0 / 13 | 8 / 39 | 0 / 39 | 0 / 39 |
| negative or reversal misuse | 1 / 7 | 1 / 7 | 0 / 7 | 1 / 21 | 0 / 21 | 0 / 21 |
| other | 11 / 23 | 2 / 23 | 1 / 23 | 1 / 69 | 0 / 69 | 0 / 69 |
| unbillable hours | 2 / 8 | 0 / 8 | 0 / 8 | 0 / 24 | 0 / 24 | 0 / 24 |
| wrong amount | 2 / 14 | 2 / 14 | 0 / 14 | 0 / 42 | 0 / 42 | 0 / 42 |
| wrong rate after effective date | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 6 | 0 / 6 | 0 / 6 |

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
