"""Retainer contracts.

From the brief:
  RT-1  The monthly fee is billed every month in the term.
  RT-2  Rollover respects its limit, and the true-up is computed per the stated rule.
  SH-1  Recognised revenue equals billed value when the term is over.
Added by the library author (reported separately as `added`):
  RT-4  Each month's fee is recognised in that month.
  RT-5  True-up revenue is recognised in the quarter's last month.
  RT-6  Only retainer-fee and true-up entries are valid on a retainer.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from core import dates as D
from core.units import hrs, usd
from invariants.base import Ctx, Obligation, ordinal
from invariants.smt import And, BoolVal, E, Eq, If, IntVal, Max, Min, Model, Sum

NAME = "retainer"
SHAPES = {"retainer"}
CLAUSES = {"retainer", "rollover", "true_up", "judgment"}
OPS = {"set_retainer", "set_rollover_limit", "set_overage_rate", "extend_term"}
ADDED = {"RT-4", "RT-5", "RT-6"}
MA = "Miscellaneous Adjustment"


def _bill_date(ctx: Ctx, month: str) -> str:
    timing = ctx.clause.get("retainer", {}).get("billing_timing", "arrears")
    return D.month_start(month) if timing == "advance" else D.month_end(month)


def _usage(ctx: Ctx) -> Dict[str, int]:
    use: Dict[str, int] = {}
    for tc in ctx.timecards.values():
        if not ctx.tc_counts(tc):
            continue
        for d, q in ctx.tc_days(tc):
            use[D.month_of(d)] = use.get(D.month_of(d), 0) + q
    return use


def quarters(ctx: Ctx) -> List[List[str]]:
    months = ctx.term_months()
    return [months[i:i + 3] for i in range(0, len(months), 3)]


def expected_overage(ctx: Ctx) -> Dict[str, Dict[str, Any]]:
    """For each contract quarter that has ended: the overage in quarter-hours, as a formula
    (it depends on a judgment when carry-forward is at the client's discretion)."""
    roll = ctx.clause.get("rollover", {})
    limited = roll.get("mode") == "limited"
    expires = bool(roll.get("expires_at_quarter_end"))
    basis = ctx.clause.get("true_up", {}).get("basis", "monthly_sum")
    use = _usage(ctx)
    out: Dict[str, Dict[str, Any]] = {}
    bank: E = IntVal(0)
    for q in quarters(ctx):
        if D.month_end(q[-1]) > ctx.as_of:
            break
        last_end = ordinal(D.month_end(q[-1]))
        bank_in = bank
        if basis == "monthly_sum":
            overs: List[E] = []
            for m in q:
                H = ctx.included(ordinal(D.month_start(m)))
                U = IntVal(use.get(m, 0))
                L = ctx.rollover_limit(ordinal(D.month_end(m)))
                avail = H + bank
                overs.append(Max(IntVal(0), U - avail))
                carried = Min(L, Max(IntVal(0), avail - U))
                bank = If(And(BoolVal(limited), ctx.rollover_gate(ordinal(D.month_end(m)))), carried, IntVal(0))
            if expires:
                bank = IntVal(0)
            overage: E = Sum(overs)
        else:
            H = Sum([ctx.included(ordinal(D.month_start(m))) for m in q])
            U = IntVal(sum(use.get(m, 0) for m in q))
            L = ctx.rollover_limit(last_end)
            overage = Max(IntVal(0), U - (H + bank))
            carried = Min(L, Max(IntVal(0), H + bank - U))
            bank = If(And(BoolVal(limited and not expires), ctx.rollover_gate(last_end)), carried, IntVal(0))
        out[q[-1]] = {"overage": overage, "months": q, "rate": ctx.py(ctx.overage_rate(last_end)),
                      "used": [use.get(m, 0) for m in q], "bank_in": bank_in,
                      "included": [ctx.py(ctx.included(ordinal(D.month_start(m)))) for m in q]}
    return out


def ledger(ctx: Ctx) -> List[Obligation]:
    obs: List[Obligation] = []
    months = ctx.term_months()

    # RT-1 and RT-4: every month whose billing date has arrived
    fee_new = {r["i"].get("month") for r in ctx.items if r["new"] and r["i"].get("component") == "retainer_fee"}
    line_new = {ctx.stream(r["l"])[1] for r in ctx.lines if r["new"] and ctx.stream(r["l"])[0] == "retainer_fee"}
    for m in sorted(set(months) | {x for x in fee_new | line_new if x}):
        due = m in months and _bill_date(ctx, m) <= ctx.as_of
        items = ctx.items_of(MA, component="retainer_fee", month=m)
        lines = ctx.lines_of("retainer_fee", m)
        fee = ctx.monthly_fee(ordinal(D.month_start(m))) if m in months else IntVal(0)
        if m in fee_new or (due and not items):
            ok = And(BoolVal(due), BoolVal(len(items) == 1),
                     Eq(Sum([IntVal(x["i"]["amount"]) for x in items]), fee),
                     BoolVal(all(_bill_date(ctx, m) <= x["e"]["date"] <= D.month_end(m) for x in items)))

            def explain(model: Model, m: str = m, items: List[Dict[str, Any]] = items, fee: E = fee, due: bool = due) -> str:
                if m not in months:
                    return "A retainer fee is billed for %s, which is outside the term (%s to %s)." % (
                        D.month_label(m), D.month_label(months[0]), D.month_label(months[-1]))
                if not items:
                    return "No retainer fee is billed for %s. The fee of %s was due on %s." % (
                        D.month_label(m), usd(model.val(fee)), D.long_date(_bill_date(ctx, m)))
                if not due:
                    return "The retainer fee for %s is billed before its billing date, %s." % (
                        D.month_label(m), D.long_date(_bill_date(ctx, m)))
                if len(items) > 1:
                    return "The retainer fee for %s is billed %d times (%s)." % (
                        D.month_label(m), len(items), ", ".join(x["i"]["id"] for x in items))
                it, ev = items[0]["i"], items[0]["e"]
                if it["amount"] != model.val(fee):
                    co = ctx.co(ctx.holder("monthly_fee", ordinal(D.month_start(m))))
                    src = "the base contract" if co is None else "Change Order %s, effective %s" % (co["id"], D.long_date(co["effective_date"]))
                    return "Billing Event Item %s bills %s as the retainer fee for %s. The monthly fee in effect is %s (%s)." % (
                        it["id"], usd(it["amount"]), D.month_label(m), usd(model.val(fee)), src)
                return "Billing Event Item %s bills the %s fee in an event dated %s, outside its billing window." % (
                    it["id"], D.month_label(m), D.long_date(ev["date"]))
            obs.append(Obligation("RT-1[%s]" % m, "RT-1", "The monthly fee for %s is billed once, for the fee in effect." % D.month_label(m),
                                  ok, explain))
        if m in line_new or (due and not lines):
            ok = And(BoolVal(m in months), Eq(Sum([IntVal(x["l"]["amount"]) for x in lines]), fee),
                     BoolVal(all(x["l"]["period"] == m for x in lines)))
            obs.append(Obligation("RT-4[%s]" % m, "RT-4", "The fee for %s is recognised in %s." % (D.month_label(m), D.month_label(m)),
                                  ok,
                                  lambda model, m=m, lines=lines, fee=fee: "Recognised retainer revenue for %s is %s%s; the fee "
                                  "for that month is %s and belongs in %s." % (
                                      D.month_label(m), usd(sum(x["l"]["amount"] for x in lines)),
                                      (" (in " + ", ".join(sorted({D.month_label(x["l"]["period"]) for x in lines})) + ")") if lines else "",
                                      usd(model.val(fee)) if m in months else "nothing (outside the term)", D.month_label(m)),
                                  added=True))

    # RT-2 and RT-5: true-ups for quarters that have ended
    exp = expected_overage(ctx)
    tu_new = {(r["i"].get("quarter_end") or "")[:7] for r in ctx.items if r["new"] and r["i"].get("component") == "true_up"}
    tul_new = {ctx.stream(r["l"])[1] for r in ctx.lines if r["new"] and ctx.stream(r["l"])[0] == "true_up"}
    for q_end in sorted({x for x in tu_new | tul_new if x} | set(exp)):
        items = [x for x in ctx.items_of(MA, component="true_up") if (x["i"].get("quarter_end") or "")[:7] == q_end]
        lines = ctx.lines_of("true_up", q_end)
        if q_end not in exp:
            obs.append(Obligation("RT-2[%s]" % q_end, "RT-2", "A true-up is billed only for a contract quarter that has ended.",
                                  BoolVal(False),
                                  lambda model, q_end=q_end: "A true-up is posted for a quarter ending %s, which is not a contract "
                                  "quarter that has ended as of %s." % (D.month_label(q_end), D.long_date(ctx.as_of))))
            continue
        info = exp[q_end]
        over, rate = info["overage"], info["rate"]
        due4 = over * rate   # four times the amount due

        def detail(model: Model, info: Dict[str, Any] = info) -> str:
            return "%s hours used against %s included%s" % (
                " / ".join(hrs(u) for u in info["used"]), " / ".join(hrs(h) for h in info["included"]),
                (", with %s hours carried in" % hrs(model.val(info["bank_in"]))) if model.val(info["bank_in"]) else "")
        if q_end in tu_new or not items:
            billed = sum(x["i"]["amount"] for x in items)
            shape_ok = all(x["i"].get("rate") == rate and 4 * x["i"]["amount"] == x["i"].get("hours_q", 0) * rate
                           and x["e"]["date"] >= D.month_end(q_end) for x in items)
            ok = And(Eq(IntVal(4 * billed), due4), BoolVal(shape_ok or not items))
            obs.append(Obligation("RT-2[%s]" % q_end, "RT-2",
                                  "The true-up for the quarter ending %s follows the contract's rollover and overage rule." % D.month_label(q_end),
                                  ok,
                                  lambda model, q_end=q_end, over=over, rate=rate, billed=billed, detail=detail: "For the quarter "
                                  "ending %s (%s) the overage is %s hours at %s an hour, a true-up of %s. The ledger bills %s." % (
                                      D.month_label(q_end), detail(model), hrs(model.val(over)), usd(rate),
                                      usd(model.val(over) * rate // 4), usd(billed))))
        if q_end in tul_new or not lines:
            rec = sum(x["l"]["amount"] for x in lines)
            ok = And(Eq(IntVal(4 * rec), due4), BoolVal(all(x["l"]["period"] == q_end for x in lines)))
            obs.append(Obligation("RT-5[%s]" % q_end, "RT-5",
                                  "True-up revenue for the quarter ending %s is recognised in that month, for the amount due." % D.month_label(q_end),
                                  ok,
                                  lambda model, q_end=q_end, over=over, rate=rate, rec=rec: "True-up revenue for the quarter ending "
                                  "%s should be %s in %s. The ledger recognises %s." % (
                                      D.month_label(q_end), usd(model.val(over) * rate // 4), D.month_label(q_end), usd(rec)),
                                  added=True))

    for r in ctx.items:  # RT-6
        it = r["i"]
        if r["new"] and not (it.get("category") == MA and it.get("component") in ("retainer_fee", "true_up")):
            obs.append(Obligation("RT-6[%s]" % it.get("id"), "RT-6", "Only retainer-fee and true-up items are valid on a retainer.",
                                  BoolVal(False),
                                  lambda model, it=it: "Billing Event Item %s is a %s%s item for %s. A retainer bills only the "
                                  "monthly fee and quarterly true-ups." % (
                                      it.get("id"), it.get("category"), (" (" + it["component"] + ")") if it.get("component") else "",
                                      usd(it.get("amount", 0))), added=True))
    for r in ctx.lines:
        ln = r["l"]
        if r["new"] and ctx.stream(ln)[0] not in ("retainer_fee", "true_up"):
            obs.append(Obligation("RT-6[%s]" % ln["id"], "RT-6", "Only retainer-fee and true-up revenue is valid on a retainer.",
                                  BoolVal(False),
                                  lambda model, ln=ln: "Recognition line %s recognises %s of %s revenue, which a retainer does "
                                  "not have." % (ln["id"], usd(ln["amount"]), ln["source"].get("type")), added=True))

    if ctx.as_of >= ctx.end_date():  # SH-1 at the end of the term
        rec = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines])
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items])
        obs.append(Obligation("SH-1[complete]", "SH-1", "After the end of the term, total recognised revenue equals total billed.",
                              Eq(rec, billed),
                              lambda model, rec=rec, billed=billed: "The term has ended, but recognised revenue is %s and "
                              "billing is %s." % (usd(model.val(rec)), usd(model.val(billed)))))
    return obs


def forward(ctx: Ctx) -> List[Obligation]:
    """A forward fee schedule must carry one billing and one recognition entry per remaining month,
    each for the fee in effect that month (including under a proposed change order)."""
    if not ctx.schedule:
        return []
    obs: List[Obligation] = []
    months = ctx.term_months()
    remaining = [m for m in months if _bill_date(ctx, m) > ctx.as_of]
    for e in ctx.schedule:
        if e.get("component") != "retainer_fee" or e.get("month") not in remaining or (e.get("when") or {}).get("on") != "date":
            obs.append(Obligation("FW-RT-6[%s]" % e.get("id"), "RT-6", "Every schedule entry is a monthly fee for a remaining month.",
                                  BoolVal(False),
                                  lambda model, e=e: "Schedule entry %s (%s %s for %s) is not a dated monthly-fee entry for a month "
                                  "remaining in the term." % (e.get("id"), e.get("kind"), e.get("component"), e.get("month")),
                                  mode="forward", added=True))
    for m in remaining:
        fee = ctx.monthly_fee(ordinal(D.month_start(m)))
        for kind, inv in (("billing", "RT-1"), ("recognition", "RT-4")):
            mine = [e for e in ctx.schedule if e.get("component") == "retainer_fee" and e.get("month") == m
                    and e.get("kind") == kind and (e.get("when") or {}).get("on") == "date"]
            in_month = all(D.month_start(m) <= e["when"]["date"] <= D.month_end(m) for e in mine)
            ok = And(BoolVal(len(mine) == 1), Eq(IntVal(sum(int(e.get("amount", 0)) for e in mine)), fee), BoolVal(in_month))
            obs.append(Obligation("FW-%s[%s]" % (inv, m), inv,
                                  "The schedule %s the fee in effect for %s exactly once, in that month." % (
                                      "bills" if kind == "billing" else "recognises", D.month_label(m)),
                                  ok,
                                  lambda model, m=m, kind=kind, mine=mine, fee=fee: "For %s the schedule has %d %s entr%s totalling "
                                  "%s. The monthly fee in effect that month is %s." % (
                                      D.month_label(m), len(mine), kind, "y" if len(mine) == 1 else "ies",
                                      usd(sum(int(e.get("amount", 0)) for e in mine)), usd(model.val(fee))),
                                  mode="forward", added=(inv == "RT-4")))
    return obs
