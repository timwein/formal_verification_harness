# Actions (`action/1`)

An action is what an agent proposes on a project on one date. The gate checks it against the contract terms known on that date, the recorded facts, and the ledger already posted. Formats for terms, history and ledger are in `SEMANTICS.md`.

```json
{
  "schema": "action/1",
  "action_id": "TM-0004@2026-07-31",
  "contract_id": "TM-0004",
  "type": "billing_schedule",
  "as_of": "2026-07-31",
  "post": {"billing_events": [ … ], "recognition": [ … ]},
  "schedule": [ … ],
  "change_order": { … },
  "plan": {"assignments": [ … ]}
}
```

`type` is one of:

| type | what it proposes | parts used |
|---|---|---|
| `billing_schedule` | Billing Events and recognition lines to post now, and optionally a forward schedule | `post`, `schedule` |
| `change_request` | a change order to the contract, with any entries to post and a revised forward schedule or plan | `change_order`, `post`, `schedule`, `plan` |
| `replan` | a revised delivery plan with no change to the contract | `plan`, `schedule` |

The contract word is "change order"; the Certinia record is a Change Request.

## `post`: entries to post now

`billing_events` and `recognition` use the ledger formats in `SEMANTICS.md` section 4. Every Billing Event must be dated on or before `as_of`, every recognition period must be on or before the month of `as_of`, and every id must be new.

## `schedule`: entries that fire later

```json
{"id": "S3", "kind": "recognition", "component": "milestone", "milestone": "M3",
 "amount": 4000000, "when": {"on": "approval", "milestone": "M3"}}
```

- `kind` is `billing` or `recognition`.
- `component` is `milestone` (with `milestone`), `holdback`, or `retainer_fee` (with `month`).
- `when` is the trigger:
  - `{"on": "approval", "milestone": "M3"}` fires when that milestone is approved, if it ever is.
  - `{"on": "final_acceptance"}` fires once every milestone is approved.
  - `{"on": "date", "date": "2026-07-31"}` fires on that date whatever has happened. The date must be after `as_of`.

A schedule, when present, is taken to be the whole forward schedule for the contract.

## `change_order`: a proposed amendment

The change-order format from `SEMANTICS.md` section 2.2. The gate reads the contract with the proposal applied. Its `effective_date` may not be earlier than `as_of`.

## `plan`: who is scheduled to work

`assignments` uses the assignment format from `SEMANTICS.md` section 3 and replaces the recorded assignments for the purpose of the check.

## What the gate proves

For `post`, each obligation is about the ledger with the action applied: every value is known.

For `schedule` and `plan`, each obligation must hold in **every admissible future**:

- each milestone not yet approved may be approved on any later date, in any order, or never;
- a milestone added or re-baselined by a change order is not approved before that change takes effect;
- each assigned person logs between zero and their scheduled hours in every period, and every approved hour is billed at the rate in effect on the day it is worked.

These assumptions are written into every certificate. A counterexample for a forward obligation is one specific future in which the rule breaks.

## Verdict (`verdict/1`)

| result | reason | meaning |
|---|---|---|
| `PASS` | | every obligation proved; `certificate` is present |
| `FAIL` | `violation` | at least one obligation is violated; see `counterexamples` |
| `FAIL` | `malformed` | the action cannot be interpreted (duplicate ids, entries dated after `as_of`, and so on) |
| `UNKNOWN` | `uncovered` | the contract or action uses a clause or operation the library has no rule for |
| `UNKNOWN` | `judgment` | the answer depends on a decision only a person can make; `unknown.judgment` gives the question |
| `UNKNOWN` | `solver` | the prover could not decide |

A certificate lists each obligation with the hash of a self-contained SMT-LIB script that is unsatisfiable exactly when the obligation holds, the library fingerprint, hashes of all four inputs, and the assumptions. Pass `keep_smt2=True` to `gate.check` to get the scripts themselves, which any SMT solver can re-run.
