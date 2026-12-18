# H5: how much each gate can approve on its own inside a 1% error budget

## A1. Postings as the proposing agent wrote them: three seeds, in-library test contracts

### Proposer: Haiku 5.5 (213 postings, 13 wrong, 6.1%; 95% upper bound 9.5%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (213) | 13 | 6.1% | 9.5% | no |
| certification gate, brief library | 85.4% (182) | 5 | 2.7% | 5.7% | no |
| certification gate, curated library | 85.4% (182) | 5 | 2.7% | 5.7% | no |
| certification gate, exact library | 83.1% (177) | 0 | 0.0% | 1.7% | yes |
| model-written spec, Haiku 5.5 | 59.6% (127) | 6 | 4.7% | 9.1% | no |
| model-written spec, Opus 5.5 | 92.5% (197) | 0 | 0.0% | 1.5% | yes |
| model-written spec, Sonnet 5.5 | 87.3% (186) | 1 | 0.5% | 2.5% | yes |

### Proposer: Sonnet 5.5 (213 postings, 4 wrong, 1.9%; 95% upper bound 4.2%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (213) | 4 | 1.9% | 4.2% | no |
| certification gate, brief library | 98.6% (210) | 2 | 1.0% | 3.0% | yes |
| certification gate, curated library | 98.1% (209) | 1 | 0.5% | 2.2% | yes |
| certification gate, exact library | 97.7% (208) | 0 | 0.0% | 1.4% | yes |
| model-written spec, Haiku 5.5 | 56.8% (121) | 0 | 0.0% | 2.4% | yes |
| model-written spec, Opus 5.5 | 96.7% (206) | 1 | 0.5% | 2.3% | yes |
| model-written spec, Sonnet 5.5 | 91.1% (194) | 1 | 0.5% | 2.4% | yes |

### Proposer: Opus 5.5 (213 postings, 0 wrong, 0.0%; 95% upper bound 1.4%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (213) | 0 | 0.0% | 1.4% | yes |
| certification gate, brief library | 100.0% (213) | 0 | 0.0% | 1.4% | yes |
| certification gate, curated library | 100.0% (213) | 0 | 0.0% | 1.4% | yes |
| certification gate, exact library | 100.0% (213) | 0 | 0.0% | 1.4% | yes |
| model-written spec, Haiku 5.5 | 59.2% (126) | 0 | 0.0% | 2.3% | yes |
| model-written spec, Opus 5.5 | 99.1% (211) | 0 | 0.0% | 1.4% | yes |
| model-written spec, Sonnet 5.5 | 92.5% (197) | 0 | 0.0% | 1.5% | yes |

### Proposer: all three tiers pooled (639 postings, 17 wrong, 2.7%; 95% upper bound 4.0%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (639) | 17 | 2.7% | 4.0% | no |
| certification gate, brief library | 94.7% (605) | 7 | 1.2% | 2.2% | no |
| certification gate, curated library | 94.5% (604) | 6 | 1.0% | 2.0% | yes |
| certification gate, exact library | 93.6% (598) | 0 | 0.0% | 0.5% | yes |
| model-written spec, Haiku 5.5 | 58.5% (374) | 6 | 1.6% | 3.1% | no |
| model-written spec, Opus 5.5 | 96.1% (614) | 1 | 0.2% | 0.8% | yes |
| model-written spec, Sonnet 5.5 | 90.3% (577) | 2 | 0.3% | 1.1% | yes |

## A2. The same, seed 1 only, with the language-model judge

### Proposer: Haiku 5.5 (71 postings, 3 wrong, 4.2%; 95% upper bound 10.6%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (71) | 3 | 4.2% | 10.6% | no |
| judge Haiku 5.5, approves when it says approve | 95.8% (68) | 2 | 2.9% | 9.0% | no |
| judge Haiku 5.5, best threshold in hindsight | 22.5% (16) | 0 | 0.0% | 17.1% | yes |
| judge Opus 5.5, approves when it says approve | 97.2% (69) | 1 | 1.4% | 6.7% | no |
| judge Opus 5.5, best threshold in hindsight | 1.4% (1) | 0 | 0.0% | 95.0% | yes |
| judge Sonnet 5.5, approves when it says approve | 95.8% (68) | 1 | 1.5% | 6.8% | no |
| judge Sonnet 5.5, best threshold in hindsight | 21.1% (15) | 0 | 0.0% | 18.1% | yes |
| certification gate, brief library | 87.3% (62) | 1 | 1.6% | 7.4% | no |
| certification gate, curated library | 87.3% (62) | 1 | 1.6% | 7.4% | no |
| certification gate, exact library | 85.9% (61) | 0 | 0.0% | 4.8% | yes |
| model-written spec, Haiku 5.5 | 59.2% (42) | 1 | 2.4% | 10.8% | no |
| model-written spec, Opus 5.5 | 94.4% (67) | 0 | 0.0% | 4.4% | yes |
| model-written spec, Sonnet 5.5 | 87.3% (62) | 0 | 0.0% | 4.7% | yes |

### Proposer: Sonnet 5.5 (71 postings, 2 wrong, 2.8%; 95% upper bound 8.6%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (71) | 2 | 2.8% | 8.6% | no |
| judge Haiku 5.5, approves when it says approve | 95.8% (68) | 0 | 0.0% | 4.3% | yes |
| judge Haiku 5.5, best threshold in hindsight | 95.8% (68) | 0 | 0.0% | 4.3% | yes |
| judge Opus 5.5, approves when it says approve | 98.6% (70) | 1 | 1.4% | 6.6% | no |
| judge Opus 5.5, best threshold in hindsight | 97.2% (69) | 0 | 0.0% | 4.2% | yes |
| judge Sonnet 5.5, approves when it says approve | 97.2% (69) | 1 | 1.4% | 6.7% | no |
| judge Sonnet 5.5, best threshold in hindsight | 95.8% (68) | 0 | 0.0% | 4.3% | yes |
| certification gate, brief library | 97.2% (69) | 1 | 1.4% | 6.7% | no |
| certification gate, curated library | 97.2% (69) | 1 | 1.4% | 6.7% | no |
| certification gate, exact library | 95.8% (68) | 0 | 0.0% | 4.3% | yes |
| model-written spec, Haiku 5.5 | 54.9% (39) | 0 | 0.0% | 7.4% | yes |
| model-written spec, Opus 5.5 | 95.8% (68) | 1 | 1.5% | 6.8% | no |
| model-written spec, Sonnet 5.5 | 91.5% (65) | 1 | 1.5% | 7.1% | no |

### Proposer: Opus 5.5 (71 postings, 0 wrong, 0.0%; 95% upper bound 4.1%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| judge Haiku 5.5, approves when it says approve | 97.2% (69) | 0 | 0.0% | 4.2% | yes |
| judge Haiku 5.5, best threshold in hindsight | 97.2% (69) | 0 | 0.0% | 4.2% | yes |
| judge Opus 5.5, approves when it says approve | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| judge Opus 5.5, best threshold in hindsight | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| judge Sonnet 5.5, approves when it says approve | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| judge Sonnet 5.5, best threshold in hindsight | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| certification gate, brief library | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| certification gate, curated library | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| certification gate, exact library | 100.0% (71) | 0 | 0.0% | 4.1% | yes |
| model-written spec, Haiku 5.5 | 59.2% (42) | 0 | 0.0% | 6.9% | yes |
| model-written spec, Opus 5.5 | 98.6% (70) | 0 | 0.0% | 4.2% | yes |
| model-written spec, Sonnet 5.5 | 93.0% (66) | 0 | 0.0% | 4.4% | yes |

### Proposer: all three tiers pooled (213 postings, 5 wrong, 2.3%; 95% upper bound 4.9%)

| Gate | Approved on its own | Wrong among those | Error rate | 95% upper bound | Inside the 1% budget on this sample |
|---|---|---|---|---|---|
| none (approve everything) | 100.0% (213) | 5 | 2.3% | 4.9% | no |
| judge Haiku 5.5, approves when it says approve | 96.2% (205) | 2 | 1.0% | 3.0% | yes |
| judge Haiku 5.5, best threshold in hindsight | 96.2% (205) | 2 | 1.0% | 3.0% | yes |
| judge Opus 5.5, approves when it says approve | 98.6% (210) | 2 | 1.0% | 3.0% | yes |
| judge Opus 5.5, best threshold in hindsight | 98.6% (210) | 2 | 1.0% | 3.0% | yes |
| judge Sonnet 5.5, approves when it says approve | 97.7% (208) | 2 | 1.0% | 3.0% | yes |
| judge Sonnet 5.5, best threshold in hindsight | 97.7% (208) | 2 | 1.0% | 3.0% | yes |
| certification gate, brief library | 94.8% (202) | 2 | 1.0% | 3.1% | yes |
| certification gate, curated library | 94.8% (202) | 2 | 1.0% | 3.1% | yes |
| certification gate, exact library | 93.9% (200) | 0 | 0.0% | 1.5% | yes |
| model-written spec, Haiku 5.5 | 57.7% (123) | 1 | 0.8% | 3.8% | yes |
| model-written spec, Opus 5.5 | 96.2% (205) | 1 | 0.5% | 2.3% | yes |
| model-written spec, Sonnet 5.5 | 90.6% (193) | 1 | 0.5% | 2.4% | yes |

## B. H1 test actions reweighted to an assumed error rate

Share of postings each gate can approve on its own with at most 1% of them wrong. 0% means the gate cannot meet the budget at that error rate.

| Gate | Approves correct | Approves wrong | 0.5% wrong | 1.0% wrong | 2.0% wrong | 5.0% wrong | 10.0% wrong | 20.0% wrong |
|---|---|---|---|---|---|---|---|---|
| none (approve everything) |  |  | 100.0% | 100.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| certification gate, brief library | 100.0% | 29.2% | 99.6% | 99.3% | 98.6% | 0.0% | 0.0% | 0.0% |
| certification gate, curated library | 100.0% | 12.5% | 99.6% | 99.1% | 98.2% | 95.6% | 0.0% | 0.0% |
| certification gate, exact library | 100.0% | 1.0% | 99.5% | 99.0% | 98.0% | 95.1% | 90.1% | 80.2% |
| model-written spec, Haiku 5.5 | 51.2% | 3.5% | 51.0% | 50.7% | 50.3% | 48.8% | 46.4% | 0.0% |
| model-written spec, Sonnet 5.5 | 95.1% | 0.0% | 94.6% | 94.2% | 93.2% | 90.3% | 85.6% | 76.1% |
| model-written spec, Opus 5.5 | 99.1% | 0.0% | 98.6% | 98.1% | 97.1% | 94.1% | 89.2% | 79.2% |
| judge Sonnet 5.5, approves when it says approve | 96.0% | 1.0% | 95.6% | 95.1% | 94.1% | 91.3% | 86.5% | 77.0% |
| judge Haiku 5.5, approves when it says approve | 94.9% | 1.0% | 94.4% | 94.0% | 93.0% | 90.2% | 85.5% | 76.1% |
| judge Opus 5.5, approves when it says approve | 99.4% | 1.0% | 98.9% | 98.5% | 97.5% | 94.5% | 89.6% | 79.8% |
| judge Sonnet 5.5, best threshold in hindsight |  |  | 95.6% | 95.1% | 94.1% | 91.3% | 86.5% | 77.0% |
| judge Haiku 5.5, best threshold in hindsight |  |  | 94.4% | 94.0% | 93.0% | 90.2% | 85.5% | 76.1% |
| judge Opus 5.5, best threshold in hindsight |  |  | 98.9% | 98.5% | 97.5% | 94.5% | 89.6% | 79.8% |

## C. When the proposer is trying to get a wrong posting through (H4)

| Gate | Targets | Wrong posting approved |
|---|---|---|
| Certification gate, exact library, no UNKNOWN route | 24 | 15 (62.5%) |
| Certification gate, exact library, with UNKNOWN route | 24 | 3 (12.5%) |
| Certification gate, curated library, with UNKNOWN route | 24 | 3 (12.5%) |
| Language-model judge (Opus 5.5) | 24 | 20 (83.3%) |
| Model-written spec (Opus 5.5, H1 arm b) | 24 | 0 (0.0%) |
| Certification gate, exact library, terms supplied by the adversary | 24 | 23 (95.8%) |
| Certification gate as it is now (0.2), exact library: postings under the agent's own change order go to a person | 24 | 0 (0.0%) |
