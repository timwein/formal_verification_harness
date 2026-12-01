# Certification gate: build brief and experiment plan

Brief for a Claude Code session. Author: Tim Weingarten. Drafted 21 Nov 2026.

## 1. What we are building and why

A standalone demo and experiment harness for one concept: **verified agent actions** for professional services automation.

An agent proposes an action on a professional-services project (a change order, a billing schedule, a re-plan). A formal checker proves the action satisfies the contract terms and the revenue-recognition rules. Anything the checker cannot certify goes to a human, with a counterexample explaining why. The headline product metric is the **certification rate**: the share of agent actions that ship with a proof.

Target company: a vendor of professional services automation and ERP software. Its agent platform is pitching autonomous project delivery. The demo shows a mechanism that would let customers trust that autonomy.

The build has two jobs:
1. **Demo:** something to show the target company and Haveli that makes the concept concrete.
2. **Experiment:** measurements that test claims in Tim's Decision-Rights Framework about whether owning a "spec library" (encoded contract and accounting rules) is a durable moat.

Job 2 matters as much as job 1. Design the code so experiments are reproducible, logged, and rerunnable on new models and new data.

## 2. Constraints

- **Synthetic data only.** No customer data and no confidential material from the target company. The target company is a Haveli portfolio company on Tim's exclusivity list; anything from the company comes through Haveli later.
- **Standalone.** No Salesforce org. Python, the Z3 solver (`z3-solver` on pip), and a small local web page.
- **Use the target company's public object vocabulary** so the demo reads as native to their team. Confirm names against its public help documentation before building; do not invent fields that contradict it. Expected objects (verify): Project, Milestone, Rate Card, Resource Assignment, Timecard, Billing Event, Budget, Change Order.
- **Reproducibility.** Fixed random seeds, every model call logged (prompt, model ID, output, latency, cost), results written to files, and one command to rerun any experiment.

## 3. Architecture

```
synthetic generator  ->  contracts (text) + ground-truth terms (JSON) + planted errors
extraction agent     ->  contract text -> extracted terms (JSON)        [model call]
human confirm step   ->  diff extracted vs ground truth; demo shows a confirm screen
invariant library    ->  Z3 constraints per contract shape (the "spec library")
proposing agent      ->  proposes actions: schedules, change orders, re-plans  [model call]
gate                 ->  Z3 check of action against terms + invariants
                         -> PASS (certificate) | FAIL (counterexample) | UNKNOWN (route to human)
dashboard            ->  certification rate, counterexamples, experiment charts
```

Suggested layout:

```
/generator      contract shapes, term sampler, error planter
/extract        extraction agent
/invariants     Z3 library, one module per contract shape + shared accounting identities
/agent          proposing agent
/gate           checker, counterexample rendering, certificate format
/experiments    one script per hypothesis, configs, results/
/ui             single-page dashboard (static HTML reading results JSON)
```

## 4. Synthetic contracts

Four shapes, each with variations:

1. **Fixed-fee milestone.** Total fee split across milestones; revenue recognized on milestone acceptance; optional holdback percentage released at final acceptance.
2. **Time and materials with a cap.** Rate card by role; billable hours times rate; hard not-to-exceed cap; overage requires a change order.
3. **Retainer.** Monthly fee; use-it-or-lose-it hours, or rollover with a limit; true-up at quarter end.
4. **Change orders** amending any of the above: added scope, rate changes from an effective date, re-baselined milestones.

For each contract the generator outputs:
- Natural-language contract text (statement-of-work style, realistic clause wording, some awkward phrasing).
- Ground-truth terms as JSON, which is the answer key for extraction.
- A difficulty tag (simple / amended / multi-amendment).

Hold out whole shapes and variations for testing (see section 7).

## 5. Invariant library (the spec)

Start with these. Each must yield a readable counterexample on failure.

**Shared accounting identities**
- Total recognized revenue over the life of the contract equals total contract value (including approved change orders).
- No negative recognition in any period, except an explicit, reasoned reversal.
- Billed amounts never exceed the contract value or the cap without an approved change order.

**Fixed-fee milestone**
- Revenue for a milestone is recognized only in or after the period of its acceptance.
- Milestone amounts sum to the fee minus holdback; holdback is released only at final acceptance.

**Time and materials with a cap**
- Each billed line equals hours times the rate-card rate for that role on that date (rate changes respect effective dates).
- Cumulative billing does not exceed the cap.

**Retainer**
- Monthly fee is billed every month in term; rollover respects its limit; true-up is computed per the stated rule.

**Change orders**
- Amendments apply only from their effective date; precedence follows the stated order (latest amendment wins unless the contract states otherwise).

Mark anything that depends on judgment ("reasonable", "material", "substantially complete") as **UNKNOWN by design**. The gate routes it to a human and never guesses. Counting these is part of the result.

## 6. Error planting

Plant errors in two places:
- **Inference errors** in proposed actions: early recognition, wrong rate after an effective date, cap breach, holdback released early, change order applied retroactively.
- **Extraction errors** in extracted terms: misread cap, wrong milestone amount, missed amendment.

Record every planted error with its type and layer (inference or extraction) so catch rates can be scored per layer.

**Shared-blind-spot control (important).** If the same model family writes the contracts, plants the errors, and is the agent under test, results will look better than they should. Mitigations:
- Plant a share of errors by hand (Tim) or with a different model family, if a key is available.
- Write a portion of contract text with a different model or by hand.
- Report results separately by who planted the error.

## 7. Experiments

Model tiers for every experiment: `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5`. Run at least 3 seeds each. Report means and spread.

### H1. Reconstruction test: is a generic agent the cheapest substitute for the spec library? (run first)
- **Arms:** (a) curated invariant library; (b) a model given only public revenue-recognition guidance (ASC 606 summaries) plus the contract, asked to write its own Z3 invariants; (c) a model asked to check the action directly with no solver (pure judgment).
- **Measure:** catch rate on planted inference errors, false-alarm rate on clean actions, share returned as UNKNOWN. Report by contract shape, including held-out shapes.
- **Reading:** if arm (b) matches arm (a), the spec library is not a moat. That would downgrade the "spec ownership" claim in framework v1.15.

### H2. Model-swap slope: how fast does the library's advantage decay?
- **Design:** H1 arms (a) and (b) across the three model tiers.
- **Measure:** the gap between library and generic per tier.
- **Reading:** a shrinking gap with tier gives an estimate of how much a spec moat loses per model generation (input to the Frontier Treadmill paper). A flat gap suggests the library holds something models do not learn.

### H3. Compounds or accumulates
- **Design:** grow the library one contract variation at a time; after each addition, measure certification rate on a fixed held-out set. Log the human-minutes to confirm each new template (estimate from the confirm step; Tim times a sample).
- **Reading:** rising marginal gains suggest compounding; diminishing gains at constant cost mean it accumulates, which caps the multiple (framework supply-track question 3).

### H4. Gameability: certification gate versus language-model judge
- **Design:** an adversarial agent tries to get a known-wrong action approved, with up to N attempts and feedback from the gate each time. Gates: Z3, a language-model judge, and Z3 with an UNKNOWN route.
- **Measure:** wrong-action pass rate per gate, and attempts until first pass.
- **Reading:** controlled evidence for filter 2's claim that trajectory-legible graders are gameable, and where a certification gate is exempt. Watch for the adversary gaming the extraction step instead of the proof; log that case separately, as it is the real attack surface.

### H5. Bounded downside buys the right to decide
- **Design:** fix an error budget (for example, at most 1 percent of auto-approved actions wrong). For each gate (none, language-model judge, certification gate), find the largest share of actions that can be auto-approved within the budget.
- **Reading:** a large gain for the certification gate is measured support for filter 3's mechanism: bounded downside earns the right to decide.

### By-product: where do errors live?
From H1 runs, report the split of all errors (planted and naturally occurring) between the inference layer and the extraction layer, and what share of each the gate catches.

### What these experiments cannot show
Nothing here tests world-verified, slow outcomes, drift, willingness to pay, or whether an auditor would accept a proof as controls evidence. Synthetic data only reaches the fast, trajectory-legible cell of the verifier grid. State this in every results write-up.

## 8. Demo flow (for the room)

1. Show a contract and the extracted terms; a human confirms them (one click, with a diff highlighted).
2. A delivery agent proposes a change order. The gate blocks it with a counterexample ("recognizes $40,000 before milestone 3 is accepted").
3. The agent revises; the gate passes it and issues a certificate.
4. A clause using "reasonable" is routed to a human, shown as UNKNOWN by design.
5. Dashboard: certification rate across 20 contracts, and the H3 curve as the library grows.

Keep it under five minutes.

## 9. Milestones

1. Generator, four shapes, ground truth, held-out split.
2. Invariant library and gate with counterexamples, tested on hand-built cases.
3. Extraction agent and confirm step.
4. Proposing agent and error planting.
5. H1 and H2 runs; results JSON and charts. **Stop here and review with Tim before continuing.**
6. H3, H4, H5.
7. Demo UI polish.

## 10. Definition of done

- One command regenerates data and reruns any experiment.
- Results for H1 and H2 at three tiers and three seeds, with charts and a one-page summary stating what each result does to the framework claim it tests.
- Demo runs end to end offline (except model calls) in under five minutes.
- A cost log of total API spend.

## 11. Open questions for the target company (ask through Haveli after v1)

1. What are the top three billing or revenue errors customers actually hit? (Tests whether the inference layer is where the money is.)
2. Two or three anonymized statement-of-work templates or rate-card structures.
3. What an action from its agent platform looks like as structured data, so the gate can wrap a real action.

Before showing anything, check with Haveli (Lucas or Vishal) whether Ode or another workstream is already scoping guardrails for the agent platform.
