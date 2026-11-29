import datetime
import calendar
import math
import itertools
import collections
import functools
import z3

# ---- Contract constants (Statement of Work, Time and Materials) ----
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
NTE_CENTS = 26600000  # $266,000 not-to-exceed for hourly fees
ROLE_RATE_CENTS = {"Engagement Manager": 31500, "Consultant": 19000}  # $315/h, $190/h
ALLOWED_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}
BILLABLE_STATUS = "Approved"
BIG = 10 ** 15


def _I(x):
    return z3.IntVal(int(x))


def _B(x):
    return z3.BoolVal(bool(x))


def _all(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _sum_expr(xs):
    return functools.reduce(lambda a, b: a + b,
                            [z3.IntVal(int(x)) for x in xs],
                            z3.IntVal(0))


def _d(s):
    return datetime.date.fromisoformat(s)


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _check(history, ledger, action):
    as_of = _d(action["as_of"])
    post = action.get("post", {}) or {}
    led_be = list(ledger.get("billing_events", []) or [])
    led_rec = list(ledger.get("recognition", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    new_rec = list(post.get("recognition", []) or [])
    all_be = led_be + new_be
    all_rec = led_rec + new_rec
    new_be_ids = {b["id"] for b in new_be}

    tcs = {t["id"]: t for t in (history.get("timecards", []) or [])}
    asg = {a["id"]: a for a in (history.get("assignments", []) or [])}

    inv = []

    def add(name, expr):
        inv.append((name, expr))

    # ---- identifiers unique ----
    be_ids = [b["id"] for b in all_be]
    rec_ids = [r["id"] for r in all_rec]
    add("unique_ids", _B(len(set(be_ids)) == len(be_ids) and len(set(rec_ids)) == len(rec_ids)))

    # ---- invoices issued on the last day of the month, dated as_of ----
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    as_of_is_month_end = as_of.day == last_day
    dates_ok = all(_d(b["date"]) == as_of for b in new_be)
    add("invoice_dated_on_month_end", _B(as_of_is_month_end and dates_ok))

    # ---- only allowed billing categories (contract only bills hourly timecards) ----
    cat_ok = []
    for b in all_be:
        for it in (b.get("items", []) or []):
            cat_ok.append(_B(it.get("category") in ALLOWED_CATEGORIES))
    add("only_timecard_billing_allowed", _all(cat_ok))

    # ---- timecard item checks ----
    status_c, window_c, hours_c, rate_c, amt_c = [], [], [], [], []
    item_amounts = []
    cover = collections.Counter()
    covered = set()
    for b in all_be:
        for it in (b.get("items", []) or []):
            if it.get("category") != "Timecard":
                continue
            tc = tcs.get(it.get("timecard"))
            if tc is None:
                status_c.append(_B(False))
                window_c.append(_B(False))
                hours_c.append(_B(False))
                rate_c.append(_B(False))
                amt_c.append(_B(False))
                item_amounts.append(_I(0))
                continue
            status_c.append(_B(tc.get("status") == BILLABLE_STATUS and tc.get("billable") is True))
            ws = _d(tc["week_start"])
            d1 = _d(it["work_from"])
            d2 = _d(it["work_to"])
            n = (d2 - d1).days
            if n < 0 or n > 6:
                days = []
            else:
                days = [d1 + datetime.timedelta(days=j) for j in range(n + 1)]
            idx = [(d - ws).days for d in days]
            in_week = len(days) > 0 and all(0 <= i <= 6 for i in idx)
            term_ok = all(TERM_START <= d <= TERM_END and d <= as_of for d in days)
            window_c.append(_B(in_week and term_ok))
            hrs = sum(int(h) for h in it["hours_q"])
            if in_week:
                expected = sum(int(tc["hours_q"][i]) for i in idx)
                for i in idx:
                    cover[(it["timecard"], i)] += 1
                    covered.add((it["timecard"], i))
            else:
                expected = -1
            hours_c.append(z3.And(z3.IntVal(hrs) == z3.IntVal(expected),
                                  z3.IntVal(hrs) >= 0,
                                  _B(in_week)))
            role = (asg.get(tc.get("assignment"), {}) or {}).get("role")
            rr = ROLE_RATE_CENTS.get(role, -1)
            rate_c.append(z3.And(_B(rr > 0), z3.IntVal(int(it["rate"])) == z3.IntVal(rr)))
            amt = int(it["amount"])
            amt_c.append(z3.IntVal(amt) * 4 == z3.IntVal(hrs) * z3.IntVal(int(it["rate"])))
            item_amounts.append(_I(amt))

    add("timecard_approved_and_billable", _all(status_c))
    add("work_dates_in_week_term_and_not_future", _all(window_c))
    add("billed_hours_match_timecard", _all(hours_c))
    add("rate_matches_role", _all(rate_c))
    add("amount_equals_hours_times_rate", _all(amt_c))
    add("no_double_billing_of_hours",
        _all([_B(cnt <= 1) for cnt in cover.values()]))

    # ---- not-to-exceed cap on hourly fees ----
    billed_total = _sum_expr([0]) if False else functools.reduce(
        lambda a, b: a + b, item_amounts, z3.IntVal(0))
    add("hourly_fees_within_not_to_exceed", billed_total <= z3.IntVal(NTE_CENTS))

    # ---- no omission of approved, billable, uninvoiced hours (except NTE-limited) ----
    R = 0
    minunit = None
    for tid, tc in tcs.items():
        if not (tc.get("status") == BILLABLE_STATUS and tc.get("billable") is True):
            continue
        role = (asg.get(tc.get("assignment"), {}) or {}).get("role")
        if role not in ROLE_RATE_CENTS:
            continue
        rate = ROLE_RATE_CENTS[role]
        ws = _d(tc["week_start"])
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if not (TERM_START <= day <= min(TERM_END, as_of)):
                continue
            h = int(tc["hours_q"][i])
            if h <= 0 or (tid, i) in covered:
                continue
            R += h * rate // 4
            unit = rate // 4
            minunit = unit if minunit is None else min(minunit, unit)
    if minunit is None:
        minunit = BIG
    remaining_cap = z3.IntVal(NTE_CENTS) - billed_total
    add("no_omitted_billable_hours",
        z3.Or(z3.IntVal(R) == 0, remaining_cap < z3.IntVal(minunit)))

    # ---- recognition: allowed sources and types ----
    type_c = []
    for r in all_rec:
        src = r.get("source", {}) or {}
        type_c.append(_B(src.get("type") in ALLOWED_REC_TYPES))
    add("recognition_source_allowed", _all(type_c))

    # ---- recognition lines referencing billing events exist ----
    be_by_id = {b["id"]: b for b in all_be}
    rec_by_id = {r["id"]: r for r in all_rec}
    ref_c = []
    for r in all_rec:
        src = r.get("source", {}) or {}
        if src.get("type") == "timecard":
            ref_c.append(_B(src.get("billing_event") in be_by_id))
    add("timecard_recognition_refers_to_billing", _all(ref_c))

    # ---- reversals: explicit, against an existing line, exact negation, once ----
    reversal_counts = collections.Counter()
    for r in all_rec:
        src = r.get("source", {}) or {}
        if src.get("type") == "reversal":
            reversal_counts[src.get("reverses")] += 1
    rev_c = []
    for r in all_rec:
        src = r.get("source", {}) or {}
        if src.get("type") != "reversal":
            continue
        orig = rec_by_id.get(src.get("reverses"))
        reason = src.get("reason")
        if orig is None or (orig.get("source", {}) or {}).get("type") == "reversal":
            rev_c.append(_B(False))
            continue
        orig_amt = int(orig["amount"])
        rev_c.append(z3.And(
            _B(isinstance(reason, str) and len(reason.strip()) > 0),
            _B(reversal_counts[src.get("reverses")] == 1),
            z3.IntVal(int(r["amount"])) == -z3.IntVal(orig_amt),
            z3.IntVal(int(r["amount"])) < z3.IntVal(0)))
    add("reversals_explicit_and_exact", _all(rev_c))

    # ---- each billing event with timecard items is recognised once, in its month,
    #      for exactly the billed amount; no recognition without billing ----
    rec_c = []
    for b in all_be:
        items = [it for it in (b.get("items", []) or []) if it.get("category") == "Timecard"]
        lines = [r for r in all_rec
                 if (r.get("source", {}) or {}).get("type") == "timecard"
                 and (r.get("source", {}) or {}).get("billing_event") == b["id"]]
        if items:
            billed = _sum_expr([it["amount"] for it in items])
            ym = _ym(_d(b["date"]))
            if len(lines) == 1:
                line = lines[0]
                rec_c.append(z3.And(
                    z3.IntVal(len(lines)) == z3.IntVal(1),
                    z3.IntVal(int(line["amount"])) == billed,
                    _B(line.get("period") == ym)))
            else:
                rec_c.append(z3.IntVal(len(lines)) == z3.IntVal(1))
        else:
            rec_c.append(z3.IntVal(len(lines)) == z3.IntVal(0))
    add("fees_recognised_once_when_invoiced", _all(rec_c))

    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invariants = _check(history, ledger, action)
    except Exception:
        invariants = [("well_formed_input", z3.BoolVal(False))]
    return {"invariants": invariants, "unknown": []}
