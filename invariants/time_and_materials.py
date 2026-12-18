"""Time-and-materials contracts, with or without a billing cap.

From the brief:
  TM-1  Each billed line equals hours times the rate-card rate for that role on that date
        (rate changes respect effective dates).
  TM-2  Cumulative billing does not exceed the cap (also the shared rule SH-3).
  SH-1  Recognised revenue equals billed value when the term is over.
Added by the library author (reported separately as `added`):
  TM-3  No approved hour is billed twice.
  TM-4  Revenue is not recognised ahead of billing.
  TM-6  Only timecard entries are valid on a Time and Materials project.

Forward (FW-TM-1): for a re-plan or change request, in every future in which each
assigned person logs no more than their scheduled hours, billing stays within the cap.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from core import dates as D
from core.units import hrs, usd
from invariants.base import Ctx, Obligation, ordinal
from invariants.smt import And, BoolVal, E, Eq, Int, IntVal, Model, Or, Sum

NAME = "time_and_materials"
SHAPES = {"time_and_materials"}
CLAUSES = {"rate_card", "billing_cap", "judgment"}
OPS = {"set_rate", "set_cap", "extend_term"}
ADDED = {"TM-3", "TM-4", "TM-6"}


def _date(day: int) -> str:
    return D.long_date(D.from_ordinal(day))


def _rate_source(ctx: Ctx, role: str, day: int) -> str:
    co = ctx.co(ctx.holder("rate:" + role, day))
    if co is None:
        return "the base rate card"
    return "Change Order %s, effective %s" % (co["id"], D.long_date(co["effective_date"]))


def _cap_source(ctx: Ctx, day: int) -> str:
    co = ctx.co(ctx.holder("cap", day))
    return "the base contract" if co is None else "Change Order %s, effective %s" % (co["id"], D.long_date(co["effective_date"]))


def _future_rate_note(ctx: Ctx, role: str, day: int, rate: int) -> str:
    """If the rate used belongs to a change order not yet in effect on the work day, say so."""
    for eff, v, co in ctx.taking_ops("rate:" + role):
        if v == rate and eff > day:
            return " The rate billed is the one set by Change Order %s, which does not take effect until %s." % (co, _date(eff))
    return ""


def ledger(ctx: Ctx) -> List[Obligation]:
    obs: List[Obligation] = []
    touched: List[str] = []

    for r in ctx.items:
        if not r["new"]:
            continue
        it, day = r["i"], r["day"]
        if it.get("category") != "Timecard":
            obs.append(Obligation("TM-6[%s]" % it.get("id"), "TM-6",
                                  "Only timecard items are valid on a Time and Materials project.", BoolVal(False),
                                  lambda model, it=it: "Billing Event Item %s is a %s%s item for %s. This is a Time and "
                                  "Materials project: only approved timecard hours can be billed." % (
                                      it.get("id"), it.get("category"), (" (" + it["component"] + ")") if it.get("component") else "",
                                      usd(it.get("amount", 0))), added=True))
            continue
        tc = ctx.timecards.get(it.get("timecard"))
        role = ctx.tc_role(tc) if tc else None
        if tc is None or role is None:
            obs.append(Obligation("TM-1[%s]" % it.get("id"), "TM-1", "Each billed line is for an approved timecard.",
                                  BoolVal(False),
                                  lambda model, it=it: "Billing Event Item %s bills timecard %s, which does not exist on this "
                                  "project." % (it.get("id"), it.get("timecard"))))
            continue
        wf, wt = it.get("work_from", ""), it.get("work_to", "")
        week_end = D.add_days(tc["week_start"], 6)
        days = [(d, q) for d, q in ctx.tc_days(tc) if wf <= d <= wt]
        avail = sum(q for _, q in days)
        counts = BoolVal(ctx.tc_counts(tc))
        in_range = BoolVal(bool(wf) and tc["week_start"] <= wf <= wt <= week_end and ordinal(wt) <= day)
        hours_ok = And(IntVal(it["hours_q"]) > 0, IntVal(it["hours_q"]) <= avail)
        rate_checks = [(d, Eq(ctx.rate(role, ordinal(d)), it["rate"])) for d, _ in days]
        rate_ok = And([c for _, c in rate_checks] + [IntVal(it["rate"]) > 0])
        amount_ok = Eq(IntVal(4) * it["amount"], IntVal(it["hours_q"]) * it["rate"])

        def explain(model: Model, it: Dict[str, Any] = it, tc: Dict[str, Any] = tc, role: str = role, day: int = day,
                    counts: E = counts, in_range: E = in_range, hours_ok: E = hours_ok, avail: int = avail,
                    rate_checks: List[Tuple[str, E]] = rate_checks, amount_ok: E = amount_ok) -> str:
            head = "Billing Event Item %s bills timecard %s (%s)" % (it["id"], tc["id"], role)
            if not model.val(counts):
                why = "is not billable" if tc.get("billable") is not True else "has status %s, not Approved" % tc.get("status")
                return "%s, but that timecard %s." % (head, why)
            if not model.val(in_range):
                return "%s for work from %s to %s in a Billing Event dated %s. That range is not inside the timecard's week " \
                       "or runs past the event date." % (head, it.get("work_from"), it.get("work_to"), _date(day))
            if not model.val(hours_ok):
                return "%s for %s hours between %s and %s, but the timecard has %s approved hours in that range." % (
                    head, hrs(it["hours_q"]), D.long_date(it["work_from"]), D.long_date(it["work_to"]), hrs(avail))
            for d, c in rate_checks:
                if not model.val(c):
                    due = ctx.py(ctx.rate(role, ordinal(d)))
                    return "%s at %s an hour for work on %s. The rate in effect for %s on that day is %s an hour (%s).%s" % (
                        head, usd(it["rate"]), D.long_date(d), role, usd(due), _rate_source(ctx, role, ordinal(d)),
                        _future_rate_note(ctx, role, ordinal(d), it["rate"]))
            if not model.val(amount_ok):
                return "%s: %s hours at %s an hour is %s, but the line amount is %s." % (
                    head, hrs(it["hours_q"]), usd(it["rate"]), usd(it["hours_q"] * it["rate"] // 4), usd(it["amount"]))
            return "%s at a rate that is not a valid rate." % head
        obs.append(Obligation("TM-1[%s]" % it["id"], "TM-1",
                              "Billed line %s equals approved hours times the rate in effect on the day worked." % it["id"],
                              And(counts, in_range, hours_ok, rate_ok, amount_ok), explain))
        if tc["id"] not in touched:
            touched.append(tc["id"])

    for tid in touched:  # TM-3
        tc = ctx.timecards[tid]
        role = ctx.tc_role(tc)
        mine = [x["i"] for x in ctx.items_of("Timecard", timecard=tid)]
        days = ctx.tc_days(tc)
        total = sum(q for _, q in days)
        checks = [Sum([IntVal(i["hours_q"]) for i in mine]) <= total]
        runs: List[List[Tuple[str, int]]] = []
        for d, q in days:  # split the week where the rate changes
            rate = ctx.py(ctx.rate(role, ordinal(d)))
            if runs and runs[-1][0][2] == rate:  # type: ignore[index]
                runs[-1].append((d, q, rate))  # type: ignore[arg-type]
            else:
                runs.append([(d, q, rate)])  # type: ignore[list-item]
        if len(runs) > 1:
            for run in runs:
                lo, hi = run[0][0], run[-1][0]
                inside = [i for i in mine if lo <= i.get("work_from", "") and i.get("work_to", "") <= hi]
                checks.append(Sum([IntVal(i["hours_q"]) for i in inside]) <= sum(x[1] for x in run))
        billed_q = sum(i["hours_q"] for i in mine)
        obs.append(Obligation("TM-3[%s]" % tid, "TM-3", "Timecard %s is not billed for more hours than were approved." % tid,
                              And(checks),
                              lambda model, tid=tid, billed_q=billed_q, total=total, mine=mine: "Timecard %s has %s approved "
                              "hours, but Billing Event Items %s bill %s hours of it in total: the same hours are billed "
                              "more than once." % (tid, hrs(total), ", ".join(i["id"] for i in mine), hrs(billed_q)),
                              added=True))

    for day in sorted({r["day"] for r in ctx.items if r["new"] and r["i"].get("category") == "Timecard"} if ctx.has_cap else ()):  # TM-2
        cum = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Timecard") if x["day"] <= day])
        cap = ctx.cap(day)
        within = cum <= cap
        obs.append(Obligation("TM-2[%s]" % D.from_ordinal(day), "TM-2",
                              "Cumulative billing through %s does not exceed the billing cap." % _date(day),
                              Or(within, ctx.overrun_free) if ctx.overrun_free is not None else within,
                              lambda model, day=day, cum=cum, cap=cap: "Cumulative time billing reaches %s on %s. The billing "
                              "cap in effect on that date is %s (%s), so this is %s over the cap without an approved change "
                              "order." % (usd(model.val(cum)), _date(day), usd(model.val(cap)), _cap_source(ctx, day),
                                          usd(model.val(cum) - model.val(cap)))))

    for r in ctx.lines:
        if not r["new"]:
            continue
        ln = r["l"]
        t = ln["source"].get("type")
        if t == "timecard":
            ev = ctx.event_by_id.get(ln["source"].get("billing_event"))
            ok = ev is not None and any(i.get("category") == "Timecard" for i in ev.get("items", []))
            if not ok:
                obs.append(Obligation("TM-4[%s]" % ln["id"], "TM-4", "Each revenue line refers to a billing event with timecard items.",
                                      BoolVal(False),
                                      lambda model, ln=ln: "Recognition line %s recognises %s against Billing Event %s, which "
                                      "has no timecard items or does not exist." % (ln["id"], usd(ln["amount"]),
                                                                                    ln["source"].get("billing_event")), added=True))
        elif t != "reversal":
            obs.append(Obligation("TM-6[%s]" % ln["id"], "TM-6", "Only timecard revenue is valid on a Time and Materials project.",
                                  BoolVal(False),
                                  lambda model, ln=ln: "Recognition line %s recognises %s of %s revenue. This is a Time and "
                                  "Materials project: revenue comes only from billed timecard hours." % (
                                      ln["id"], usd(ln["amount"]), ln["source"].get("type")), added=True))

    periods = {r["p"] for r in ctx.lines if r["new"]} | {D.month_index(r["e"]["date"]) for r in ctx.events if r["new"]}
    for p in sorted(periods):  # TM-4
        month = D.month_from_index(p)
        rec = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines_of("timecard") if x["p"] <= p])
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items_of("Timecard") if x["day"] <= ordinal(D.month_end(month))])
        obs.append(Obligation("TM-4[%s]" % month, "TM-4",
                              "Through %s, recognised revenue does not run ahead of billed timecard value." % D.month_label(month),
                              rec <= billed,
                              lambda model, month=month, rec=rec, billed=billed: "Through %s, recognised revenue is %s but "
                              "billed timecard value is only %s." % (D.month_label(month), usd(model.val(rec)), usd(model.val(billed))),
                              added=True))

    if ctx.as_of >= ctx.end_date():  # SH-1 at the end of the term
        rec = Sum([IntVal(x["l"]["amount"]) for x in ctx.lines])
        billed = Sum([IntVal(x["i"]["amount"]) for x in ctx.items])
        obs.append(Obligation("SH-1[complete]", "SH-1",
                              "After the end of the term, total recognised revenue equals total billed.",
                              Eq(rec, billed),
                              lambda model, rec=rec, billed=billed: "The term has ended, but recognised revenue is %s and "
                              "billing is %s." % (usd(model.val(rec)), usd(model.val(billed)))))
    return obs


def forward(ctx: Ctx) -> List[Obligation]:
    if ctx.action.get("type") not in ("change_request", "replan"):
        return []
    plan = [a for a in ctx.planned_assignments if a["end_date"] > ctx.as_of]
    if not plan:
        return []
    start = ctx.as_of_day + 1
    end = max(ordinal(a["end_date"]) for a in plan)
    cuts = set()
    month = D.month_of(D.from_ordinal(start))
    while ordinal(D.month_start(month)) <= end:
        cuts.add(ordinal(D.month_end(month)) + 1)
        month = D.add_months(month, 1)
    for role in ctx.roles():
        cuts |= {eff for eff, _, _ in ctx.taking_ops("rate:" + role)}
    cuts |= {eff for eff, _, _ in ctx.taking_ops("cap")} | {g for g, _ in ctx.overrun_grants}
    points = sorted({start} | {c for c in cuts if start < c <= end})
    segments = [(points[i], (points[i + 1] - 1) if i + 1 < len(points) else end) for i in range(len(points))]

    obs: List[Obligation] = []
    seg_terms: List[Tuple[int, E]] = []        # (segment end day, 4 x billing value in the segment)
    hours_vars: List[Tuple[E, int]] = []
    seg_hours: List[Tuple[int, E, int]] = []   # (segment end day, hours logged, hours scheduled)
    for lo, hi in segments:
        for a in plan:
            a_lo, a_hi = max(lo, ordinal(a["start_date"])), min(hi, ordinal(a["end_date"]))
            sched = sum(a["weekday_hours_q"][D.weekday(D.from_ordinal(d))] for d in range(a_lo, a_hi + 1)) if a_lo <= a_hi else 0
            if sched <= 0:
                continue
            rate = ctx.py(ctx.rate(a["role"], lo))
            if rate <= 0:
                obs.append(Obligation("FW-TM-0[%s]" % a["id"], "TM-1", "Every assigned role has a rate on the rate card.",
                                      BoolVal(False),
                                      lambda model, a=a, lo=lo: "Assignment %s schedules a %s from %s, but the rate card has no "
                                      "rate for that role on that date." % (a["id"], a["role"], _date(lo)), mode="forward"))
                continue
            h = Int("hours_%s_%s" % (a["id"], D.from_ordinal(lo).replace("-", "")))
            ctx.assume.append(And(h >= 0, h <= sched))
            hours_vars.append((h, sched))
            seg_hours.append((hi, h, sched))
            seg_terms.append((hi, h * rate))

    names = [(h.args[0], sched) for h, sched in hours_vars]
    ctx.samplers.append(lambda rng: {n: (s if rng.random() < 0.6 else rng.randint(0, s)) for n, s in names})

    backlog = 0  # approved hours not yet billed, at the rate for the day worked
    for tc in ctx.timecards.values():
        role = ctx.tc_role(tc)
        if not ctx.tc_counts(tc) or role is None:
            continue
        worth = sum(q * ctx.py(ctx.rate(role, ordinal(d))) for d, q in ctx.tc_days(tc)) // 4
        billed = sum(x["i"]["amount"] for x in ctx.items_of("Timecard", timecard=tc["id"]))
        backlog += max(0, worth - billed)
    base4 = 4 * (sum(x["i"]["amount"] for x in ctx.items_of("Timecard")) + backlog)
    ctx.notes.append("Each assigned person logs between zero and their scheduled hours in every period, and every "
                     "approved hour is billed at the rate in effect on the day it is worked.")

    runs = sorted({hi for hi, _ in seg_terms}) if ctx.has_cap else []    # no cap, nothing to stay under
    for run in runs:
        cum4 = Sum([IntVal(base4)] + [t for hi, t in seg_terms if hi <= run])
        cap = ctx.cap(run)
        within = cum4 <= IntVal(4) * cap

        def explain(model: Model, run: int = run, cum4: E = cum4, cap: E = cap) -> str:
            logged = sum(model.val(h) for hi, h, _ in seg_hours if hi <= run)
            sched = sum(s for hi, _, s in seg_hours if hi <= run)
            return ("If the team logs %s of the %s hours scheduled between now and %s, time billing reaches %s by that "
                    "date. The billing cap in effect then is %s (%s). Work beyond the cap cannot be billed without a "
                    "change order." % (hrs(logged), hrs(sched), _date(run), usd(model.val(cum4) // 4), usd(model.val(cap)),
                                       _cap_source(ctx, run)))
        obs.append(Obligation("FW-TM-1[%s]" % D.from_ordinal(run), "TM-2",
                              "In every future, cumulative billing through %s stays within the billing cap." % _date(run),
                              Or(within, ctx.overrun_free) if ctx.overrun_free is not None else within,
                              explain, mode="forward", prefer=[(h, s) for hi, h, s in seg_hours if hi <= run]))
    return obs
