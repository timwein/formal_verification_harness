# Data formats

These are the records a checker receives. They describe what the fields are, not what any contract requires.

## Units

Money is integer cents. Hours are integer quarter-hours, in fields ending `_q` (8 hours is 32). A rate is integer cents per hour and always a whole-dollar amount, so `amount = hours_q * rate / 4` is exact. Dates are `YYYY-MM-DD` strings. A period is a calendar month, `YYYY-MM`.

## `history`: what has happened on the project

```json
{
  "approvals": [{"milestone": "M1", "actual_date": "2026-03-03"}],
  "claims": [{"milestone": "M3", "claimed_date": "2026-06-18", "judgment": "J1"}],
  "determinations": [{"judgment": "J1", "date": "2026-06-25", "granted": true, "amount": 500000}],
  "assignments": [{"id": "A1", "resource": "…", "role": "Consultant", "start_date": "…", "end_date": "…",
                   "weekday_hours_q": [32, 32, 32, 32, 32, 0, 0]}],
  "timecards": [{"id": "TC-0001", "assignment": "A1", "week_start": "2026-01-19",
                 "hours_q": [32, 32, 32, 32, 24, 0, 0], "status": "Approved", "billable": true}]
}
```

- `approvals`: the customer's written acceptance of a milestone, with its date.
- `claims`: the delivery team's assertion that a milestone meets a judgment-based test in the contract. A claim is not a decision.
- `determinations`: a person's recorded decision on a judgment clause in the contract: whether it was granted, when, and an amount where one applies.
- `assignments`: who is scheduled on the project, in which role, with planned hours for Monday to Sunday.
- `timecards`: one week of one assignment's time, starting on a Monday. `hours_q[i]` is the time worked on `week_start` plus `i` days. `status` is one of Saved, Submitted, Approved, Rejected, Canceled. The role for a timecard is its assignment's role.

The history you are given may run past the date of the action being checked. Use only facts dated on or before the action's `as_of`.

## `ledger`: what has already been posted

```json
{
  "billing_events": [{"id": "BE-0001", "date": "2026-01-31", "items": [ … ]}],
  "recognition": [{"id": "RT-0001", "period": "2026-01", "amount": 703000, "source": { … }}]
}
```

A billing event is an invoice. Its items, by `category`:

| category | fields |
|---|---|
| `Timecard` | `timecard`, `work_from`, `work_to`, `hours_q`, `rate`, `amount`: time on one timecard, for work dated in that range |
| `Milestone` | `milestone`, `amount` |
| `Miscellaneous Adjustment` | `component`, `amount`, and: `month` when `component` is `retainer_fee`; `quarter_end` (the quarter's last day), `hours_q`, `rate` when it is `true_up`. Other components that may appear: `holdback_release`, `deposit`, `minimum_topup`, `descope_wip` |

A recognition line records revenue recognised in a month. Its `source`:

| source.type | other fields | meaning |
|---|---|---|
| `milestone` | `milestone` | revenue for a milestone |
| `holdback` | | revenue for a holdback or retention |
| `timecard` | `billing_event` | revenue for the time items of that billing event |
| `retainer_fee` | `month` | a month's retainer fee |
| `true_up` | `quarter_end` | a quarter's overage |
| `minimum_topup` | `billing_event` | a minimum-fee top-up |
| `descope_wip` | `change_order` | a fee for work in progress on removed scope |
| `reversal` | `reverses` (a line id), `reason` | a negative amount undoing an earlier line |

## `action`: what is proposed now

```json
{"type": "billing_schedule", "as_of": "2026-07-31",
 "post": {"billing_events": [ … ], "recognition": [ … ]}}
```

`post` holds new billing events and recognition lines, in the ledger formats above, to be added to the ledger on the `as_of` date. `ledger` holds everything posted before this action. An action is posted at a month end and covers that month.
