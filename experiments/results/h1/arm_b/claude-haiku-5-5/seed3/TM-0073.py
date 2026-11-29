import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract constants (Statement of Work and Change Orders 1-3) ----
TERM_START = datetime.date(2025, 12, 1)
TERM_END = datetime.date(2026, 5, 4)
RATE_CENTS = {
    "Solution Architect": 24500,
    "Senior Consultant": 22500,
    "QA Analyst": 12500,
}
MONTHLY_MINIMUM = 4750000  # $47,500 in cents
# Not-to-Exceed schedule by effective date (SOW base; CO1 Jan 22; CO2 Feb 24; CO3 Mar 16)
NTE_SCHEDULE = [
    (datetime.date(2000, 1, 1), 26700000),   # $267,000 original
    (datetime.date(2026, 1, 22), 34600000),  # CO1 $346,000
    (datetime.date(2026, 2, 24), 41300000),  # CO2 $413,000
    (datetime.date(2026, 3, 16), 47200000),  # CO3 $472,000
]
# Months wholly inside the Term for the Monthly Minimum
FULL_TERM_MONTHS = [(2025, 12), (2026, 1), (2026, 2), (2026, 3), (2026, 4)]
PARTIAL_MONTH_START = datetime.date(2026, 5, 1)
ALLOWED_SOURCES = ("timecard", "minimum_topup", "reversal")


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _ym_str(d):
    return "%04d-%02d" % (d.year, d.month)


def _nte_at(d):
    val = NTE_SCHEDULE[0][1]
    for eff, amt in sorted(NTE_SCHEDULE, key=lambda x: x[0]):
        if d >= eff:
            val = amt
    return val


def _int(x):
    try:
        return int(x)
    except Exception:
        return 0


def _as_list(x):
    return x if isinstance(x, list) else []


def _hours(x):
    if not isinstance(x, (list, tuple)) or len(x) != 7:
        return None
    out = []
    for v in x:
        if isinstance(v, bool) or not isinstance(v, int):
            return None
        out.append(v)
    return out


def _zsum(vals):
    total = z3.IntVal(0)
    for v in vals:
        total = total + z3.IntVal(int(v))
    return total


def _conj(parts):
    parts = list(parts)
    if not parts:
        return z3.BoolVal(True)
    return z3.And(*parts)


def _b(cond):
    return z3.BoolVal(bool(cond))


def _src(r):
    s = r.get("source")
    return s if isinstance(s, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    unknown = []
    invariants = []

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    tcs = {}
    for t in _as_list(history.get("timecards")):
        if isinstance(t, dict) and "id" in t:
            tcs[t["id"]] = t
    asg = {}
    for a in _as_list(history.get("assignments")):
        if isinstance(a, dict) and "id" in a:
            asg[a["id"]] = a

    def rate_for(t):
        a = asg.get(t.get("assignment"))
        if not isinstance(a, dict):
            return None
        return RATE_CENTS.get(a.get("role"))

    all_events = [e for e in _as_list(ledger.get("billing_events")) + _as_list(post.get("billing_events"))
                  if isinstance(e, dict)]
    all_recs = [r for r in _as_list(ledger.get("recognition")) + _as_list(post.get("recognition"))
                if isinstance(r, dict)]

    events = [(i, ev, _pd(ev.get("date"))) for i, ev in enumerate(all_events)]
    event_by_id = {}
    for i, ev, d in events:
        event_by_id.setdefault(ev.get("id"), (i, ev, d))

    tc_items, tp_items, bad_items = [], [], []
    for i, ev, d in events:
        for it in _as_list(ev.get("items")):
            if not isinstance(it, dict):
                bad_items.append((i, d, it))
                continue
            cat = it.get("category")
            if cat == "Timecard":
                tc_items.append((i, d, it))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                tp_items.append((i, d, it))
            else:
                bad_items.append((i, d, it))

    billed_amounts = [_int(it.get("amount")) for _, _, it in tc_items + tp_items]
    billed_total_expr = _zsum(billed_amounts)

    # 1. Dates and as_of
    invariants.append(("as_of_is_month_end",
                       _b(as_of == _month_end(as_of.year, as_of.month))))
    invariants.append(("event_dates_month_end_not_after_as_of", _conj(
        [_b(d is not None and d <= as_of and d == _month_end(d.year, d.month))
         for _, _, d in events])))

    # 2. Unique identifiers
    ev_ids = [ev.get("id") for _, ev, _ in events]
    rec_ids = [r.get("id") for r in all_recs]
    invariants.append(("unique_billing_event_ids", _b(len(set(ev_ids)) == len(ev_ids))))
    invariants.append(("unique_recognition_ids", _b(len(set(rec_ids)) == len(rec_ids))))

    # 3. Only item kinds this SOW allows (no milestones, retainers, deposits, true-ups, etc.)
    invariants.append(("billing_item_kinds_allowed", _b(len(bad_items) == 0)))

    # 4. Each timecard billed once
    tc_counts = collections.Counter(it.get("timecard") for _, _, it in tc_items)
    invariants.append(("timecard_billed_at_most_once",
                       _b(all(c <= 1 for c in tc_counts.values()))))

    # 5. Timecards must be approved and billable
    invariants.append(("timecard_approved_and_billable", _conj(
        [_b(tcs.get(it.get("timecard")) is not None
            and tcs[it.get("timecard")].get("status") == "Approved"
            and tcs[it.get("timecard")].get("billable") is True)
         for _, _, it in tc_items])))

    # 6. Timecard billed item matches the record: hours, work dates, role rate, amount
    parts = []
    for _, d, it in tc_items:
        t = tcs.get(it.get("timecard"))
        if t is None:
            parts.append(z3.BoolVal(False))
            continue
        ws = _pd(t.get("week_start"))
        hrs = _hours(t.get("hours_q"))
        ih = _hours(it.get("hours_q"))
        rate = rate_for(t)
        irate = _int(it.get("rate"))
        wf = _pd(it.get("work_from"))
        wt = _pd(it.get("work_to"))
        amount = _int(it.get("amount"))
        exp = 0
        exp_ok = hrs is not None and rate is not None and (sum(hrs) * rate) % 4 == 0
        if exp_ok:
            exp = (sum(hrs) * rate) // 4
        parts.append(_conj([
            _b(ws is not None and hrs is not None and ih == hrs),
            _b(ws is not None and wf == ws),
            _b(ws is not None and wt == ws + datetime.timedelta(days=6)),
            _b(rate is not None and irate == rate),
            _b(exp_ok),
            z3.IntVal(amount) == z3.IntVal(exp),
        ]))
    invariants.append(("timecard_item_matches_record_and_rate", _conj(parts)))

    # 7. Work inside the Term and not invoiced before it was performed
    parts = []
    for _, d, it in tc_items:
        t = tcs.get(it.get("timecard"))
        ws = _pd(t.get("week_start")) if t else None
        hrs = _hours(t.get("hours_q")) if t else None
        ok = ws is not None and hrs is not None and d is not None
        if ok:
            for i in range(7):
                day = ws + datetime.timedelta(days=i)
                if (day < TERM_START or day > TERM_END) and hrs[i] != 0:
                    ok = False
            ok = ok and (ws + datetime.timedelta(days=6)) <= d
        parts.append(_b(ok))
    invariants.append(("timecard_work_in_term_and_before_invoice", _conj(parts)))

    # 8. Monthly Minimum top-up for each full Term month ending on or before as_of
    parts = []
    for (y, m) in FULL_TERM_MONTHS:
        end = _month_end(y, m)
        if end > as_of:
            continue
        hourly = sum(_int(it.get("amount")) for _, d, it in tc_items
                     if d is not None and (d.year, d.month) == (y, m))
        posted = [_int(it.get("amount")) for _, d, it in tp_items
                  if d is not None and (d.year, d.month) == (y, m)]
        cum_before = sum(_int(it.get("amount")) for _, d, it in tc_items
                         if d is not None and d <= end)
        cum_before += sum(_int(it.get("amount")) for _, d, it in tp_items
                          if d is not None and d < end)
        remaining = _nte_at(end) - cum_before
        shortfall = MONTHLY_MINIMUM - hourly
        required = max(0, min(shortfall, remaining))
        parts.append(_zsum(posted) == z3.IntVal(required))
    for _, d, it in tp_items:
        if d is None:
            parts.append(z3.BoolVal(False))
            continue
        ym = (d.year, d.month)
        if ym not in FULL_TERM_MONTHS and d < PARTIAL_MONTH_START:
            parts.append(z3.BoolVal(False))
    invariants.append(("monthly_minimum_topup_exact", _conj(parts)))

    # 9. Not-to-Exceed cap on every billing event date (cumulative, as amended)
    parts = []
    for _, ev, d in events:
        if d is None:
            parts.append(z3.BoolVal(False))
            continue
        cum = [_int(it.get("amount")) for _, dd, it in tc_items + tp_items
               if dd is not None and dd <= d]
        parts.append(_zsum(cum) <= z3.IntVal(_nte_at(d)))
    invariants.append(("not_to_exceed_by_event_date", _conj(parts)))
    invariants.append(("not_to_exceed_at_as_of",
                       billed_total_expr <= z3.IntVal(_nte_at(as_of))))

    # 10. Approved, billable, eligible hours that still fit under the cap must be billed
    billed_ids = set(it.get("timecard") for _, _, it in tc_items)
    parts = []
    nte_now = _nte_at(as_of)
    for tid, t in tcs.items():
        if tid in billed_ids:
            continue
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        ws = _pd(t.get("week_start"))
        hrs = _hours(t.get("hours_q"))
        rate = rate_for(t)
        if ws is None or hrs is None or rate is None:
            continue
        if ws < TERM_START or ws > TERM_END:
            continue
        wk_end = ws + datetime.timedelta(days=6)
        if wk_end > as_of:
            continue
        post_term = any(hrs[i] != 0 for i in range(7)
                        if ws + datetime.timedelta(days=i) > TERM_END)
        if post_term:
            unknown.append("Timecard %s has hours after the Term end (2026-05-04); "
                           "no billing treatment is recorded" % tid)
            continue
        amt = (sum(hrs) * rate) // 4
        parts.append(billed_total_expr + z3.IntVal(amt) > z3.IntVal(nte_now))
    invariants.append(("eligible_unbilled_time_only_if_over_cap", _conj(parts)))

    # 11. Recognition sources allowed
    invariants.append(("recognition_sources_allowed", _conj(
        [_b(_src(r).get("type") in ALLOWED_SOURCES) for r in all_recs])))

    # 12. Recognition lines reference real billing events of the right kind
    parts = []
    for r in all_recs:
        typ = _src(r).get("type")
        if typ in ("timecard", "minimum_topup"):
            parts.append(_b(_src(r).get("billing_event") in event_by_id))
    invariants.append(("recognition_references_billing_event", _conj(parts)))

    # 13. Recognition equals billing, per event (fees earned when invoiced)
    parts = []
    for i, ev, d in events:
        eid = ev.get("id")
        tc_sum = [_int(it.get("amount")) for j, _, it in tc_items if j == i]
        tp_sum = [_int(it.get("amount")) for j, _, it in tp_items if j == i]
        rec_tc = [_int(r.get("amount")) for r in all_recs
                  if _src(r).get("type") == "timecard" and _src(r).get("billing_event") == eid]
        rec_tp = [_int(r.get("amount")) for r in all_recs
                  if _src(r).get("type") == "minimum_topup" and _src(r).get("billing_event") == eid]
        parts.append(_zsum(rec_tc) == _zsum(tc_sum))
        parts.append(_zsum(rec_tp) == _zsum(tp_sum))
    invariants.append(("recognition_equals_billing_per_event", _conj(parts)))

    # 14. Recognition period is the invoice month
    parts = []
    for r in all_recs:
        typ = _src(r).get("type")
        if typ in ("timecard", "minimum_topup"):
            ref = event_by_id.get(_src(r).get("billing_event"))
            if ref is None or ref[2] is None:
                parts.append(z3.BoolVal(False))
            else:
                parts.append(_b(r.get("period") == _ym_str(ref[2])))
    invariants.append(("recognition_period_is_invoice_month", _conj(parts)))

    # 15. Reversals are explicit, reference an existing line, undo it exactly, and give a reason
    rec_by_id = {}
    for r in all_recs:
        rec_by_id.setdefault(r.get("id"), r)
    rev_targets = collections.Counter(_src(r).get("reverses") for r in all_recs
                                      if _src(r).get("type") == "reversal")
    parts = []
    for r in all_recs:
        if _src(r).get("type") != "reversal":
            continue
        orig = rec_by_id.get(_src(r).get("reverses"))
        reason = _src(r).get("reason")
        cond_ok = (orig is not None and orig is not r
                   and _src(orig).get("type") != "reversal"
                   and isinstance(reason, str) and reason.strip() != ""
                   and rev_targets.get(_src(r).get("reverses"), 0) <= 1
                   and _int(r.get("amount")) < 0)
        if orig is not None and cond_ok:
            parts.append(z3.IntVal(_int(r.get("amount"))) == z3.IntVal(-_int(orig.get("amount"))))
        else:
            parts.append(z3.BoolVal(False))
    invariants.append(("reversals_explicit_and_exact", _conj(parts)))

    # Judgment items the Statement of Work leaves open
    if as_of >= PARTIAL_MONTH_START:
        unknown.append("May 2026 is only partly inside the Term (ends 2026-05-04); the Statement "
                       "of Work does not record whether the Monthly Minimum applies to May")

    return {"invariants": invariants, "unknown": unknown}
