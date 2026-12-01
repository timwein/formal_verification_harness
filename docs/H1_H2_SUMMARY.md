# H1 and H2 on one page

Test partition of `data/v1`, in-library contracts: 24 contracts, 96 planted wrong postings and 177 correct ones. Every number comes from `experiments/results/h1/h1_results.json`; the full write-up is `H1_H2_RESULTS.md` and the tables are `experiments/results/h1/H1_H2_TABLES.md`. Rebuild both charts with `make h1` (no model calls).

## The questions

- **H1 (reconstruction).** Can a general model, given only a contract's text and a public summary of the revenue rules, write checks as good as the hand-built rule library?
- **H2 (model-swap slope).** Does the library's lead shrink as the model gets stronger?

## H1: what each approach caught

![Planted errors caught and correct postings wrongly rejected, by approach](charts/h1_catch_and_false_alarms.svg)

- **Yes, at two of three tiers.** Rules written by Sonnet 5.5 and Opus 5.5 caught every planted error, against 88% for the curated library. Their cost was false alarms: 5% for Sonnet (2% to 9% across seeds) and 1% for Opus.
- **The library never wrongly rejected a correct posting.** Its misses at the brief and curated levels are all understatements or omissions, which the exact level's extra rules catch (99%).
- **A judge with no solver did as well as model-written rules** (99% caught at every tier, 1% to 5% false alarms), on one seed.
- **Haiku 5.5 did not come close** when writing rules: 33% false alarms.

The stop rule fixed beforehand (catch rate within 10 points of the curated library, false alarms at most 5%, unanswered at most 10%) triggered for Sonnet and Opus.

## H2: the library's lead by model tier

![Share of decisions right by model tier, against the rule library](charts/h2_decisions_right_by_tier.svg)

| Model that writes the rules | Decisions right | Curated library's lead | Exact library's lead |
|---|---|---|---|
| Haiku 5.5 | 66% (59 to 74) | +30 points | +34 |
| Sonnet 5.5 | 97% (94 to 98) | −1 | +3 |
| Opus 5.5 | 99% | −4 | 0 |

The lead closes between Haiku and Sonnet (31 points) and is gone at Opus. Model-written rules cost about 6 to 24 cents a contract.

## What limits the result

- **The contract text is close to a spec in plain English.** With the sentences that say when revenue is earned removed, Opus held (99% caught, 1% false alarms) and Sonnet slipped to 8% false alarms, which fails the stop rule. No real contract has been run.
- **Outside the library's coverage the models over-block.** On the 12 held-out contracts the library answers UNKNOWN on everything; Sonnet and Opus caught 97% and 100% of errors but wrongly rejected about a quarter of correct postings.
- **Only postings were tested.** Schedules, change orders and re-plans proved over every future were not part of H1.
- **Seeds.** Model-written rules ran on three seeds; the judge on one.
- **All models are from one family,** so a blind spot they share is not controlled for.

## What it means for the product claim

Owning the rule library is not a durable advantage on contracts like these: a current model rebuilds it per contract for cents. What the later experiments point to instead is what a model cannot supply for itself: confirmed terms and a signature on a change order (`M3_TO_H5_RESULTS.md`, H4), and an answer of "a person must decide" where the rules run out.
