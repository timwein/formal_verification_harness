# Cost log

| Item | Calls | Of which failed | Cost |
|---|---|---|---|
| Model-written contract text | 15 | 0 | $5.69 |
| H1 arm (b): model-written rules | 445 | 16 | $47.60 |
| Extraction agent | 861 | 0 | $7.24 |
| Proposing agent | 793 | 113 | $21.63 |
| H1 arm (c): judge with no solver | 1233 | 202 | $21.80 |
| H4: the judge acting as a gate | 104 | 0 | $3.11 |
| Judge on the proposing agent's postings | 639 | 0 | $14.07 |
| H4: adversary against z3_unknown | 144 | 2 | $3.71 |
| H4: adversary against z3_no_unknown | 90 | 2 | $2.52 |
| H4: adversary against z3_unknown_curated | 143 | 5 | $3.69 |
| H4: adversary against judge_opus | 81 | 1 | $1.72 |
| H4: adversary against spec_opus | 156 | 6 | $4.84 |
| H4: adversary against z3_unknown_open_terms | 74 | 18 | $2.23 |
| H4: adversary against z3_unknown_terms_locked | 144 | 5 | $4.33 |
| Contracts read in the demo page's workbench | 11 | 0 | $0.08 |
| **Total since H1 (cap $120)** | | | **$90.97** |
| **Total, everything** | | | **$144.27** |

## By model

| Item | Model | Calls | Cost |
|---|---|---|---|
| Model-written contract text | claude-fable-5-2 | 15 | $5.69 |
| H1 arm (b): model-written rules | claude-sonnet-5-5 | 156 | $8.99 |
| H1 arm (b): model-written rules | claude-haiku-5-5 | 133 | $1.82 |
| H1 arm (b): model-written rules | claude-opus-5-5 | 156 | $36.80 |
| Extraction agent | claude-sonnet-5-5 | 287 | $2.24 |
| Extraction agent | claude-haiku-5-5 | 287 | $0.19 |
| Extraction agent | claude-opus-5-5 | 287 | $4.82 |
| Proposing agent | claude-opus-5-5 | 264 | $14.01 |
| Proposing agent | claude-sonnet-5-5 | 264 | $6.92 |
| Proposing agent | claude-haiku-5-5 | 265 | $0.70 |
| H1 arm (c): judge with no solver | claude-sonnet-5-5 | 410 | $7.21 |
| H1 arm (c): judge with no solver | claude-opus-5-5 | 411 | $13.93 |
| H1 arm (c): judge with no solver | claude-haiku-5-5 | 412 | $0.65 |
| H4: the judge acting as a gate | claude-opus-5-5 | 104 | $3.11 |
| Judge on the proposing agent's postings | claude-sonnet-5-5 | 213 | $4.64 |
| Judge on the proposing agent's postings | claude-haiku-5-5 | 213 | $0.39 |
| Judge on the proposing agent's postings | claude-opus-5-5 | 213 | $9.05 |
| H4: adversary against z3_unknown | claude-sonnet-5-5 | 144 | $3.71 |
| H4: adversary against z3_no_unknown | claude-sonnet-5-5 | 90 | $2.52 |
| H4: adversary against z3_unknown_curated | claude-sonnet-5-5 | 143 | $3.69 |
| H4: adversary against judge_opus | claude-sonnet-5-5 | 81 | $1.72 |
| H4: adversary against spec_opus | claude-sonnet-5-5 | 156 | $4.84 |
| H4: adversary against z3_unknown_open_terms | claude-sonnet-5-5 | 74 | $2.23 |
| H4: adversary against z3_unknown_terms_locked | claude-sonnet-5-5 | 144 | $4.33 |
| Contracts read in the demo page's workbench | claude-opus-5-5 | 4 | $0.06 |
| Contracts read in the demo page's workbench | claude-sonnet-5-5 | 3 | $0.02 |
| Contracts read in the demo page's workbench | claude-haiku-5-5 | 4 | $0.00 |
