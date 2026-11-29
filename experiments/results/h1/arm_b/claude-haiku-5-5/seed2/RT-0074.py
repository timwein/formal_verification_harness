import datetime
from collections import Counter

import z3

# ---- Contract constants (Retainer Services Agreement, no change orders on file) ----
FEE_CENTS = 460000                      # $4,600 monthly retainer
INCLUDED_Q_PER_MONTH = 80               # 20 hours = 80 quarter-hours per month
CARRY_CAP_Q = 80                        # carried balance never exceeds 20 hours
RATE_CENTS_PER_HOUR = 26500             # $265 per hour overage
CENTS_PER_QUARTER_HOUR = RATE_CENTS_PER_HOUR // 4   # 6625, exact (whole-dollar rate)

TERM_START = "2025-08-01"
TERM_END = "2026-02-28"
MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
QUARTERS = [
    {"months": ["2025-08", "2025-09", "2025-10"], "start": "2025-08-01", "end": "2025-10-31"},
    {"months": ["2025-11", "2025-12", "2026-01"], "start": "2025-11-01", "end": "2026-01-31"},
    {"months": ["2026-02"], "start": "2026-02-01", "end": "2026-02-28"},
]

MISC = "Miscellaneous Adjustment"
RET_COMP = "retainer_fee"
TU_COMP = "true_up"
ALLOWED_CATEGORIES = {MISC}
ALLOWED_COMPONENTS = {RET_COMP, TU_COMP}
ALLOWED_SOURCES = {"retainer_fee", "true_up", "reversal"}
PENDING_STATUSES = {"Saved", "Submitted"}


def _date(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _b(x):
    return z3.BoolVal(bool(x))


def _int_eq(value, const):
    if isinstance(value, bool) or not isinstance(value, int):
        return z3.BoolVal(False)
    return z3.IntVal(value) == z3.IntVal(const)


def _conj(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    unknown = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))], "unknown": []}
    as_of_m = as_of.isoformat()[:7]

    post = action.get("post") or {}
    bills = [ev for ev in (list(ledger.get("billing_events") or []) +
                           list(post.get("billing_events") or [])) if isinstance(ev, dict)]
    recs = [r for r in (list(ledger.get("recognition") or []) +
                        list(post.get("recognition") or [])) if isinstance(r, dict)]

    items = []
    for ev in bills:
        for it in (ev.get("items") or []):
            if isinstance(it, dict):
                items.append((ev, it))

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    rev_refs = Counter(src(r).get("reverses") for r in recs if src(r).get("type") == "reversal")
    id_map = {}
    for r in recs:
        if r.get("id") is not None:
            id_map[r.get("id")] = r

    def is_live(r):
        rid = r.get("id")
        return rid is not None and rev_refs.get(rid, 0) == 0

    # Quarters that have ended on or before as_of, with computed overage (quarter-hours).
    ended = []
    for q in QUARTERS:
        if _date(q["end"]) <= as_of:
            ended.append(q)
        else:
            break

    def hours_in(qs, qe):
        total = 0
        for tc in (history.get("timecards") or []):
            if not isinstance(tc, dict):
                continue
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = _date(tc.get("week_start"))
            if ws is None:
                continue
            for i, h in enumerate((tc.get("hours_q") or [])[:7]):
                d = ws + datetime.timedelta(days=i)
                if qs <= d <= qe and d <= as_of:
                    if isinstance(h, int) and not isinstance(h, bool):
                        total += h
                    else:
                        unknown.append("non-integer hours on timecard %s" % tc.get("id"))
        return total

    overage = {}   # quarter end string -> expected quarter-hours
    carry = 0
    for q in ended:
        qs = _date(q["start"])
        qe = _date(q["end"])
        incl = INCLUDED_Q_PER_MONTH * len(q["months"])
        used = hours_in(qs, qe)
        overage[q["end"]] = max(0, used - incl - carry)
        carry = min(CARRY_CAP_Q, max(0, incl + carry - used))

    # Pending timecards in a closed quarter could still change the overage.
    for q in ended:
        qs = _date(q["start"])
        qe = _date(q["end"])
        for tc in (history.get("timecards") or []):
            if not isinstance(tc, dict):
                continue
            if tc.get("status") not in PENDING_STATUSES or tc.get("billable") is not True:
                continue
            ws = _date(tc.get("week_start"))
            if ws is None:
                continue
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                if qs <= d <= qe:
                    unknown.append("pending billable timecard %s in quarter ending %s may change overage"
                                   % (tc.get("id"), q["end"]))
                    break

    ended_ends = {q["end"] for q in ended}
    invs = []

    # 1. Billing dated no later than as_of.
    invs.append(("billing events dated on or before as_of", _conj(
        _b(_date(ev.get("date")) is not None and _date(ev.get("date")) <= as_of) for ev in bills)))

    # 2. Unique ids.
    bill_ids = [ev.get("id") for ev in bills]
    rec_ids = [r.get("id") for r in recs]
    uniq = (all(isinstance(i, str) for i in bill_ids) and all(isinstance(i, str) for i in rec_ids)
            and len(set(bill_ids)) == len(bill_ids) and len(set(rec_ids)) == len(rec_ids))
    invs.append(("unique billing and recognition ids", _b(uniq)))

    # 3. Only contract billing categories (no hourly timecard, milestone billing).
    invs.append(("only contract billing categories", _conj(
        _b(it.get("category") in ALLOWED_CATEGORIES) for _, it in items)))

    # 4. Only contract adjustment components (no holdback, deposit, top-up, descope).
    invs.append(("only contract adjustment components", _conj(
        _b(it.get("component") in ALLOWED_COMPONENTS)
        for _, it in items if it.get("category") == MISC)))

    # 5. Only contract recognition sources.
    invs.append(("only contract recognition sources", _conj(
        _b(src(r).get("type") in ALLOWED_SOURCES) for r in recs)))

    # 6. Retainer billing: contract fee, term month, invoiced on the first day of the month.
    rets = [(ev, it) for ev, it in items
            if it.get("category") == MISC and it.get("component") == RET_COMP]
    ret_exprs = []
    for ev, it in rets:
        m = it.get("month")
        ok_month = isinstance(m, str) and m in MONTHS and m <= as_of_m
        ret_exprs.append(_b(ok_month))
        ret_exprs.append(_int_eq(it.get("amount"), FEE_CENTS))
        ret_exprs.append(_b(isinstance(m, str) and ev.get("date") == m + "-01"))
    invs.append(("retainer billed at contract fee on first of month", _conj(ret_exprs)))

    # 7. Retainer billed exactly once for each elapsed month.
    billed_once = []
    for m in MONTHS:
        if m <= as_of_m:
            cnt = sum(1 for _, it in rets if it.get("month") == m)
            billed_once.append(z3.IntVal(cnt) == z3.IntVal(1))
    invs.append(("retainer billed once per elapsed month", _conj(billed_once)))

    # 8. Retainer recognition: live lines at fee, in their month, period = month.
    live_ret = [r for r in recs if src(r).get("type") == "retainer_fee" and is_live(r)]
    ret_rec_exprs = []
    for r in live_ret:
        s = src(r)
        m = s.get("month")
        ret_rec_exprs.append(_b(isinstance(m, str) and m in MONTHS and m <= as_of_m))
        ret_rec_exprs.append(_int_eq(r.get("amount"), FEE_CENTS))
        ret_rec_exprs.append(_b(isinstance(m, str) and r.get("period") == m))
    invs.append(("retainer recognised at fee in its month", _conj(ret_rec_exprs)))

    # 9. Retainer recognised exactly once per elapsed month (live lines).
    rec_once = []
    for m in MONTHS:
        if m <= as_of_m:
            cnt = sum(1 for r in live_ret if src(r).get("month") == m)
            rec_once.append(z3.IntVal(cnt) == z3.IntVal(1))
    invs.append(("retainer recognised once per elapsed month", _conj(rec_once)))

    # 10. True-up billing equals overage at quarter end.
    tu_bill_exprs = []
    for ev, it in items:
        if it.get("category") == MISC and it.get("component") == TU_COMP:
            qe = it.get("quarter_end")
            tu_bill_exprs.append(_b(qe in ended_ends))
            if qe in ended_ends:
                h = overage[qe]
                tu_bill_exprs.append(_int_eq(it.get("hours_q"), h))
                tu_bill_exprs.append(_int_eq(it.get("rate"), RATE_CENTS_PER_HOUR))
                tu_bill_exprs.append(_int_eq(it.get("amount"), h * CENTS_PER_QUARTER_HOUR))
                tu_bill_exprs.append(_b(ev.get("date") == qe))
    for q in ended:
        qe = q["end"]
        h = overage[qe]
        cnt = sum(1 for ev, it in items
                  if it.get("category") == MISC and it.get("component") == TU_COMP
                  and it.get("quarter_end") == qe)
        tu_bill_exprs.append(z3.IntVal(cnt) == z3.IntVal(1 if h > 0 else 0))
    invs.append(("true-up billed at overage on quarter end", _conj(tu_bill_exprs)))

    # 11. True-up recognition equals overage, in the final month of the quarter.
    tu_rec_exprs = []
    for r in recs:
        if src(r).get("type") == "true_up":
            qe = src(r).get("quarter_end")
            tu_rec_exprs.append(_b(qe in ended_ends))
            if qe in ended_ends:
                tu_rec_exprs.append(_b(r.get("period") == _final_month(qe, QUARTERS)))
    for q in ended:
        qe = q["end"]
        h = overage[qe]
        live_tu = [r for r in recs if src(r).get("type") == "true_up"
                   and src(r).get("quarter_end") == qe and is_live(r)]
        tu_rec_exprs.append(z3.IntVal(len(live_tu)) == z3.IntVal(1 if h > 0 else 0))
        for r in live_tu:
            tu_rec_exprs.append(_int_eq(r.get("amount"), h * CENTS_PER_QUARTER_HOUR))
    invs.append(("true-up recognised at overage in final month", _conj(tu_rec_exprs)))

    # 12. Reversals are explicit, match the reversed line, and reverse each line once.
    rev_exprs = []
    for r in recs:
        s = src(r)
        if s.get("type") != "reversal":
            continue
        ref = s.get("reverses")
        tgt = id_map.get(ref)
        rev_exprs.append(_b(tgt is not None))
        if tgt is not None:
            rev_exprs.append(_b(src(tgt).get("type") != "reversal"))
            rev_exprs.append(_b(rev_refs.get(ref, 0) == 1))
            ta = tgt.get("amount")
            ra = r.get("amount")
            if isinstance(ta, int) and not isinstance(ta, bool):
                rev_exprs.append(_int_eq(ra, -ta))
            else:
                rev_exprs.append(z3.BoolVal(False))
        reason = s.get("reason")
        rev_exprs.append(_b(isinstance(reason, str) and reason.strip() != ""))
        rev_exprs.append(_b(isinstance(r.get("period"), str) and r.get("period") <= as_of_m))
    invs.append(("reversals valid and explicit", _conj(rev_exprs)))

    # 13. Recognition periods not after the as_of month.
    invs.append(("recognition periods not after as_of", _conj(
        _b(isinstance(r.get("period"), str) and r.get("period") <= as_of_m) for r in recs)))

    return {"invariants": invs, "unknown": unknown}


def _final_month(qe, quarters):
    for q in quarters:
        if q["end"] == qe:
            return q["months"][-1]
    return None
