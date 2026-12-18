"""Exactness rules: what is due is posted, in full, when due.

The brief's invariants are upper bounds ("not before", "not more than"). They let an
action understate or leave something out until the contract is complete. These rules
close that gap. They are a separate tier so results can be reported with and without
them (Library(level="exact")).

  EX-FP-1  An approved milestone is invoiced in full.
  EX-FP-2  An approved milestone's revenue is recognised in full, in the month of approval.
  EX-FP-3  At final acceptance the holdback is invoiced and recognised in full.
  EX-TM-1  Every approved billable hour worked up to the last month end is invoiced,
           unless the billing cap leaves no room.
  EX-TM-2  Recognised revenue equals billed timecard value at the end of each month.
  EX-TM-3  Each billing event's revenue is recognised against that event, in its month.
  EX-FW-1  A schedule recognises each milestone, and the holdback, in the month it is earned,
           in every future.

Retainers need nothing here: the monthly fee and true-up rules are already exact.
The rules deliberately do not fix the day of an invoice within its month.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from core import dates as D
from core.units import usd
from invariants import fixed_price
from invariants.base import Ctx, Obligation, ordinal
from invariants.smt import And, E, Eq, Implies, IntVal, Model, Or, Sum

EXACT = "exact"


def ledger(ctx: Ctx) -> List[Obligation]:
    if ctx.shape == "fixed_price":
        return _fixed_price(ctx)
    if ctx.shape == "time_and_materials":
        return _time_and_materials(ctx)
    return []


def _final_acceptance(ctx: Ctx) -> Optional[str]:
    """First date on which every milestone that exists on that date is approved."""
    ids = ctx.milestone_ids()
    for d in sorted({ctx.approval[m] for m in ids if m in ctx.approval}):
        existing = [m for m in ids if ctx.py(ctx.exists(m, ordinal(d)))]
        if existing and all(m in ctx.approval and ctx.approval[m] <= d for m in existing):
            return d
    return None


def _fixed_price(ctx: Ctx) -> List[Obligation]:
    obs: List[Obligation] = []
    for m in ctx.milestone_ids():
        a = ctx.approval.get(m)
        if a is None or not ctx.py(ctx.exists(m, ordinal(a))):
            continue
        amount = ctx.m_amount(m, ordinal(a))
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Milestone", milestone=m)])
        obs.append(Obligation("EX-FP-1[%s]" % m, "EX-FP-1", "Milestone %s, approved on %s, is invoiced in full." % (m, D.long_date(a)),
                              Eq(billed, amount),
                              lambda model, m=m, a=a, billed=billed, amount=amount: "Milestone %s was approved on %s for %s. "
                              "Billing for it comes to %s, so %s is due and not invoiced." % (
                                  m, D.long_date(a), usd(model.val(amount)), usd(model.val(billed)),
                                  usd(model.val(amount) - model.val(billed))), tier=EXACT))
        lines = ctx.lines_of("milestone", m)
        on_time = Sum([IntVal(x["l"]["amount"]) for x in lines if x["p"] <= D.month_index(a)])
        total = Sum([IntVal(x["l"]["amount"]) for x in lines])
        obs.append(Obligation("EX-FP-2[%s]" % m, "EX-FP-2",
                              "Revenue for milestone %s is recognised in full in %s, the month it was approved." % (m, D.month_label(D.month_of(a))),
                              And(Eq(on_time, amount), Eq(total, amount)),
                              lambda model, m=m, a=a, on_time=on_time, total=total, amount=amount: "Milestone %s was approved on %s "
                              "for %s. Revenue recognised for it by the end of %s is %s, and %s in total." % (
                                  m, D.long_date(a), usd(model.val(amount)), D.month_label(D.month_of(a)),
                                  usd(model.val(on_time)), usd(model.val(total))), tier=EXACT))
    final = _final_acceptance(ctx)
    if final and "holdback" in ctx.clause:
        hb = ctx.holdback(ordinal(final))
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Miscellaneous Adjustment", component="holdback_release")])
        lines = ctx.lines_of("holdback")
        on_time = Sum([IntVal(x["l"]["amount"]) for x in lines if x["p"] <= D.month_index(final)])
        total = Sum([IntVal(x["l"]["amount"]) for x in lines])
        obs.append(Obligation("EX-FP-3", "EX-FP-3", "At final acceptance on %s the holdback is invoiced and recognised in full." % D.long_date(final),
                              And(Eq(billed, hb), Eq(on_time, hb), Eq(total, hb)),
                              lambda model, final=final, hb=hb, billed=billed, on_time=on_time: "Final acceptance was reached on %s, "
                              "which releases the %s holdback. The ledger invoices %s of it and recognises %s by the end of %s." % (
                                  D.long_date(final), usd(model.val(hb)), usd(model.val(billed)), usd(model.val(on_time)),
                                  D.month_label(D.month_of(final))), tier=EXACT))
    return obs


def _line_event(ctx: Ctx, ln: Dict[str, Any]) -> Optional[str]:
    s = ln["source"]
    if s.get("type") == "reversal":
        ref = ctx.line_by_id.get(s.get("reverses"))
        return _line_event(ctx, ref) if ref is not None and ref["source"].get("type") != "reversal" else None
    return s.get("billing_event") if s.get("type") == "timecard" else None


def _time_and_materials(ctx: Ctx) -> List[Obligation]:
    obs: List[Obligation] = []
    month = D.month_of(ctx.as_of)
    last_run = ctx.as_of if ctx.as_of == D.month_end(month) else D.add_days(D.month_start(month), -1)

    # EX-TM-1: hours grouped by role and by stretch of constant rate, so the formula stays small
    buckets: Dict[Any, List[int]] = {}
    for tc in ctx.timecards.values():
        role = ctx.tc_role(tc)
        if not ctx.tc_counts(tc) or role is None:
            continue
        changes = [eff for eff, _, _ in ctx.taking_ops("rate:" + role)]
        for d, q in ctx.tc_days(tc):
            if d > last_run:
                continue
            day = ordinal(d)
            key = (role, sum(1 for c in changes if c <= day))
            slot = buckets.setdefault(key, [day, 0])
            slot[1] += q
    worth4 = Sum([IntVal(q) * ctx.rate(role, day) for (role, _), (day, q) in sorted(buckets.items())])
    billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Timecard")])
    cap = ctx.cap(ctx.as_of_day)
    dearest = max([ctx.py(ctx.rate(r, ctx.as_of_day)) for r in ctx.roles()] or [0])
    if ctx.has_cap:
        obs.append(Obligation("EX-TM-1", "EX-TM-1",
                              "Every approved billable hour worked through %s is invoiced, unless the cap leaves no room." % D.long_date(last_run),
                              Or(IntVal(4) * billed >= worth4, IntVal(4) * (cap - billed) < dearest),
                              lambda model: "Approved billable time worked through %s is worth %s. Billing comes to %s and the cap of "
                              "%s still has room, so %s of approved time is not invoiced." % (
                                  D.long_date(last_run), usd(model.val(worth4) // 4), usd(model.val(billed)), usd(model.val(cap)),
                                  usd(model.val(worth4) // 4 - model.val(billed))), tier=EXACT))
    else:
        obs.append(Obligation("EX-TM-1", "EX-TM-1",
                              "Every approved billable hour worked through %s is invoiced." % D.long_date(last_run),
                              IntVal(4) * billed >= worth4,
                              lambda model: "Approved billable time worked through %s is worth %s. Billing comes to %s, so %s of "
                              "approved time is not invoiced. This contract has no cap to hold it back." % (
                                  D.long_date(last_run), usd(model.val(worth4) // 4), usd(model.val(billed)),
                                  usd(model.val(worth4) // 4 - model.val(billed))), tier=EXACT))

    periods = {r["p"] for r in ctx.lines if r["new"]} | {D.month_index(r["e"]["date"]) for r in ctx.events if r["new"]}
    periods.add(D.month_index(ctx.as_of))
    for p in sorted(periods):  # EX-TM-2
        m = D.month_from_index(p)
        rec = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines_of("timecard") if x["p"] <= p])
        bill = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Timecard") if x["day"] <= ordinal(D.month_end(m))])
        obs.append(Obligation("EX-TM-2[%s]" % m, "EX-TM-2", "At the end of %s, recognised revenue equals billed timecard value." % D.month_label(m),
                              Eq(rec, bill),
                              lambda model, m=m, rec=rec, bill=bill: "At the end of %s, billed timecard value is %s but recognised "
                              "revenue is %s." % (D.month_label(m), usd(model.val(bill)), usd(model.val(rec))), tier=EXACT))

    for r in ctx.events:  # EX-TM-3
        ev = r["e"]
        items = [i for i in ev.get("items", []) if i.get("category") == "Timecard"]
        if not r["new"] or not items:
            continue
        mine = [x["l"] for x in ctx.lines if _line_event(ctx, x["l"]) == ev["id"]]
        total = Sum([IntVal(l["amount"]) for l in mine])
        due = sum(i["amount"] for i in items)
        in_month = all(l["period"] == D.month_of(ev["date"]) for l in mine if l["source"].get("type") != "reversal")
        obs.append(Obligation("EX-TM-3[%s]" % ev["id"], "EX-TM-3",
                              "Revenue for Billing Event %s is recognised against it, in %s." % (ev["id"], D.month_label(D.month_of(ev["date"]))),
                              And(Eq(total, due), in_month),
                              lambda model, ev=ev, total=total, due=due, mine=mine: "Billing Event %s, dated %s, bills %s of time. "
                              "Revenue recognised against it is %s%s." % (
                                  ev["id"], D.long_date(ev["date"]), usd(due), usd(model.val(total)),
                                  "" if not mine else " (in %s)" % ", ".join(sorted({D.month_label(l["period"]) for l in mine}))),
                              tier=EXACT))
    return obs


def forward(ctx: Ctx) -> List[Obligation]:
    if ctx.shape != "fixed_price" or not ctx.schedule:
        return []
    f = fixed_price.future(ctx)
    ids = ctx.milestone_ids()
    obs: List[Obligation] = []
    for e in ctx.schedule:
        if e.get("kind") != "recognition":
            continue
        fires, fday, trig = f.fire(e)
        comp, m = e.get("component"), e.get("milestone")
        if comp == "milestone" and m in ids:
            earned, what, prefer = f.month(f.day[m]), "milestone %s is approved" % m, [(f.day[m], f.target[m])] if m in f.open else []
        elif comp == "holdback":
            earned, what, prefer = f.month(f.final_day), "final acceptance is reached", [(f.day[x], f.target[x]) for x in f.open]
        else:
            continue
        obs.append(Obligation("EX-FW-1[%s]" % e.get("id"), "EX-FW-1",
                              "Schedule entry %s recognises revenue in the month it is earned, in every future." % e.get("id"),
                              Implies(fires, Eq(f.month(fday), earned)),
                              lambda model, e=e, trig=trig, what=what: "Schedule entry %s recognises %s %s. If %s, that is not the "
                              "month in which %s." % (e.get("id"), usd(int(e.get("amount", 0))), trig, f.describe(model) or
                                                     "the schedule runs as written", what),
                              mode="forward", tier=EXACT, prefer=prefer))
    return obs
