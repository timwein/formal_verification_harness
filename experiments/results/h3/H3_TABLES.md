# H3: library growth

Fixed test set: 36 contracts, 272 correct month-end postings (162 on contracts whose terms the finished library covers).
Order chosen on the 84 dev contracts. Library level: curated.

## Units added most-needed-first

| Step | Unit added | Dev postings needing it | Test certification rate | Gain | Test contracts fully certified | Values to confirm | Rules |
|---|---|---|---|---|---|---|---|
| 1 | Retainer: monthly fee and included hours | 290 | 0.0% | +0.0 pts | 0% | 3 | RT-1, RT-2, RT-4, RT-5, SH-1, SH-2 |
| 2 | Retainer: rollover | 290 | 0.0% | +0.0 pts | 0% | 2.8 | RT-1, RT-2, RT-4, RT-5, SH-1, SH-2 |
| 3 | Retainer: true-up | 290 | 19.5% | +19.5 pts | 11% | 2 | RT-1, RT-2, RT-4, RT-5, SH-1, SH-2 |
| 4 | Time and materials: rate card and cap | 188 | 34.9% | +15.4 pts | 22% | 8.4 | SH-1, SH-2, TM-1, TM-2, TM-3, TM-4 |
| 5 | Fixed price: fee and milestones | 102 | 36.4% | +1.5 pts | 25% | 10.1 | FP-1, FP-2, FP-3, FP-4, FP-5, SH-1, SH-2, SH-3 |
| 6 | Retainer change: fee or hours | 85 | 37.5% | +1.1 pts | 28% | 3.8 | none of its own |
| 7 | Time and materials change: rates | 82 | 41.5% | +4.0 pts | 36% | 11.8 | none of its own |
| 8 | Retainer: judgment clause | 51 | 41.5% | +0.0 pts | 36% | 1 | none of its own |
| 9 | Fixed price: holdback | 50 | 43.0% | +1.5 pts | 36% | 2 | FP-5 |
| 10 | Fixed price change: re-baseline | 41 | 44.1% | +1.1 pts | 39% | 5.6 | none of its own |
| 11 | Retainer change: overage rate | 35 | 44.1% | +0.0 pts | 39% | 3 | none of its own |
| 12 | Retainer change: rollover limit | 35 | 45.6% | +1.5 pts | 42% | 3.5 | none of its own |
| 13 | Time and materials: judgment clause | 34 | 45.6% | +0.0 pts | 42% | 1 | none of its own |
| 14 | Time and materials change: cap | 34 | 47.4% | +1.8 pts | 44% | 4 | none of its own |
| 15 | Fixed price change: added scope | 30 | 52.9% | +5.5 pts | 56% | 6.4 | none of its own |
| 16 | Fixed price change: term extension | 26 | 53.7% | +0.7 pts | 58% | 3 | none of its own |
| 17 | Retainer change: term extension | 18 | 56.2% | +2.6 pts | 61% | 3 | none of its own |
| 18 | Fixed price: judgment clause | 13 | 59.6% | +3.3 pts | 67% | 2 | none of its own |
| 19 | Time and materials change: term extension | 13 | 59.6% | +0.0 pts | 67% | 6 | none of its own |

## The same growth in other orders (test certification rate after k units)

| Units in library | Most needed first | Greedy on dev | Random orders: mean | Random: 10th to 90th percentile |
|---|---|---|---|---|
| 0 | 0.0% | 0.0% | 0.0% | 0.0% to 0.0% |
| 1 | 0.0% | 15.4% | 1.0% | 0.0% to 1.5% |
| 2 | 0.0% | 19.5% | 1.9% | 0.0% to 15.4% |
| 3 | 19.5% | 19.5% | 2.8% | 0.0% to 15.4% |
| 4 | 34.9% | 21.0% | 4.0% | 0.0% to 15.4% |
| 5 | 36.4% | 22.8% | 5.3% | 0.0% to 17.3% |
| 6 | 37.5% | 24.3% | 6.5% | 0.0% to 19.5% |
| 7 | 41.5% | 24.3% | 8.1% | 0.0% to 19.5% |
| 8 | 41.5% | 25.4% | 9.8% | 0.0% to 21.3% |
| 9 | 43.0% | 30.9% | 12.0% | 0.0% to 22.8% |
| 10 | 44.1% | 31.6% | 14.5% | 0.0% to 25.4% |
| 11 | 44.1% | 34.9% | 17.3% | 0.0% to 33.1% |
| 12 | 45.6% | 34.9% | 20.4% | 0.0% to 39.7% |
| 13 | 45.6% | 34.9% | 24.1% | 5.1% to 42.6% |
| 14 | 47.4% | 54.4% | 28.3% | 10.3% to 46.3% |
| 15 | 52.9% | 54.4% | 33.5% | 19.5% to 50.4% |
| 16 | 53.7% | 55.5% | 39.0% | 22.8% to 54.0% |
| 17 | 56.2% | 55.9% | 44.7% | 30.5% to 57.0% |
| 18 | 59.6% | 57.0% | 51.7% | 34.9% to 59.6% |
| 19 | 59.6% | 59.6% | 59.6% | 59.6% to 59.6% |

## The tail: what the finished library still cannot certify on the test set

No rules exist for these. The gain is an upper bound: it assumes the rules were written and were right.

| Missing from the library | Test postings blocked | Test contracts | Gain if written |
|---|---|---|---|
| contract shape 'hybrid' | 45 | 5 | +16.5 pts |
| clause 'annual_escalator' | 39 | 2 | +14.3 pts |
| clause 'upfront_deposit' | 11 | 2 | +4.0 pts |
| clause 'monthly_minimum' | 11 | 2 | +4.0 pts |
| clause 'volume_discount' | 4 | 1 | +1.5 pts |

## For comparison: a model-written spec per contract (H1 arm b)

| Model | Mean cost per contract |
|---|---|
| claude-haiku-5-5 | $0.01 |
| claude-opus-5-5 | $0.24 |
| claude-sonnet-5-5 | $0.06 |
