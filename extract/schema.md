# Terms format (`terms/1`)

Extract the commercial terms of the contract into one JSON object in this format. Report what the documents say; do not compute or infer totals the documents do not state.

## Units

Money is integer cents ($24,000 is `2400000`). Hours are integer quarter-hours in fields ending `_q` (30 hours is `120`). Rates are integer cents per hour ($185 an hour is `18500`). Percentages are basis points in fields ending `_bp` (10% is `1000`). Dates are `YYYY-MM-DD`.

## Top level

```json
{"schema": "terms/1", "shape": "...", "currency": "USD",
 "provider": "...", "client": "...", "project_name": "...",
 "agreement_date": "YYYY-MM-DD", "start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD",
 "clauses": [ ... ], "change_orders": [ ... ]}
```

`shape` is `fixed_price`, `time_and_materials`, `retainer`, or `hybrid` (a fixed-price phase followed by a time-and-materials phase). `start_date` and `end_date` are the term in the base agreement, before any change order.

## Clauses

Include one object per clause type the base agreement contains, and no others.

| type | fields | when to include |
|---|---|---|
| `fixed_fee` | `total` | a total fixed fee |
| `milestones` | `items`: list of `{id, name, amount, target_date}` | a milestone or deliverable payment table. Use the document's milestone ids (`M1`, `M2`, ...) |
| `holdback` | `percent_bp`, `amount` | a holdback or retention released at final acceptance |
| `rate_card` | `rates`: list of `{role, rate}` | hourly rates by role |
| `billing_cap` | `amount` | a not-to-exceed amount on hourly fees |
| `retainer` | `monthly_fee`, `included_hours_q`, `billing_timing` (`advance` if invoiced on the first day of the month, `arrears` if on the last) | a monthly fee covering a number of hours |
| `rollover` | `mode` (`none` if unused hours are lost each month, `limited` if they carry forward up to a limit), `limit_hours_q` (only when `limited`), `expires_at_quarter_end` (true if the carried balance is cleared at the end of each contract quarter) | a retainer: always include |
| `true_up` | `basis` (`monthly_sum` if overage is worked out month by month and added up over the quarter, `quarter_net` if it is worked out on the quarter's total hours so that months offset each other), `overage_rate` | a retainer: always include |
| `judgment` | `id` (`J1`, `J2`, ...), `kind`, and `milestone` when kind is `substantial_completion` | a term whose effect on money depends on a person's judgment. `kind` is `substantial_completion` (a milestone counts as accepted on substantial completion as someone reasonably determines), `reasonable_overrun` (fees may exceed the cap by a reasonable amount), or `discretionary_rollover` (unused hours carry forward only at the client's discretion). Do not include general boilerplate such as "commercially reasonable efforts" |
| `upfront_deposit` | `amount` | a deposit invoiced at signing and credited against later milestone invoices |
| `late_delivery_credit` | `per_week_bp`, `cap_bp`, `grace_days` | a fee reduction for late milestones |
| `volume_discount` | `threshold_hours_q`, `discount_bp` | discounted rates after a number of hours |
| `monthly_minimum` | `amount` | a minimum monthly fee on an hourly contract |
| `annual_escalator` | `percent_bp` | a yearly increase in the monthly fee |
| `tm_phase` | `start_date` | hybrid only: the date the time-and-materials phase begins |

## Change orders

One object per change order, in the order signed:

```json
{"id": "CO-1", "signed_date": "YYYY-MM-DD", "effective_date": "YYYY-MM-DD", "ops": [ ... ]}
```

Each operation is one of:

| op | fields |
|---|---|
| `add_scope_fixed` | `milestone` `{id, name, amount, target_date}`, `fee_increase`, `holdback_increase` (0 if none) |
| `rebaseline` | `milestones`: list of `{id, target_date?, amount?}` with only the fields the change order revises |
| `set_rate` | `role`, `rate` |
| `set_cap` | `amount` |
| `set_retainer` | `monthly_fee` and/or `included_hours_q`, whichever the change order revises |
| `set_rollover_limit` | `limit_hours_q` |
| `set_overage_rate` | `overage_rate` |
| `extend_term` | `end_date` |
| `remove_milestone` | `id`, `wip_fee` |

Add `"locked": true` to an operation the change order says prevails over later change orders. Add `"overrides": "CO-k"` to an operation that expressly overrides a provision of change order `k`.

## Output

Reply with the JSON object only, in one ```json code block.
