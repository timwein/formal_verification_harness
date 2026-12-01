# Contract semantics and data formats

This is the English-language definition of what each contract term means for billing and revenue, and of the JSON formats every component exchanges. Two components are built from it independently:

- the **ledger simulator** (`generator/oracle.py`), which computes the correct ledger for a contract and its history, and
- the **invariant library** (`invariants/`), which states in Z3 what any ledger or plan must satisfy.

They are written by different authors in different contexts so that disagreement between them exposes a bug or an ambiguity in this document. Every disagreement found is logged in `docs/DISAGREEMENTS.md`.

Revenue rules follow the build brief, which simplifies ASC 606: fixed-price revenue is recognised when a milestone is approved, time-and-materials revenue when the hours are invoiced, retainer revenue evenly by month.

## 1. Units

| Quantity | Representation |
|---|---|
| Money | integer cents |
| Hours | integer quarter-hours, suffix `_q` (8 hours = 32) |
| Rate | integer cents per hour, always a whole-dollar amount (multiple of 100) |
| Date | ISO string `YYYY-MM-DD` |
| Period | calendar month `YYYY-MM` |
| Percentage | basis points, suffix `_bp` (10% = 1000) |

`amount = hours_q × rate / 4` is always an exact number of cents.

## 2. Terms (`terms/1`)

```json
{
  "schema": "terms/1",
  "contract_id": "FP-0003",
  "shape": "fixed_price",
  "currency": "USD",
  "provider": "…", "client": "…", "project_name": "…",
  "agreement_date": "2026-01-12",
  "start_date": "2026-01-19",
  "end_date": "2026-10-30",
  "clauses": [ … ],
  "change_orders": [ … ]
}
```

`shape` is one of `fixed_price`, `time_and_materials`, `retainer`, `hybrid`.

### 2.1 Clauses

Each clause is an object with a `type`. A contract has at most one clause of each type, except `judgment`.

| type | fields | shape |
|---|---|---|
| `fixed_fee` | `total` | fixed_price, hybrid |
| `milestones` | `items`: list of `{id, name, amount, target_date}` | fixed_price, hybrid |
| `holdback` | `percent_bp`, `amount` | fixed_price, hybrid |
| `rate_card` | `rates`: list of `{role, rate}` | time_and_materials, hybrid |
| `billing_cap` | `amount` | time_and_materials, hybrid |
| `retainer` | `monthly_fee`, `included_hours_q`, `billing_timing` (`advance` or `arrears`) | retainer |
| `rollover` | `mode` (`none` or `limited`), `limit_hours_q`, `expires_at_quarter_end` | retainer |
| `true_up` | `basis` (`monthly_sum` or `quarter_net`), `overage_rate` | retainer |
| `judgment` | `id`, `kind`, and `milestone` when kind is `substantial_completion` | any |
| `upfront_deposit` | `amount` | fixed_price |
| `late_delivery_credit` | `per_week_bp`, `cap_bp`, `grace_days` | fixed_price |
| `volume_discount` | `threshold_hours_q`, `discount_bp` | time_and_materials |
| `monthly_minimum` | `amount` | time_and_materials |
| `annual_escalator` | `percent_bp` | retainer |
| `tm_phase` | `start_date` | hybrid |

`judgment.kind` is one of `substantial_completion`, `reasonable_overrun`, `discretionary_rollover`.

Well-formedness of a fixed-price contract, on every date: milestone amounts plus the holdback amount equal the fee.

### 2.2 Change orders

```json
{"id": "CO-1", "signed_date": "2026-04-02", "effective_date": "2026-04-06", "ops": [ … ]}
```

`signed_date <= effective_date` always. An op is one of:

| op | fields | effect |
|---|---|---|
| `add_scope_fixed` | `milestone` `{id, name, amount, target_date}`, `fee_increase`, `holdback_increase` | adds a milestone; fee and holdback rise. `fee_increase = milestone.amount + holdback_increase` |
| `rebaseline` | `milestones`: list of `{id, target_date?, amount?}` | replaces target dates and/or amounts of listed milestones. The fee is unchanged, so amounts are re-split |
| `set_rate` | `role`, `rate` | sets the rate for a role (adds the role if new) |
| `set_cap` | `amount` | replaces the billing cap |
| `set_retainer` | `monthly_fee?`, `included_hours_q?` | replaces the given retainer values |
| `set_rollover_limit` | `limit_hours_q` | replaces the rollover limit |
| `set_overage_rate` | `overage_rate` | replaces the overage rate |
| `extend_term` | `end_date` | replaces the end date |
| `remove_milestone` | `id`, `wip_fee` | removes an unapproved milestone (section 9.6) |

Any op may carry `"locked": true` and/or `"overrides": "CO-k"`.

### 2.3 Which value is in effect on a date

Each replaceable value is a **slot**: `rate:<role>`, `cap`, `milestone_amount:<id>`, `milestone_target:<id>`, `monthly_fee`, `included_hours_q`, `rollover_limit`, `overage_rate`, `end_date`. An op touches the slots it names (`rebaseline` and `set_retainer` may touch several).

The value of a slot on date `t`:

1. Start with the base contract's value and no holder.
2. Take the change orders whose `effective_date <= t`, ordered by `(effective_date, signed_date, id)`.
3. For each op that touches the slot, in that order: if the current holder is an op marked `locked`, and this op's `overrides` is not the id of the holder's change order, skip it. Otherwise this op's value replaces the current value and this op becomes the holder.

So the latest amendment wins unless an earlier one is locked and not expressly overridden.

Additive values on date `t`: `fee(t)` is the base fee plus every `fee_increase` (and minus removed milestone amounts) from change orders effective on or before `t`; `holdback(t)` likewise with `holdback_increase`. A milestone **exists** on `t` if it is in the base contract or was added by a change order effective on or before `t`, and has not been removed by one.

A change order is **known** on date `t` when `signed_date <= t`. Nothing dated before a change order's signed date depends on it.

## 3. History (`history/1`)

The facts that happen during delivery. They are inputs; nothing here is computed from terms.

```json
{
  "schema": "history/1",
  "contract_id": "…",
  "approvals": [{"milestone": "M1", "actual_date": "2026-03-03"}],
  "claims": [{"milestone": "M3", "claimed_date": "2026-06-18", "judgment": "J1"}],
  "determinations": [{"judgment": "J1", "date": "2026-06-25", "granted": true}],
  "assignments": [{"id": "A1", "resource": "…", "role": "Consultant",
                   "start_date": "…", "end_date": "…",
                   "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}],
  "timecards": [{"id": "TC-0001", "assignment": "A1", "week_start": "2026-01-19",
                 "hours_q": [32, 32, 32, 32, 24, 0, 0],
                 "status": "Approved", "billable": true}]
}
```

- An **approval** is the customer's sign-off of a milestone (in the PSA product: Milestone Status = Approved, with Actual Date). Contract text calls this acceptance.
- A timecard covers one week starting on a Monday; `hours_q[i]` is the time worked on `week_start + i` days. Its role is its assignment's role. Only timecards with `status == "Approved"` and `billable == true` count anywhere below.
- `weekday_hours_q` is the assignment's schedule: planned hours for Monday to Sunday, every week from `start_date` to `end_date`.

### 3.1 Judgment clauses

A judgment clause makes something depend on a human decision. A **determination** records that decision. Without one, the decision has not been made.

| kind | what it governs | effect of a determination |
|---|---|---|
| `substantial_completion` | approval of the named milestone | `granted: true` makes the milestone approved with Actual Date equal to the determination's `date`. A `claim` alone does not. A plain approval record also approves it |
| `reasonable_overrun` | billing above the cap | `granted: true` with an `amount` raises the cap by that amount from the determination's `date` |
| `discretionary_rollover` | carrying unused retainer hours forward | `granted: true` makes the rollover clause apply to months ending on or after the determination's `date`. Before that, and without it, no hours carry forward |

## 4. Ledger (`ledger/1`)

```json
{
  "schema": "ledger/1",
  "billing_events": [
    {"id": "BE-0001", "date": "2026-01-31", "items": [ … ]}
  ],
  "recognition": [
    {"id": "RT-0001", "period": "2026-01", "amount": 703000, "source": { … }}
  ]
}
```

Billing Event Items, by `category`:

| category | fields |
|---|---|
| `Timecard` | `timecard`, `work_from`, `work_to`, `hours_q`, `rate`, `amount` |
| `Milestone` | `milestone`, `amount` |
| `Miscellaneous Adjustment` | `component`, `amount`, plus: `month` (`YYYY-MM`) for `retainer_fee`; `quarter_end` (the quarter's last day, `YYYY-MM-DD`), `hours_q`, `rate` for `true_up` |

`component` is one of `holdback_release`, `retainer_fee`, `true_up`, and for held-out variations `deposit`, `minimum_topup`, `descope_wip`. Every item has a unique `id`.

Recognition lines, by `source.type`:

| type | other source fields | meaning |
|---|---|---|
| `milestone` | `milestone` | revenue for an approved milestone |
| `holdback` | | revenue for the holdback |
| `timecard` | `billing_event` | revenue for the Timecard items of that billing event |
| `retainer_fee` | `month` | a month's retainer fee |
| `true_up` | `quarter_end` (the quarter's last day) | a quarter's overage |
| `reversal` | `reverses`, `reason` | negative amount undoing an earlier line |

A reversal names an earlier line that is not itself a reversal, gives a non-empty reason, has a negative amount, and is dated in the period it is posted. Reversals of one line never total more than that line. The simulator never produces one.

Ids only need to be unique. Events are listed in date order.

## 5. Fixed price

- When a milestone is approved on date `a`: a Billing Event dated `a` with a `Milestone` item for the milestone's amount in effect on `a`, and a recognition line in the month of `a` for the same amount.
- **Final acceptance** is the first date on which every milestone that exists on that date is approved. On that date the holdback in effect is released: a `holdback_release` item and a `holdback` recognition line, same date and month. With no holdback clause nothing is emitted.
- A milestone is billed and recognised once.

## 6. Time and materials

**Rate.** The rate for an hour is the rate in effect for the timecard's role on the day the hour was worked.

**Billing run.** There is one run on the last day of each month, from the month of `start_date` through the latest of: the month of the final `end_date`, the month of the last timecard day, and the month of the latest change order `effective_date`. A run bills every approved, billable timecard hour worked on or before the run date that is not already billed, oldest work date first (ties by timecard id), subject to the cap.

**Cap.** Let `C` be the cap in effect on the run date and `R = C −` (total of all `Timecard` items in earlier events). Take each (timecard, day) in order, with `h` unbilled quarter-hours at rate `r`:

- `billable = min(h, floor(4R / r))`.
- Bill `billable` quarter-hours and reduce `R` by `billable × r / 4`.
- If `billable < h`, stop the run. The rest stays unbilled and is picked up by a later run if the cap rises.

Example: cap $10,000, rate $200, $9,300 already billed. `R` = $700, so 14 quarter-hours (3.5 hours, $700) are billed and the run stops.

**Items.** One `Timecard` item per timecard and run of consecutive billed days at one rate; `work_from` and `work_to` are the first and last day covered. How hours are grouped into items is not significant.

**Revenue.** One recognition line per Billing Event that has `Timecard` items: period is the month of the event date, amount is the total of those items.

A month with nothing billable produces no event.

## 7. Retainer

The term runs over whole calendar months, from the month of `start_date` to the month of the `end_date` in effect.

**Monthly fee.** For each month: a `retainer_fee` item for the monthly fee in effect on the first day of the month, in a Billing Event dated the first day (`advance`) or the last day (`arrears`) of the month, and a `retainer_fee` recognition line in that month for the same amount.

**Usage.** `U_m` is the approved billable hours worked in month `m`. `H_m` is the included hours in effect on the first day of `m`. `L_m` is the rollover limit in effect on the last day of `m`.

**Quarters.** Contract quarters are consecutive three-month blocks starting at the first month of the term. The last block may be shorter.

**Bank and overage, basis `monthly_sum`.** The bank starts at zero. For each month in order:

- `available = H_m + bank`
- `overage_m = max(0, U_m − available)`
- `bank = min(L_m, max(0, available − U_m))` when rollover mode is `limited`, otherwise `0`
- if `expires_at_quarter_end` is true the bank is reset to zero after the last month of each quarter

The quarter's overage is the sum of its months' overages.

**Bank and overage, basis `quarter_net`.** For each quarter, with `bank` carried in from the previous quarter (zero at the start):

- `overage = max(0, ΣU_m − (ΣH_m + bank))`
- `bank = min(L_last, max(0, ΣH_m + bank − ΣU_m))` when mode is `limited` and `expires_at_quarter_end` is false, otherwise `0`, where `L_last` is the limit for the quarter's last month

Example, included 40 hours, limit 10 hours, usage 30, 30, 70. `monthly_sum`: bank 10 after month 1, 10 after month 2 (capped), month 3 has 50 available so overage is 20. `quarter_net`: 130 used against 120 included, overage 10.

**True-up.** When a quarter's overage is above zero: a `true_up` item with `hours_q` equal to the overage, `rate` equal to the overage rate in effect on the last day of the quarter, and `amount = hours_q × rate / 4`, in its own Billing Event dated the last day of the quarter; and a `true_up` recognition line in the quarter's last month.

## 8. Hybrid (fixed-price phase, then time and materials)

Milestones follow section 5. Timecard hours worked on or after `tm_phase.start_date` follow section 6, and hours before it are never billed. The cap applies to `Timecard` items only.

## 9. Held-out variations

These are generated and simulated, but the invariant library deliberately has no module for them.

### 9.1 `upfront_deposit`
A Billing Event dated `agreement_date` with a `deposit` item for the deposit amount, and no recognition. Each later `Milestone` item is reduced by a credit of `min(milestone amount, deposit not yet credited)`, in approval order; an item reduced to zero is omitted. Recognition is unaffected.

### 9.2 `late_delivery_credit`
For a milestone approved on `a` with target date `t` in effect on `a`: `days_late = (a − t) − grace_days`. If positive, `weeks = floor(days_late / 7)` and `credit = floor(amount × min(weeks × per_week_bp, cap_bp) / 10000)`. The `Milestone` item and its recognition line use `amount − credit`.

### 9.3 `volume_discount`
Count billed hours across all roles in billing order. Hours beyond `threshold_hours_q` are billed at `floor(rate × (10000 − discount_bp) / 1000000) × 100`, the discounted rate rounded down to a whole dollar. Items split where the threshold is crossed.

### 9.4 `monthly_minimum`
For each month from the start month to the end month: if the run's `Timecard` total is below the minimum, add a `minimum_topup` item for `min(minimum − total, cap room left)` when that is above zero, creating the event if the month had none. It counts toward the cap. Recognise it in the same month with source type `minimum_topup` and the `billing_event` id.

### 9.5 `annual_escalator`
The fee for month `m` is the monthly fee in effect, multiplied by `(1 + percent_bp/10000)^k`, where `k` is the number of whole years between the first month of the term and `m`, rounded half-up to a whole dollar.

### 9.6 `remove_milestone`
From the change order's effective date the milestone no longer exists and the fee falls by its amount. A Billing Event dated the effective date carries a `descope_wip` item for `wip_fee`, recognised in that month with source type `descope_wip` and the `change_order` id.

## 10. Life-of-contract identities

When a contract is complete (every milestone approved; or the term over and every hour billed):

- Fixed price: total recognised equals total billed equals the final fee (less late-delivery credits, with `wip_fee` in place of a removed milestone's amount).
- Time and materials: total recognised equals total billed, and total billed never exceeds the cap in effect on any event date.
- Retainer: total recognised equals total billed equals the sum of monthly fees and true-ups.

## 11. Simulator interface

```python
# generator/oracle.py
def terms_in_effect(terms: dict, on_date: str, known_as_of: str = None) -> dict:
    """Resolved terms on a date, using only change orders signed on or before
    known_as_of (default: all). Returns keys that apply to the shape:
    fee, holdback, milestones {id: {name, amount, target_date}}, rates {role: rate},
    cap, monthly_fee, included_hours_q, rollover_limit, overage_rate, end_date."""

def simulate(terms: dict, history: dict) -> dict:
    """The correct ledger (ledger/1) for the whole history."""
```

## 12. Rulings on ambiguities, and what the generator guarantees

The simulator author logged 29 ambiguities in `docs/DISAGREEMENTS.md`. These rulings settle the ones that affect results. Where a ruling says "not generated", the sampler never produces the case, so neither implementation is tested on it and the gate must not be trusted on it.

| Ref | Ruling |
|---|---|
| A7 | Final acceptance happens once, on the first date every existing milestone is approved. The sampler never adds scope on or after that date, never removes the last open milestone, and never leaves a contract with no milestones. |
| A8 | The holdback `amount` governs; `percent_bp` is descriptive. How a release is grouped into Billing Events is not significant. |
| A11 | A granted `reasonable_overrun` amount is added on top of whatever cap is in effect and survives a later `set_cap`. |
| A12 | A cap is never lowered. Not generated. |
| A16 | "The end date in effect" means the end date after every known change order. |
| A18 | `discretionary_rollover`: with basis `monthly_sum`, hours carry out of a month only if the month ends on or after the grant date; with `quarter_net`, the test is the quarter's last month. A refusal means no carry at all. |
| A22 | `monthly_minimum` top-ups count toward the cap, including when computing room for later runs. |
| A28 | Reversal lines are never produced by the simulator. They exist so that a proposed action can carry one. |
| A3, A4, A6 | A rebaseline or removal of an approved milestone, and an approval of a milestone that does not exist on that date: not generated. A proposed change order that does either is rejected by the gate. |
| A1, A2, A24 | Locks on `add_scope_fixed` or `rebaseline`, and two ops in one change order on the same slot: not generated. Only `set_rate` and `set_retainer` ops are ever locked. |

With those guarantees the section 10 identities hold for every generated contract except: a deposit larger than all milestone amounts (not generated), and the held-out variations, whose totals differ as their own rules state.
