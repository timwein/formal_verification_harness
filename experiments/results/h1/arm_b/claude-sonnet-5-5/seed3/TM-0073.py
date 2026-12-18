import z3
import datetime


TERM_START = datetime.date(2025, 12, 1)
TERM_END = datetime.date(2026, 5, 4)
RATES = {"Solution Architect": 24500, "Senior Consultant": 22500, "QA Analyst": 12500}
MIN_MONTH = 4750000
CAPS = [(datetime.date(2025, 12, 1), 26700000),
        (datetime.date(2026, 1, 22), 34600000),
        (datetime.date(2026, 2, 24), 41300000),
        (datetime.date(2026, 3, 16), 47200000)]


def _pd(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    B = z3.BoolVal
    I = z3.IntVal
    inv = []
    unknown = []
    as_of = _pd((action or {}).get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of", B(False))], "unknown": []}
    history = history or {}
    ledger = ledger or {}
    post = (action.get("post") or {})

    cap = 0
    for d, c in CAPS:
        if as_of >= d:
            cap = c

    tcs = {}
    for t in history.get("timecards", []) or []:
        if isinstance(t, dict):
            tcs[t.get("id")] = t
    asg = {}
    for a in history.get("assignments", []) or []:
        if isinstance(a, dict):
            asg[a.get("id")] = a

    def rate_of(t):
        a = asg.get(t.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def elig_hours(t, i):
        ws = _pd(t.get("week_start"))
        if ws is None:
            return 0
        d = ws + datetime.timedelta(days=i)
        if t.get("status") != "Approved" or t.get("billable") is not True:
            return 0
        if d < TERM_START or d > TERM_END or d > as_of:
            return 0
        try:
            h = t["hours_q"][i]
        except Exception:
            return 0
        return h if isinstance(h, int) and h > 0 else 0

    led_events = [e for e in (ledger.get("billing_events") or []) if isinstance(e, dict)]
    new_events = [e for e in (post.get("billing_events") or []) if isinstance(e, dict)]
    events = [(e, False) for e in led_events] + [(e, True) for e in new_events]

    day_count = {}
    item_ok = []
    all_amounts = []
    month_topup_amounts = []
    month_hourly_amounts = []
    time_by_event = {}
    topup_by_event = {}
    ids = []
    dates_ok = []
    asm = (as_of.year, as_of.month)

    for e, is_new in events:
        ids.append(e.get("id"))
        ed = _pd(e.get("date"))
        if is_new:
            dates_ok.append(ed == as_of)
        inmonth = ed is not None and (ed.year, ed.month) == asm
        eid = e.get("id")
        for it in (e.get("items") or []):
            if not isinstance(it, dict):
                if is_new:
                    item_ok.append(False)
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                if is_new:
                    item_ok.append(False)
                continue
            all_amounts.append(amt)
            cat = it.get("category")
            if cat == "Timecard":
                time_by_event[eid] = time_by_event.get(eid, 0) + amt
                if inmonth:
                    month_hourly_amounts.append(amt)
                t = tcs.get(it.get("timecard"))
                ok = t is not None
                wf = _pd(it.get("work_from"))
                wt = _pd(it.get("work_to"))
                ws = _pd(t.get("week_start")) if t else None
                if not ok or wf is None or wt is None or ws is None:
                    if is_new:
                        item_ok.append(False)
                    continue
                r = rate_of(t)
                hq = _int(it.get("hours_q"))
                days_ok = wf <= wt and wf >= ws and (wt - ws).days <= 6
                if days_ok:
                    s = 0
                    for k in range((wf - ws).days, (wt - ws).days + 1):
                        s += elig_hours(t, k)
                        key = (it.get("timecard"), k)
                        day_count[key] = day_count.get(key, 0) + 1
                else:
                    s = None
                if is_new:
                    good = (days_ok and r is not None and it.get("rate") == r
                            and hq is not None and hq > 0 and hq == s
                            and amt == hq * r // 4 and (hq * r) % 4 == 0
                            and amt > 0)
                    item_ok.append(bool(good))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                topup_by_event[eid] = topup_by_event.get(eid, 0) + amt
                if inmonth:
                    month_topup_amounts.append(amt)
                if is_new:
                    item_ok.append(amt > 0)
            else:
                if is_new:
                    item_ok.append(False)

    inv.append(("billing date is as_of", B(all(dates_ok))))
    inv.append(("unique billing event ids", B(len(ids) == len(set(ids)))))
    inv.append(("billing items valid (approved billable timecard, role rate, term, allowed kinds)",
                B(all(item_ok))))
    inv.append(("no day billed twice", B(all(v <= 1 for v in day_count.values()))))

    inv.append(("NTE not exceeded",
                z3.Sum([I(a) for a in all_amounts] + [I(0)]) <= I(cap)))

    # completeness
    total_elig = 0
    for tid, t in tcs.items():
        r = rate_of(t)
        if r is None:
            continue
        for i in range(7):
            total_elig += elig_hours(t, i) * r // 4
    prior_topups = 0
    for e, _n in events:
        ed = _pd(e.get("date"))
        if ed is not None and (ed.year, ed.month) == asm:
            continue
        for it in (e.get("items") or []):
            if isinstance(it, dict) and it.get("component") == "minimum_topup" and _int(it.get("amount")):
                prior_topups += it["amount"]
    complete = True
    if total_elig + prior_topups <= cap:
        for tid, t in tcs.items():
            if rate_of(t) is None:
                continue
            for i in range(7):
                if elig_hours(t, i) > 0 and day_count.get((tid, i), 0) != 1:
                    complete = False
    inv.append(("all approved billable hours invoiced when within NTE", B(complete)))

    # minimum
    hourly = z3.Sum([I(a) for a in month_hourly_amounts] + [I(0)])
    topups = z3.Sum([I(a) for a in month_topup_amounts] + [I(0)])
    h_py = sum(month_hourly_amounts)
    t_py = sum(month_topup_amounts)
    other_py = sum(all_amounts) - t_py
    in_term_month = (TERM_START.year, TERM_START.month) <= asm <= (TERM_END.year, TERM_END.month)
    if not in_term_month:
        inv.append(("no minimum top-up outside term", topups == I(0)))
    elif asm == (TERM_END.year, TERM_END.month):
        if h_py < MIN_MONTH:
            unknown.append("monthly minimum for partial final month (term ends May 4) not specified")
        else:
            inv.append(("no top-up when minimum met", topups == I(0)))
    else:
        remaining = I(cap) - I(other_py)
        short = I(MIN_MONTH) - hourly
        expected = z3.If(short <= 0, I(0),
                         z3.If(remaining < short, z3.If(remaining < 0, I(0), remaining), short))
        inv.append(("monthly minimum top-up exact", topups == expected))

    # recognition
    rec_ok = []
    rec_sum = {}
    all_rec = [(r, False) for r in (ledger.get("recognition") or []) if isinstance(r, dict)] + \
              [(r, True) for r in (post.get("recognition") or []) if isinstance(r, dict)]
    ev_dates = {}
    for e, _n in events:
        ev_dates[e.get("id")] = _pd(e.get("date"))
    for r, is_new in all_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        ty = src.get("type")
        amt = _int(r.get("amount"))
        if ty in ("timecard", "minimum_topup"):
            be = src.get("billing_event")
            ok = amt is not None and be in ev_dates
            if ok:
                ed = ev_dates[be]
                ok = ed is not None and r.get("period") == "%04d-%02d" % (ed.year, ed.month)
                rec_sum[(ty, be)] = rec_sum.get((ty, be), 0) + amt
            if is_new:
                rec_ok.append(bool(ok))
        else:
            if is_new:
                rec_ok.append(False)
    inv.append(("recognition lines valid kind, period and event", B(all(rec_ok))))
    match = True
    for eid in set(list(time_by_event.keys()) + list(topup_by_event.keys())):
        if rec_sum.get(("timecard", eid), 0) != time_by_event.get(eid, 0):
            match = False
        if rec_sum.get(("minimum_topup", eid), 0) != topup_by_event.get(eid, 0):
            match = False
    for (ty, be) in rec_sum:
        if be not in time_by_event and be not in topup_by_event and rec_sum[(ty, be)] != 0:
            match = False
    inv.append(("revenue equals amount invoiced, in invoice month", B(match)))

    return {"invariants": inv, "unknown": unknown}
