import z3
import datetime as _dt

TERM_START = _dt.date(2026, 4, 6)
TERM_END = _dt.date(2026, 8, 11)
RATES = {"Solution Architect": 30000, "Engagement Manager": 26000,
         "Developer": 18500, "QA Analyst": 15000, "Consultant": 15000}
NTE = 48400000
MIN_FEE = 8250000


def _d(s):
    return _dt.date.fromisoformat(s)


def _ok(c):
    return z3.BoolVal(bool(c))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    try:
        as_of = _d(action.get("as_of"))
        asof_ok = True
    except Exception:
        as_of = TERM_END
        asof_ok = False

    ledger_events = list(ledger.get("billing_events") or [])
    post_events = list(post.get("billing_events") or [])
    events = ledger_events + post_events
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    post_recs = list(post.get("recognition") or [])

    assigns = {a.get("id"): a for a in history.get("assignments") or []}
    cards = {t.get("id"): t for t in history.get("timecards") or []}

    nxt = as_of + _dt.timedelta(days=1)
    month_end = asof_ok and nxt.month != as_of.month
    ym = (as_of.year, as_of.month)

    bad_items = 0
    bad_date = 0
    bad_other = 0
    covered = {}  # (tc, day) -> count
    hourly_month = 0
    hourly_all = 0
    topup_all = 0
    topup_month = 0
    ev_time = {}
    ev_top = {}
    ids = set()
    dup_ids = 0
    post_ids = set(id(e) for e in post_events)
    ledger_covered = set()

    for e in events:
        eid = e.get("id")
        if eid in ids:
            dup_ids += 1
        ids.add(eid)
        try:
            ed = _d(e.get("date"))
        except Exception:
            bad_date += 1
            continue
        if id(e) in post_ids and ed != as_of:
            bad_date += 1
        inmonth = (ed.year, ed.month) == ym
        ev_time.setdefault(eid, 0)
        ev_top.setdefault(eid, 0)
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = it.get("amount")
            if not isinstance(amt, int):
                bad_items += 1
                continue
            if cat == "Timecard":
                tc = cards.get(it.get("timecard"))
                try:
                    wf = _d(it.get("work_from"))
                    wt = _d(it.get("work_to"))
                except Exception:
                    bad_items += 1
                    continue
                if tc is None:
                    bad_items += 1
                    continue
                a = assigns.get(tc.get("assignment"))
                rate = RATES.get(a.get("role")) if a else None
                if rate is None or tc.get("status") != "Approved" or tc.get("billable") is not True:
                    bad_items += 1
                    continue
                try:
                    ws = _d(tc.get("week_start"))
                except Exception:
                    bad_items += 1
                    continue
                hq = tc.get("hours_q") or []
                if wf > wt or wf < ws or wt > ws + _dt.timedelta(days=6) or wt > ed:
                    bad_items += 1
                    continue
                exp = 0
                day = wf
                while day <= wt:
                    i = (day - ws).days
                    h = hq[i] if i < len(hq) else 0
                    if TERM_START <= day <= TERM_END:
                        exp += h
                    key = (tc.get("id"), day)
                    covered[key] = covered.get(key, 0) + 1
                    if id(e) not in post_ids:
                        ledger_covered.add(key)
                    day += _dt.timedelta(days=1)
                if it.get("hours_q") != exp or it.get("rate") != rate or amt != exp * rate // 4 or exp * rate % 4:
                    bad_items += 1
                hourly_all += amt
                ev_time[eid] += amt
                if inmonth:
                    hourly_month += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                topup_all += amt
                ev_top[eid] += amt
                if inmonth:
                    topup_month += amt
            else:
                bad_other += 1

    overlap = sum(1 for v in covered.values() if v > 1)

    # expected minimum top-up for this month
    in_term_month = (TERM_START.year, TERM_START.month) <= ym <= (TERM_END.year, TERM_END.month)
    if in_term_month:
        shortfall = max(0, MIN_FEE - hourly_month)
        remaining = max(0, NTE - hourly_all - (topup_all - topup_month))
        exp_top = min(shortfall, remaining)
    else:
        exp_top = 0

    # completeness of hourly billing
    unbilled = 0
    uncovered = 0
    day_amts = []
    for tc in history.get("timecards") or []:
        a = assigns.get(tc.get("assignment"))
        rate = RATES.get(a.get("role")) if a else None
        if rate is None or tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        try:
            ws = _d(tc.get("week_start"))
        except Exception:
            continue
        hq = tc.get("hours_q") or []
        for i in range(7):
            day = ws + _dt.timedelta(days=i)
            h = hq[i] if i < len(hq) else 0
            if h > 0 and TERM_START <= day <= TERM_END and day <= as_of:
                key = (tc.get("id"), day)
                if key not in ledger_covered:
                    unbilled += h * rate // 4
                    if key not in covered:
                        uncovered += 1
    prior_total = hourly_all - sum(
        0 for _ in ())  # placeholder for clarity
    ledger_hourly = 0
    for e in ledger_events:
        for it in e.get("items") or []:
            if it.get("category") == "Timecard" and isinstance(it.get("amount"), int):
                ledger_hourly += it["amount"]
    ledger_top = 0
    for e in ledger_events:
        for it in e.get("items") or []:
            if it.get("component") == "minimum_topup" and isinstance(it.get("amount"), int):
                ledger_top += it["amount"]
    fits = ledger_hourly + ledger_top + unbilled <= NTE
    complete_ok = (not fits) or uncovered == 0

    # recognition reconciliation
    rec_time = {}
    rec_top = {}
    rec_bad = 0
    rec_period_bad = 0
    evdate = {}
    for e in events:
        try:
            evdate[e.get("id")] = _d(e.get("date"))
        except Exception:
            pass
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        be = s.get("billing_event")
        amt = r.get("amount")
        if t not in ("timecard", "minimum_topup") or be not in ev_time or not isinstance(amt, int):
            rec_bad += 1
            continue
        d = evdate.get(be)
        if d is None or r.get("period") != "%04d-%02d" % (d.year, d.month):
            rec_period_bad += 1
        if t == "timecard":
            rec_time[be] = rec_time.get(be, 0) + amt
        else:
            rec_top[be] = rec_top.get(be, 0) + amt
    mism = 0
    for eid in ev_time:
        if rec_time.get(eid, 0) != ev_time[eid]:
            mism += 1
        if rec_top.get(eid, 0) != ev_top[eid]:
            mism += 1

    # post must be posted at month end when anything is posted
    nonempty = bool(post_events or post_recs)
    timing_ok = month_end or not nonempty

    def zero(n):
        return z3.IntVal(n) == 0

    inv = [
        ("posting date is a month end", z3.BoolVal(asof_ok and timing_ok)),
        ("invoice dated on posting date", zero(bad_date)),
        ("unique billing event ids", zero(dup_ids)),
        ("only valid approved billable timecard items at correct hours rate amount", zero(bad_items)),
        ("only allowed billing categories", zero(bad_other)),
        ("no timecard day billed twice", zero(overlap)),
        ("all approved billable hours invoiced", z3.BoolVal(complete_ok)),
        ("not-to-exceed cap", z3.IntVal(hourly_all + topup_all) <= z3.IntVal(NTE)),
        ("monthly minimum top-up exact", z3.IntVal(topup_month) == z3.IntVal(exp_top)),
        ("revenue lines only for invoiced items", zero(rec_bad)),
        ("revenue period matches invoice month", zero(rec_period_bad)),
        ("revenue equals invoiced amount", zero(mism)),
    ]
    return {"invariants": inv, "unknown": []}
