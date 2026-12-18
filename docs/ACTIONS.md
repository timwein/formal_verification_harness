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

The contract word is "change order"; the PSA record is a Change Request.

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

The change-order format from `SEMANTICS.md` section 2.2. Its `effective_date` may not be earlier than `as_of`.

A change order in an action is a proposal. Nobody has signed it, so it is not in force, and the gate (from version 0.2) treats it in one of two ways:

- **With nothing to post** (`post` is empty): the gate reads the contract with the proposal applied and proves the schedule or plan against it. A PASS carries a **conditional certificate**: `kind` is `conditional`, `conditions` says the certificate holds only if the change order is signed exactly as written, and `change_order` gives its id and hash. A conditional certificate clears nothing to be posted.
- **With entries to post**: the verdict is `UNKNOWN`, reason `unsigned`, and nothing is proved. An agent cannot post under an amendment it wrote itself. Once the change order is signed it belongs in the terms (`change_orders`, with its `signed_date`), and postings under it are checked like any others.

Before version 0.2 the gate treated a proposed change order as in force for the action's own postings. An adversarial agent used that to get three wrong postings certified (`docs/M3_TO_H5_RESULTS.md`, H4): each proof was sound, and the amendment had never been agreed. `gate.check(..., trust_proposed_change_order=True)` keeps the old behaviour so that experiment's earlier arms can be rerun as they were.

## `plan`: who is scheduled to work

`assignments` uses the assignment format from `SEMANTICS.md` section 3 and replaces the recorded assignments for the purpose of the check.

## What the gate proves

For `post`, each obligation is about the ledger with the action applied: every value is known.

For `schedule` and `plan`, each obligation must hold in **every admissible future**:

- each milestone not yet approved may be approved on any later date, in any order, or never;
- a milestone added or re-baselined by a change order is not approved before that change takes effect;
- each assigned person logs between zero and their scheduled hours in every period, and every approved hour is billed at the rate in effect on the day it is worked.

These assumptions are written into every certificate. A counterexample for a forward obligation is one specific future in which the rule breaks.

## `provenance`: where the terms came from

Not part of the action: a fifth, optional input to `gate.check(terms, history, ledger, action, provenance=...)`, and the `provenance` field of a request to `gate/api.py`.

```json
{"source": "model_read", "model": "claude-opus-5-5", "text_sha256": "…", "prompt_sha256": "…",
 "read_at": "2026-12-01T10:12:00", "edited_after_read": false,
 "confirmed": {"by": "Dana Whitfield", "at": "2026-12-01T10:15:00Z", "terms_sha256": "…", "open_findings": 0}}
```

- `source` is `typed` (a person entered the terms), `generated` (the data generator's answer key) or `model_read` (a model read them from contract text).
- `confirmed` names the person who confirmed the terms and the hash of the terms they confirmed.

What the gate does with it:

- Terms a model read, or terms from a source it does not recognise, are refused until confirmed: `UNKNOWN`, reason `unconfirmed`, nothing proved.
- A confirmation counts only for the exact terms it names. If the terms have changed since, by anyone, the verdict is `UNKNOWN`, reason `unconfirmed`.
- Every certificate carries the record under `terms`: the hash, the source, the model and text hash if a model read them, whether they were edited afterwards, and who confirmed them and when. With no `provenance` the certificate says `"source": "not stated"`.

The name is whatever the caller supplies. The gate records it and does not authenticate it; the certificate says so (`"identity": "as entered; not authenticated"`).

## Verdict (`verdict/1`)

| result | reason | meaning |
|---|---|---|
| `PASS` | | every obligation proved; `certificate` is present. If its `kind` is `conditional`, it clears nothing to be posted |
| `FAIL` | `violation` | at least one obligation is violated; see `counterexamples` |
| `FAIL` | `malformed` | the action cannot be interpreted (duplicate ids, entries dated after `as_of`, and so on) |
| `UNKNOWN` | `unconfirmed` | the terms were read by a model, or changed after they were confirmed, and no named person has confirmed them as they stand |
| `UNKNOWN` | `unsigned` | the action posts entries under a change order it proposes itself |
| `UNKNOWN` | `uncovered` | the contract or action uses a clause or operation the library has no rule for |
| `UNKNOWN` | `judgment` | the answer depends on a decision only a person can make; `unknown.judgment` gives the question |
| `UNKNOWN` | `solver` | the prover could not decide |

The checks run in this order: malformed, unconfirmed, unsigned, uncovered, then the proofs. Every date the gate orders by (the as-of date, a change order's signed and effective dates, a schedule entry's date) must be a calendar date written `YYYY-MM-DD`; anything else is malformed. A change order in the terms with no such signed date is never read as signed.

A certificate (`certificate/2`) lists each obligation with the hash of a self-contained SMT-LIB script that is unsatisfiable exactly when the obligation holds, the library fingerprint, hashes of all four inputs, the assumptions, where the terms came from and who confirmed them (`terms`), and whether it is conditional on a change order being signed (`kind`, `conditions`). Pass `keep_smt2=True` to `gate.check` to get the scripts themselves, which any SMT solver can re-run.
