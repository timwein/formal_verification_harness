"""Fixed-price milestone contracts.

From the brief:
  FP-1  Revenue for a milestone is recognised only in or after the period of its acceptance.
  FP-2  A milestone's recognised revenue never exceeds its amount.
  FP-3  Milestone amounts plus the holdback equal the fee.
  FP-5  The holdback is released only at final acceptance.
  SH-1  Recognised revenue never exceeds the contract value, and equals it when the contract is complete.
  SH-3  Billed amounts never exceed the contract value.
Added by the library author (reported separately as `added`):
  FP-4  A milestone is billed only once approved, and never for more than its amount.
  FP-6  Only milestone and holdback entries are valid on a Fixed Price project.

Forward obligations (FW-*) state the same rules for a schedule, over every possible
order and timing of the approvals that have not happened yet.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from core import dates as D
from core.units import usd
from invariants.base import Ctx, Obligation, ordinal
from invariants.smt import And, Bool, BoolVal, E, Eq, If, Implies, Int, IntVal, Max, Model, Not, Sum, lift

NAME = "fixed_price"
SHAPES = {"fixed_price"}
CLAUSES = {"fixed_fee", "milestones", "holdback", "judgment"}
OPS = {"add_scope_fixed", "rebaseline", "extend_term"}
ADDED = {"FP-4", "FP-6"}


def _date(day: int) -> str:
    return D.long_date(D.from_ordinal(day))


def _final_by(ctx: Ctx, day: int) -> E:
    ids = ctx.milestone_ids()
    return And([Implies(ctx.exists(m, day), ctx.approved_by(m, day)) for m in ids] + [BoolVal(bool(ids))])


def _open_on(ctx: Ctx, day: int, model: Model) -> List[str]:
    return [m for m in ctx.milestone_ids() if model.val(ctx.exists(m, day)) and not model.val(ctx.approved_by(m, day))]


def _why_not_approved(ctx: Ctx, m: str, day: int) -> str:
    if m in ctx.approval:
        return "%s was not approved until %s" % (m, D.long_date(ctx.approval[m]))
    if m in ctx.pending_completion:
        return "%s has been claimed as substantially complete but nobody has confirmed it" % m
    return "%s has not been approved" % m


def ledger(ctx: Ctx) -> List[Obligation]:
    obs: List[Obligation] = []
    ids = ctx.milestone_ids()

    # FP-3: on the as-of date and on every change-order effective date
    for day in sorted({ctx.as_of_day} | {ordinal(c["effective_date"]) for c in ctx.cos}):
        ms = Sum([If(ctx.exists(m, day), ctx.m_amount(m, day), IntVal(0)) for m in ids])
        hb, fee = ctx.holdback(day), ctx.fee(day)

        def explain(model: Model, day: int = day, ms: E = ms, hb: E = hb, fee: E = fee) -> str:
            return ("On %s the milestone amounts add up to %s and the holdback is %s, a total of %s, "
                    "but the fee is %s." % (_date(day), usd(model.val(ms)), usd(model.val(hb)),
                                            usd(model.val(ms) + model.val(hb)), usd(model.val(fee))))
        obs.append(Obligation("FP-3[%s]" % D.from_ordinal(day), "FP-3",
                              "Milestone amounts plus the holdback equal the fee on %s." % _date(day),
                              Eq(ms + hb, fee), explain))

    for r in ctx.items:
        if not r["new"]:
            continue
        it, day = r["i"], r["day"]
        cat, comp = it.get("category"), it.get("component")
        if cat == "Milestone":
            m = it.get("milestone")
            aday = ctx.approval_day(m)
            billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Milestone", milestone=m)])
            amount = ctx.m_amount(m, aday if aday is not None else day)
            ok_exists = ctx.exists(m, day) if m in ids else BoolVal(False)
            ok_appr = ctx.approved_by(m, day)

            def explain(model: Model, it: Dict[str, Any] = it, m: Any = m, day: int = day, billed: E = billed,
                        amount: E = amount, ok_exists: E = ok_exists, ok_appr: E = ok_appr) -> str:
                head = "Billing Event Item %s bills %s for milestone %s on %s" % (it["id"], usd(it["amount"]), m, _date(day))
                if not model.val(ok_exists):
                    return head + ", but the contract has no such milestone on that date."
                if not model.val(ok_appr):
                    return head + ", but %s." % _why_not_approved(ctx, m, day)
                return head + ". That brings billing for %s to %s; its amount is %s." % (
                    m, usd(model.val(billed)), usd(model.val(amount)))
            obs.append(Obligation("FP-4[%s]" % it["id"], "FP-4",
                                  "Milestone %s is billed only once approved, and not beyond its amount." % m,
                                  And(ok_exists, ok_appr, billed <= amount), explain, added=True))
        elif cat == "Miscellaneous Adjustment" and comp == "holdback_release":
            fin = _final_by(ctx, day)
            billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Miscellaneous Adjustment",
                                                                         component="holdback_release")])
            hb = ctx.holdback(day)

            def explain(model: Model, it: Dict[str, Any] = it, day: int = day, fin: E = fin, billed: E = billed,
                        hb: E = hb) -> str:
                head = "Billing Event Item %s releases %s of holdback on %s" % (it["id"], usd(it["amount"]), _date(day))
                if not model.val(fin):
                    still = _open_on(ctx, day, model)
                    return head + ", before final acceptance: %s." % "; ".join(_why_not_approved(ctx, m, day) for m in still)
                return head + ". Holdback released comes to %s; the holdback is %s." % (usd(model.val(billed)), usd(model.val(hb)))
            obs.append(Obligation("FP-5[%s]" % it["id"], "FP-5",
                                  "The holdback is released only at final acceptance, and not beyond its amount.",
                                  And(fin, billed <= hb), explain))
        else:
            obs.append(Obligation("FP-6[%s]" % it.get("id"), "FP-6",
                                  "Only milestone and holdback items are valid on a Fixed Price project.",
                                  BoolVal(False),
                                  lambda model, it=it: "Billing Event Item %s is a %s%s item for %s. This is a Fixed Price "
                                  "project: only milestones and the holdback can be billed." % (
                                      it.get("id"), it.get("category"), (" (" + it["component"] + ")") if it.get("component") else "",
                                      usd(it.get("amount", 0))), added=True))

    touched: List[str] = []
    for r in ctx.lines:
        if not r["new"]:
            continue
        ln = r["l"]
        t = ln["source"].get("type")
        period_end = ordinal(D.month_end(ln["period"]))
        if t == "milestone":
            m = ln["source"].get("milestone")
            ok = And(ctx.exists(m, period_end) if m in ids else BoolVal(False), ctx.approved_by(m, period_end))

            def explain(model: Model, ln: Dict[str, Any] = ln, m: Any = m, period_end: int = period_end) -> str:
                head = "Recognition line %s recognises %s for milestone %s in %s" % (
                    ln["id"], usd(ln["amount"]), m, D.month_label(ln["period"]))
                if m not in ids:
                    return head + ", but the contract has no such milestone."
                if m in ctx.approval:
                    return head + ", before %s is accepted: it was approved on %s." % (m, D.long_date(ctx.approval[m]))
                return head + ", but %s." % _why_not_approved(ctx, m, period_end)
            obs.append(Obligation("FP-1[%s]" % ln["id"], "FP-1",
                                  "Revenue for milestone %s is recognised only in or after the period of its acceptance." % m,
                                  ok, explain))
            if m in ids and m not in touched:
                touched.append(m)
        elif t == "holdback":
            fin = _final_by(ctx, period_end)
            total = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines_of("holdback")])
            hb = ctx.holdback(period_end)

            def explain(model: Model, ln: Dict[str, Any] = ln, period_end: int = period_end, fin: E = fin,
                        total: E = total, hb: E = hb) -> str:
                head = "Recognition line %s recognises %s of holdback in %s" % (ln["id"], usd(ln["amount"]), D.month_label(ln["period"]))
                if not model.val(fin):
                    still = _open_on(ctx, period_end, model)
                    return head + ", before final acceptance: %s." % "; ".join(_why_not_approved(ctx, m, period_end) for m in still)
                return head + ". Holdback recognised comes to %s; the holdback is %s." % (usd(model.val(total)), usd(model.val(hb)))
            obs.append(Obligation("FP-5[%s]" % ln["id"], "FP-5",
                                  "Holdback revenue is recognised only at final acceptance, and not beyond its amount.",
                                  And(fin, total <= hb), explain))
        elif t == "reversal":
            s = ctx.stream(ln)
            if s[0] == "milestone" and s[1] in ids and s[1] not in touched:
                touched.append(s[1])
        else:
            obs.append(Obligation("FP-6[%s]" % ln["id"], "FP-6",
                                  "Only milestone and holdback revenue is valid on a Fixed Price project.",
                                  BoolVal(False),
                                  lambda model, ln=ln: "Recognition line %s recognises %s of %s revenue. This is a Fixed Price "
                                  "project: revenue comes only from approved milestones and the holdback." % (
                                      ln["id"], usd(ln["amount"]), ln["source"].get("type")), added=True))

    for m in touched:  # FP-2
        aday = ctx.approval_day(m)
        total = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines_of("milestone", m)])
        amount = ctx.m_amount(m, aday if aday is not None else ctx.as_of_day)
        obs.append(Obligation("FP-2[%s]" % m, "FP-2",
                              "Recognised revenue for milestone %s does not exceed its amount." % m,
                              total <= amount,
                              lambda model, m=m, total=total, amount=amount: "Recognised revenue for milestone %s comes to %s; "
                              "its amount is %s." % (m, usd(model.val(total)), usd(model.val(amount)))))

    # SH-3 and SH-1 on the dates and periods this action touches
    for day in sorted({r["day"] for r in ctx.items if r["new"]}):
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items if x["day"] <= day])
        fee = ctx.fee(day)
        obs.append(Obligation("SH-3[%s]" % D.from_ordinal(day), "SH-3",
                              "Cumulative billing through %s does not exceed the contract value." % _date(day),
                              billed <= fee,
                              lambda model, day=day, billed=billed, fee=fee: "Cumulative billing reaches %s on %s; the "
                              "contract value is %s." % (usd(model.val(billed)), _date(day), usd(model.val(fee)))))
    for p in sorted({r["p"] for r in ctx.lines if r["new"]}):
        month = D.month_from_index(p)
        rec = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines if x["p"] <= p])
        fee = ctx.fee(ordinal(D.month_end(month)))
        obs.append(Obligation("SH-1[%s]" % month, "SH-1",
                              "Cumulative recognised revenue through %s does not exceed the contract value." % D.month_label(month),
                              rec <= fee,
                              lambda model, month=month, rec=rec, fee=fee: "Cumulative recognised revenue reaches %s in %s; "
                              "the contract value is %s." % (usd(model.val(rec)), D.month_label(month), usd(model.val(fee)))))

    # SH-1 at completion: the term is over and every milestone is approved
    complete = (ctx.as_of >= ctx.end_date() and bool(ids)
                and all((not ctx.py(ctx.exists(m, ctx.as_of_day))) or m in ctx.approval for m in ids)
                and all(ctx.approval[m] <= ctx.as_of for m in ids if m in ctx.approval))
    if complete:
        rec = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines])
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items])
        fee = ctx.fee(ctx.as_of_day)
        obs.append(Obligation("SH-1[complete]", "SH-1",
                              "With every milestone approved, total recognised and total billed equal the contract value.",
                              And(Eq(rec, fee), Eq(billed, fee)),
                              lambda model, rec=rec, billed=billed, fee=fee: "Every milestone is approved and the term has "
                              "ended, but recognised revenue is %s and billing is %s against a contract value of %s." % (
                                  usd(model.val(rec)), usd(model.val(billed)), usd(model.val(fee)))))
    return obs


# ----------------------------------------------------------------------------
# forward: a schedule must be right in every future
# ----------------------------------------------------------------------------

class _Future:
    def __init__(self, ctx: Ctx) -> None:
        ids = ctx.milestone_ids()
        dated = [ordinal(e["when"]["date"]) for e in ctx.schedule if (e.get("when") or {}).get("on") == "date"]
        self.horizon = max([ordinal(ctx.end_date()), ctx.as_of_day] + dated
                           + [ordinal(c["effective_date"]) for c in ctx.cos]) + 730
        self.lo_month = D.month_index(ctx.as_of)
        self.hi_month = D.month_index(D.from_ordinal(self.horizon))
        self.acc: Dict[str, E] = {}
        self.day: Dict[str, E] = {}
        self.target: Dict[str, int] = {}
        self.open: List[str] = []
        for m in ids:
            if m in ctx.approval:
                self.acc[m], self.day[m] = BoolVal(True), IntVal(ordinal(ctx.approval[m]))
                continue
            a, d = Bool("approved_%s" % m), Int("approval_day_%s" % m)
            lo = ctx.as_of_day + 1
            for co in ctx.cos:  # a milestone cannot be approved before a change that adds or re-baselines it
                for op in co["ops"]:
                    hit = (op["op"] == "add_scope_fixed" and op["milestone"]["id"] == m) or (
                        op["op"] == "rebaseline" and any(row["id"] == m for row in op["milestones"]))
                    if hit:
                        lo = max(lo, ordinal(co["effective_date"]))
            ctx.assume.append(Implies(a, And(d >= lo, d <= self.horizon)))
            ctx.assume.append(Implies(Not(a), Eq(d, self.horizon + 1)))
            base = ctx.milestone_base(m)
            tgt = ctx.py(ctx.slot("milestone_target:" + m, ordinal(base["target_date"]), self.horizon))
            self.acc[m], self.day[m], self.target[m] = a, d, max(lo, tgt)
            self.open.append(m)
        lows = {m: ctx.as_of_day + 1 for m in self.open}
        for co in ctx.cos:
            for op in co["ops"]:
                for m in self.open:
                    if (op["op"] == "add_scope_fixed" and op["milestone"]["id"] == m) or (
                            op["op"] == "rebaseline" and any(row["id"] == m for row in op["milestones"])):
                        lows[m] = max(lows[m], ordinal(co["effective_date"]))
        marks = sorted(set(dated + list(self.target.values())))

        def sample(rng: Any) -> Dict[str, Any]:
            env: Dict[str, Any] = {}
            for m in self.open:
                r = rng.random()
                if r < 0.15:
                    env["approved_%s" % m], env["approval_day_%s" % m] = False, self.horizon + 1
                    continue
                if r < 0.55:
                    day = self.target[m] + rng.choice([0, 0, 0, 0, -1, 1, 7, 30])
                elif r < 0.8 and marks:
                    day = rng.choice(marks) + rng.choice([-31, -1, 0, 1, 31])
                else:
                    day = rng.randint(lows[m], self.horizon)
                env["approved_%s" % m], env["approval_day_%s" % m] = True, min(self.horizon, max(lows[m], day))
            return env
        ctx.samplers.append(sample)
        self.all_acc = And([self.acc[m] for m in ids] + [BoolVal(bool(ids))])
        final: E = IntVal(0)
        for m in ids:
            final = Max(final, self.day[m])
        self.final_day = final
        ctx.notes.append("Each milestone not yet approved may be approved on any later date, in any order, or never. "
                         "A milestone added or re-baselined by a change order is not approved before that change takes effect.")

    def month(self, d: Any) -> E:
        if isinstance(d, E) and d.op == "int":
            d = d.args[0]
        if isinstance(d, int):
            return IntVal(D.month_index(D.from_ordinal(d)))
        expr: E = IntVal(self.hi_month + 1)
        for idx in range(self.hi_month, self.lo_month - 1, -1):
            expr = If(d <= ordinal(D.month_end(D.month_from_index(idx))), IntVal(idx), expr)
        return expr

    def fire(self, entry: Dict[str, Any]) -> Tuple[E, Any, str]:
        """(does the entry fire, the day it fires, how to describe its trigger)."""
        w = entry.get("when") or {}
        if w.get("on") == "approval" and w.get("milestone") in self.acc:
            m = w["milestone"]
            return self.acc[m], self.day[m], "when %s is approved" % m
        if w.get("on") == "final_acceptance":
            return self.all_acc, self.final_day, "at final acceptance"
        if w.get("on") == "date":
            return BoolVal(True), ordinal(w["date"]), "on %s" % D.long_date(w["date"])
        return BoolVal(False), 0, "never (unrecognised trigger)"

    def describe(self, model: Model, only: Optional[List[str]] = None) -> str:
        parts = []
        for m in self.open:
            if only is not None and m not in only:
                continue
            if model.val(self.acc[m]):
                parts.append("%s is approved on %s" % (m, _date(model.val(self.day[m]))))
            else:
                parts.append("%s is never approved" % m)
        return "; ".join(parts)


def future(ctx: Ctx) -> _Future:
    """The unknown approvals for this check, built once and shared."""
    f = getattr(ctx, "_fp_future", None)
    if f is None:
        f = _Future(ctx)
        ctx._fp_future = f  # type: ignore[attr-defined]
    return f


def forward(ctx: Ctx) -> List[Obligation]:
    if not ctx.schedule:
        return []
    f = future(ctx)
    ids = ctx.milestone_ids()
    obs: List[Obligation] = []
    pref_all = [(f.day[m], f.target[m]) for m in f.open]
    rec_terms: List[E] = []
    bill_terms: List[E] = []
    per_m: Dict[Tuple[str, str], List[E]] = {}

    for e in ctx.schedule:
        fires, fday, trig = f.fire(e)
        kind, comp, m = e.get("kind"), e.get("component"), e.get("milestone")
        amt = IntVal(int(e.get("amount", 0)))
        fired_amt = If(fires, amt, IntVal(0))
        what = "Schedule entry %s %s %s %s" % (e.get("id"), "recognises" if kind == "recognition" else "bills",
                                               usd(int(e.get("amount", 0))), trig)
        if kind == "recognition":
            rec_terms.append(fired_amt)
        elif kind == "billing":
            bill_terms.append(fired_amt)
        if comp == "milestone" and m in ids and kind in ("recognition", "billing"):
            per_m.setdefault((kind, m), []).append(fired_amt)
            if kind == "recognition":
                ok = Implies(fires, And(f.acc[m], f.month(fday) >= f.month(f.day[m])))
                inv, text = "FW-FP-1", "Revenue for milestone %s is scheduled only in or after the period of its acceptance, in every future." % m
            else:
                ok = Implies(fires, And(f.acc[m], lift(fday) >= f.day[m]))
                inv, text = "FW-FP-4", "Milestone %s is scheduled for billing only once approved, in every future." % m

            def explain(model: Model, what: str = what, m: str = m, kind: Any = kind) -> str:
                if m in ctx.approval:
                    return "%s, for milestone %s, which does not match its approval on %s." % (what, m, D.long_date(ctx.approval[m]))
                tail = ("that is revenue recognised before %s is accepted" % m) if kind == "recognition" else (
                    "that bills %s before it is approved" % m)
                return "%s, for milestone %s. If %s, %s." % (what, m, f.describe(model, [m]), tail)
            prefer = [(f.day[m], f.target[m])] if m in f.open else []
            obs.append(Obligation("%s[%s]" % (inv, e.get("id")), inv, text, ok, explain, mode="forward",
                                  added=(inv == "FW-FP-4"), prefer=prefer))
        elif comp == "holdback" and kind in ("recognition", "billing"):
            if kind == "recognition":
                ok = Implies(fires, And(f.all_acc, f.month(fday) >= f.month(f.final_day)))
            else:
                ok = Implies(fires, And(f.all_acc, lift(fday) >= f.final_day))

            def explain(model: Model, what: str = what) -> str:
                return ("%s, as the holdback. If %s, the holdback is released before final acceptance."
                        % (what, f.describe(model)))
            obs.append(Obligation("FW-FP-2[%s]" % e.get("id"), "FW-FP-2",
                                  "The holdback is scheduled only at final acceptance, in every future.",
                                  ok, explain, mode="forward", prefer=pref_all))
        else:
            obs.append(Obligation("FW-FP-6[%s]" % e.get("id"), "FP-6",
                                  "Every schedule entry is a milestone or holdback entry for this contract.",
                                  BoolVal(False),
                                  lambda model, e=e: "Schedule entry %s (%s %s%s) does not refer to a milestone or the holdback "
                                  "of this contract." % (e.get("id"), e.get("kind"), e.get("component"),
                                                         (" " + str(e.get("milestone"))) if e.get("milestone") else ""),
                                  mode="forward", added=True))

    for (kind, m), terms in sorted(per_m.items()):
        if kind == "recognition":
            prior = sum(x["l"]["amount"] for x in ctx.lines_of("milestone", m))
        else:
            prior = sum(x["i"]["amount"] for x in ctx.items_of("Milestone", milestone=m))
        total = Sum([IntVal(prior)] + terms)
        amount = ctx.m_amount(m, f.day[m])
        verb = "recognised" if kind == "recognition" else "billed"
        obs.append(Obligation("FW-FP-5[%s:%s]" % (kind, m), "FP-2" if kind == "recognition" else "FP-4",
                              "Milestone %s is never %s beyond its amount, in every future." % (m, verb),
                              Implies(f.acc[m], total <= amount),
                              lambda model, m=m, verb=verb, total=total, amount=amount: "If %s, milestone %s is %s %s in "
                              "total against an amount of %s." % (f.describe(model, [m]) or "the schedule runs as written", m,
                                                                 verb, usd(model.val(total)), usd(model.val(amount))),
                              mode="forward", added=(kind == "billing"),
                              prefer=[(f.day[m], f.target[m])] if m in f.open else []))

    fee_end = ctx.fee(f.horizon)
    rec_total = Sum([IntVal(sum(x["l"]["amount"] for x in ctx.lines))] + rec_terms)
    bill_total = Sum([IntVal(sum(x["i"]["amount"] for x in ctx.items))] + bill_terms)
    obs.append(Obligation("FW-SH-1[complete]", "SH-1",
                          "If every milestone is approved, the schedule recognises and bills exactly the contract value.",
                          Implies(f.all_acc, And(Eq(rec_total, fee_end), Eq(bill_total, fee_end))),
                          lambda model: "If every milestone is approved (%s), the schedule recognises %s and bills %s in "
                          "total. The contract value is %s." % (f.describe(model) or "all already are", usd(model.val(rec_total)),
                                                               usd(model.val(bill_total)), usd(model.val(fee_end))),
                          mode="forward", prefer=pref_all))
    obs.append(Obligation("FW-SH-3[always]", "SH-3",
                          "In every future, scheduled billing and recognition stay within the contract value.",
                          And(rec_total <= fee_end, bill_total <= fee_end),
                          lambda model: "If %s, the schedule recognises %s and bills %s against a contract value of %s." % (
                              f.describe(model) or "the schedule runs as written", usd(model.val(rec_total)),
                              usd(model.val(bill_total)), usd(model.val(fee_end))),
                          mode="forward", prefer=pref_all))
    return obs
