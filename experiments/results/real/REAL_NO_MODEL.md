# Real contracts: what can be checked without a model

Proposed answer keys from `experiments/real/keys.json`, written by a model reading each contract and **not confirmed by a person**. Delivery histories are made up. Made by `experiments/real_no_model.py`; no model calls.

## The proposed key against the contract text

| Contract | Key agrees with itself | Figures in the key not stated in the text | Amounts, percentages and dates in the text the key does not use |
|---|---|---|---|
| MCorp Consulting and Blue Shield of California, 2012 | yes | none | 14 (4 date, 9 money, 1 percent) |
| BlackLine Systems and Therese Tucker, 2026 | yes | end_date 2026-12-31 | 0 (none) |

## The gate on a made-up history under the proposed key

| Contract | Shape | Months posted | Billed | Certified: brief / curated / exact | Blocked | Sent to a person |
|---|---|---|---|---|---|---|
| MCorp Consulting and Blue Shield of California, 2012 | fixed price | 3 | $152,475 | 3 of 3 / 3 of 3 / 3 of 3 | 0 / 0 / 0 | 0 / 0 / 0 |
| BlackLine Systems and Therese Tucker, 2026 | time and materials | 5 | $94,500 | 5 of 5 / 5 of 5 / 5 of 5 | 0 / 0 / 0 | 0 / 0 / 0 |

The simulator and the gate share the proposed key here, so a certified month shows that the library has rules for this contract's terms. It does not show that the key is the right reading of the contract.

## The gate when told where the key came from

- **MCorp Consulting and Blue Shield of California, 2012:** UNKNOWN (unconfirmed). A model read these terms from the contract text and no person has confirmed them.
- **BlackLine Systems and Therese Tucker, 2026:** UNKNOWN (unconfirmed). A model read these terms from the contract text and no person has confirmed them.
