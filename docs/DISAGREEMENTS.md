# Disagreements

## Ambiguities found by the simulator author

Found while implementing `generator/oracle.py` from `docs/SEMANTICS.md` alone. Each entry gives the section, the competing readings, and the one implemented. Code comments cite these as `A<n>`.

1. **§2.2/§2.3: does `add_scope_fixed` touch the new milestone's slots?** The slot list names `milestone_amount:<id>` and `milestone_target:<id>`, and §2.3 says "an op touches the slots it names", but `add_scope_fixed` is not listed as touching any slot. (a) It sets the new milestone's starting values with no holder, so a lock on it means nothing. (b) It touches both slots and becomes their holder, so `locked: true` on it protects the new milestone's amount and target from later rebaselines. **Implemented (b).** The two readings differ only when the add op is locked.

2. **§2.2 `rebaseline`: "the fee is unchanged, so amounts are re-split".** (a) The op lists the new amounts and they already sum to the old total. (b) The simulator spreads the difference over the unlisted milestones. **Implemented (a):** listed amounts are applied as given and nothing is redistributed. Related: when a lock makes §2.3 skip some of a rebaseline's amounts and not others, the milestones plus holdback no longer equal the fee, which breaks the §2.1 well-formedness rule. The simulator does not repair this.

3. **§5 with §2.2: a rebaseline of a milestone that is already approved.** Its `Milestone` item uses "the amount in effect on `a`", so a later rebaseline changes the amount on paper but not what was billed. (a) The billed amount is fixed on the approval date. (b) A true-up or reversal is emitted later. **Implemented (a).** As a result, §10's "billed equals final fee" can fail.

4. **§5: an approval dated on a day the milestone does not exist** (before its `add_scope_fixed` takes effect, or on or after its `remove_milestone`). No amount is "in effect on `a`". (a) Ignore the approval. (b) Hold it until the milestone exists. (c) Raise an error. **Implemented (a):** such approvals (and determinations) are ignored entirely. They do not bill and do not count toward final acceptance.

5. **§3.1/§5: several approval sources for one milestone.** Duplicate approval records and/or a granted `substantial_completion` determination. **Implemented:** the milestone is approved on the earliest qualifying date among all of them ("billed and recognised once"). A granted determination counts even when no `claim` precedes it. The spec says only that a claim alone is not enough, not that a claim is required.

6. **§9.6 `remove_milestone` edge cases.** (a) Removing a milestone that was already approved: the op says "removes an unapproved milestone" but does not say what happens otherwise. **Implemented:** it is removed anyway, the fee falls by its amount in effect at removal, the earlier milestone billing stands, and the WIP fee is billed as well. (b) Removing a milestone that does not exist: the fee is unchanged, but the `descope_wip` event is still emitted, because §9.6 attaches it to the change order rather than to the removal succeeding. (c) "The fee falls by its amount" is read as the amount in effect when the removal is processed, which includes earlier rebaselines.

7. **§5 final acceptance.** (a) A vacuous "every milestone" (no milestones exist) is not treated as final acceptance. At least one milestone must exist. (b) Candidate dates are approval dates and change-order effective dates, so a removal can complete acceptance. (c) Final acceptance happens **once**, on the *first* qualifying date. If scope (with a `holdback_increase`) is added after that date, the increase is never released. **Implemented literally**, and this contradicts §10 (see the contradictions below). The other reading would release again each time acceptance becomes complete.

8. **§5 holdback details.** (a) The `holdback` clause has both `percent_bp` and `amount`, and the spec never says which governs. **Implemented:** `amount`, plus `holdback_increase`; `percent_bp` is ignored. (b) "With no holdback clause nothing is emitted" is applied literally, even when a change order carries a non-zero `holdback_increase`. (c) A holdback of 0 with a clause present still emits a zero-amount release. (d) The release goes in **its own** Billing Event, dated the final-acceptance date. The alternative is to add it to the Billing Event of the last milestone approved that day.

9. **§5: two milestones approved on the same date.** "A Billing Event dated `a` with a Milestone item" can mean one event per milestone or one event per date. **Implemented:** one event per milestone, ordered by milestone id within the date.

10. **§3.1 determinations.** (a) Only `granted: true` exactly counts. (b) A determination naming an unknown judgment id is ignored rather than rejected. (c) For `substantial_completion`, refusals are ignored, so a later grant still approves. (d) `terms_in_effect` takes no history, so its `cap` never includes `reasonable_overrun` raises. Only `simulate` applies them.

11. **§3.1 `reasonable_overrun`: the raise and the cap slot.** "Raises the cap by that amount from the determination's date." (a) The raise is added on top of whatever cap slot value is in effect, so it survives a later `set_cap`. (b) A later `set_cap` replaces the raised value. **Implemented (a).** Several granted determinations add up. With no cap at all, a raise has no effect.

12. **§6: a cap lowered below the amount already billed.** Then `R < 0` and `floor(4R/r)` is negative, so `min(h, …)` would bill negative hours. **Implemented:** `billable = max(0, …)`, so the run bills nothing and stops. Nothing is reversed.

13. **§6 run range: "the month of the last timecard day".** (a) The last day of the latest counting timecard's week (`week_start + 6`). (b) The last day with hours. (c) Any timecard, counting or not. **Implemented (a)**, using only Approved and billable timecards (§3: "only … count anywhere below"). Under (a) a week that crosses a month boundary can add one empty run month.

14. **§6 items.** "Consecutive billed days" is read as consecutive *calendar* days, so a zero-hour day splits an item. The remainder of a partly billed day, picked up by a later run, becomes a new item in that run (see the cap test). Hours worked before `start_date` (T&M) are billed in the first run, because no rule excludes them. A role with no rate on the day worked raises `ValueError` rather than being skipped.

15. **§9.1 with §9.2: deposit credit and late-delivery credit together.** "Each later Milestone item is reduced by `min(milestone amount, …)`". (a) "Milestone amount" means the item amount after the late credit. (b) It means the gross amount. **Implemented (a):** late credit first, then the deposit credit against the net item. "Later" is read as every milestone item, whatever its date relative to `agreement_date`. An item omitted because it was "reduced to zero" takes its now-empty Billing Event with it. A zero-amount milestone that received no credit is still emitted.

16. **§7: "the `end_date` in effect".** On which date? (a) The end date after every change order (the final term). (b) The end date in effect at the start of each month. **Implemented (a).** It matters for an `extend_term` that takes effect after the original end date, and for shortening. §6 and §9.4 use the final end date the same way.

17. **§7 usage outside the term.** Hours worked before the first or after the last term month are not part of any `U_m`. **Implemented:** ignored. They never produce overage.

18. **§3.1 `discretionary_rollover` with §7.** "Makes the rollover clause apply to months ending on or after the determination's date." (a) For `monthly_sum`, the bank carried *out* of month `m` exists only if `m` ends on or after the grant. (b) For `quarter_net`, which has no per-month bank, the gate is the quarter's last month. **Implemented (a) and (b).** Without a `discretionary_rollover` clause, rollover applies unconditionally.

19. **§7 with missing clauses.** With no `true_up` clause, overage is never billed; the alternative would be to raise an error. With no `rollover` clause, the mode is treated as `none`. With an unknown `basis`, a `ValueError` is raised.

20. **§9.5 escalator.** (a) "Rounded half-up to a whole dollar" is applied for every `k`, including `k = 0`, so a fee with cents is rounded even in year one. (b) The other reading rounds only when `k > 0`. **Implemented (a).** Also, the escalator multiplies the fee in effect, including one set by `set_retainer`, by the whole years since the *term* started, not since the change. `k = floor((month_index(m) − month_index(first)) / 12)`.

21. **§4: ids and same-date ordering.** "Events are listed in date order" does not fix ties. **Implemented ties:** deposit, then milestones (by id), then descope (by change order), then holdback release, then the T&M run, then the retainer fee, then the true-up. Ids are `BE-nnnn`, `BEI-nnnn` and `RT-nnnn`, assigned in that order. Recognition lines are sorted by period, then by the same key.

22. **§9.4 `monthly_minimum` and the cap.** §6 defines `R` from Timecard items only, but §9.4 says the top-up "counts toward the cap". **Implemented:** `R` subtracts earlier Timecard *and* top-up items. "Cap room left" is the cap on the run date minus everything billed so far, including this run's Timecard items. With no cap, room is unlimited. The months covered run from `start_date` to the final `end_date`. The Timecard recognition line and the top-up line are separate lines that both cite the event.

23. **§9.3 `volume_discount`.** "Count billed hours … in billing order" is read as a running count of quarter-hours billed so far, across all runs, so the threshold is crossed once in the contract's life, not once per month. The cap check in §6 uses the discounted rate for discounted hours. A discounted rate of 0 bills without consuming the cap.

24. **§2.3 locks within one change order.** If op 1 of CO-k is locked and op 2 of the same CO-k touches the same slot, op 2 is skipped unless it says `overrides: "CO-k"`. This is the literal rule. A lock lifts only for the slot the overriding op touches. Under `known_as_of`, a lock from a change order not yet signed has no effect.

25. **§11 `terms_in_effect` for absent clauses.** Keys for the shape are always returned. `cap` is `None` when there is no cap, which `simulate` treats as no cap. `holdback` is `0` without a holdback clause. `fee` is `None` without a `fixed_fee` clause, and change orders do not adjust a `None` fee.

26. **§2.1 validation strictness.** A clause whose type is not listed for the contract's shape (for example `volume_discount` on a hybrid) raises `ValueError`. A hybrid with no `tm_phase` clause bills every hour, since there is no start date to exclude hours before.

27. **§4 zero amounts.** The spec never says whether zero-amount items are emitted. **Implemented:** they are emitted wherever a rule says to emit (milestone, holdback, deposit, descope WIP). They are omitted only where the rule has a positive-amount condition (true-up, minimum top-up, deposit-credited milestone).

28. **§4 `reversal` lines.** The source type exists, but no rule says when to emit one. **The simulator never emits reversals.**

29. **§4 table versus §9.** The recognition source table lists six types. §9.4 and §9.6 add `minimum_topup` (with `billing_event`) and `descope_wip` (with `change_order`). These are emitted as §9 says. Items for `deposit`, `minimum_topup` and `descope_wip` carry only `component` and `amount`.

### Spec statements that appear wrong or self-contradictory

- **§10 fixed price versus §5 final acceptance.** If milestones (or `holdback_increase`) are added after the first date on which every existing milestone is approved, the added holdback is never released. Total billed then falls short of the final fee, and no reading of §5 avoids this without changing "first date".
- **§10 time and materials: "total billed never exceeds the cap in effect on any event date"** cannot hold if `set_cap` lowers the cap below what was already billed. §6 does not claw anything back.
- **§10 "recognised equals billed" versus §9.1.** When the deposit exceeds the sum of all milestone items, the uncredited part of the deposit is billed but never recognised.
- **§5 versus §9.1.** §5 says every approval produces "a Billing Event … with a Milestone item", but §9.1 omits items reduced to zero, which leaves an empty event. Empty events are dropped.
- **§2.1 well-formedness "on every date"** cannot be guaranteed once locks can make §2.3 skip part of a `rebaseline` (entry 2), or once a removal changes what was already billed (entry 6).
- **§6 cap formula versus §9.4** (entry 22): `R` is defined from Timecard items only, while §9.4 says top-ups count toward the cap.

## Rulings

Rulings on the entries above are in `docs/SEMANTICS.md` section 12. In short: the simulator's readings were adopted for A7, A8, A11, A16, A18, A22 and A28; the remaining consequential cases (A1 to A4, A6, A12, A24) are ones the sampler never generates, and the gate rejects a proposed action that would create them.

## Disagreements between the simulator and the invariant library

Each row is a case where the simulator's ledger failed a library invariant, or a hand-built wrong action passed. Filled in by `tests/test_differential.py` runs.

| # | Contract | What disagreed | Cause | Fixed in |
|---|---|---|---|---|
| 1 | all retainers with a true-up (25 quarters) | The simulator writes `quarter_end` as the quarter's last day; the library expected a month, so it saw no true-up and failed RT-2 and RT-5 | The spec did not give the format of `quarter_end` | SEMANTICS section 4 now says last day; the library compares by month |
