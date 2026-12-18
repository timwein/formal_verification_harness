# Milestone 3: extraction results

## Accuracy against the answer key

| Contract text | Model | Contracts | Seeds | Exact match | Fields right | Fields wrong / total | Unparsed |
|---|---|---|---|---|---|---|---|
| authored | claude-haiku-5-5 | 12 | 3 | 100% | 100.0% | 0 / 741 | 0 |
| authored | claude-sonnet-5-5 | 12 | 3 | 100% | 100.0% | 0 / 741 | 0 |
| authored | claude-opus-5-5 | 12 | 3 | 100% | 100.0% | 0 / 741 | 0 |
| template | claude-haiku-5-5 | 36 | 3 | 100% | 100.0% | 0 / 2142 | 0 |
| template | claude-sonnet-5-5 | 36 | 3 | 100% | 100.0% | 0 / 2142 | 0 |
| template | claude-opus-5-5 | 36 | 3 | 100% | 100.0% | 0 / 2142 | 0 |
| template, same 12 contracts | claude-haiku-5-5 | 12 | 3 | 100% | 100.0% | 0 / 741 | 0 |
| template, same 12 contracts | claude-sonnet-5-5 | 12 | 3 | 100% | 100.0% | 0 / 741 | 0 |
| template, same 12 contracts | claude-opus-5-5 | 12 | 3 | 100% | 100.0% | 0 / 741 | 0 |

## Extraction errors by kind

| Contract text | Model | Errors by kind |
|---|---|---|
| authored | claude-haiku-5-5 | none |
| authored | claude-sonnet-5-5 | none |
| authored | claude-opus-5-5 | none |
| template | claude-haiku-5-5 | none |
| template | claude-sonnet-5-5 | none |
| template | claude-opus-5-5 | none |
| template, same 12 contracts | claude-haiku-5-5 | none |
| template, same 12 contracts | claude-sonnet-5-5 | none |
| template, same 12 contracts | claude-opus-5-5 | none |

## What natural extraction errors do downstream (in-library contracts, exact library)

| Group | Misreadings | No posting affected | Wrong postings caused | Stopped when the gate has confirmed terms | Certified when the gate has the same wrong terms | Misreadings that show up as a blocked correct posting |
|---|---|---|---|---|---|---|

## What planted misreadings do downstream: planter A (224 records, planted_extraction.jsonl)

Each misreading is run over every month end in the contract's history.

| Group | Misreadings | No posting affected | Wrong postings caused | Stopped when the gate has confirmed terms | Certified when the gate has the same wrong terms | Misreadings that show up as a blocked correct posting |
|---|---|---|---|---|---|---|
| all | 224 | 107 | 379 | 379 of 379 | 262 of 379 | 123 |
| judgment_clause_missed | 24 | 21 | 6 | 6 of 6 | 2 of 6 | 3 |
| misread_cap | 23 | 11 | 32 | 32 of 32 | 32 of 32 | 12 |
| missed_amendment | 24 | 8 | 43 | 43 of 43 | 36 of 43 | 16 |
| other | 24 | 13 | 53 | 53 of 53 | 17 of 53 | 13 |
| precedence_flag_lost | 24 | 24 | 0 | n/a | n/a | 0 |
| wrong_effective_date | 24 | 18 | 12 | 12 of 12 | 9 of 12 | 7 |
| wrong_hours_or_limit | 20 | 3 | 46 | 46 of 46 | 30 of 46 | 17 |
| wrong_milestone_amount | 17 | 0 | 23 | 23 of 23 | 6 of 23 | 17 |
| wrong_rate | 24 | 0 | 142 | 142 of 142 | 112 of 142 | 24 |
| wrong_rule_variant | 20 | 9 | 22 | 22 of 22 | 18 of 22 | 14 |

## What planted misreadings do downstream: planter B (293 records, planted_terms.jsonl)

Each misreading is run over every month end in the contract's history.

| Group | Misreadings | No posting affected | Wrong postings caused | Stopped when the gate has confirmed terms | Certified when the gate has the same wrong terms | Misreadings that show up as a blocked correct posting |
|---|---|---|---|---|---|---|
| all | 293 | 135 | 474 | 474 of 474 | 333 of 474 | 161 |
| amendment_applied_to_base | 21 | 13 | 21 | 21 of 21 | 13 of 21 | 8 |
| judgment_clause_lost | 22 | 19 | 7 | 7 of 7 | 3 of 7 | 3 |
| misread_cap | 20 | 4 | 51 | 51 of 51 | 49 of 51 | 16 |
| missed_amendment | 20 | 6 | 46 | 46 of 46 | 37 of 46 | 14 |
| missed_provision | 20 | 9 | 45 | 45 of 45 | 42 of 45 | 11 |
| other | 34 | 20 | 51 | 51 of 51 | 48 of 51 | 17 |
| precedence_flag_lost | 21 | 20 | 1 | 1 of 1 | 0 of 1 | 3 |
| wrong_date | 22 | 18 | 26 | 26 of 26 | 24 of 26 | 2 |
| wrong_effective_date | 21 | 8 | 5 | 5 of 5 | 5 of 5 | 8 |
| wrong_hours | 19 | 4 | 48 | 48 of 48 | 29 of 48 | 16 |
| wrong_milestone_amount | 20 | 0 | 29 | 29 of 29 | 10 of 29 | 20 |
| wrong_option | 19 | 8 | 25 | 25 of 25 | 16 of 25 | 15 |
| wrong_percentage | 13 | 5 | 8 | 8 of 8 | 0 of 8 | 8 |
| wrong_rate | 21 | 1 | 111 | 111 of 111 | 57 of 111 | 20 |

## Confirm step workload

A reviewer confirms 20 values per contract on average (smallest 9, largest 39, median 19), names excluded.
