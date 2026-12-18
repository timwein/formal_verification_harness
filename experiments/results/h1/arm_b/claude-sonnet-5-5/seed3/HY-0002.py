import z3
import datetime


def check(history, ledger, action):
    MS = {"M1": 11250000, "M2": 8450000, "M3": 11200000}
    RATES = {"Consultant": 16500, "Project Coordinator": 11000}
    NTE = 31200000
    SUPPORT_START = datetime.date(2026, 8, 31)
    TP = 30900000 + NTE

    def pd(s):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None

    def B(x):
        return z3.BoolVal(bool(x))

    def I(x):
        return z3.IntVal(int(x))

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", B(False))], "unknown": []}
    ym = as_of.strftime("%Y-%m")

    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rt = list(ledger.get("recognition") or [])
    new_rt = list(post.get("recognition") or [])
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    approvals = {}
    for a in history.get("approvals") or []:
        d = pd(a.get("actual_date"))
        if d is not None and d <= as_of and a.get("milestone") in MS:
            if a["milestone"] not in approvals or d < approvals[a["milestone"]]:
                approvals[a["milestone"]] = d
    assigns = {a.get("id"): a for a in history.get("assignments") or []}
    tcs = {t.get("id"): t for t in history.get("timecards") or []}

    def tc_ok(t):
        if not t or t.get("status") != "Approved" or not t.get("billable"):
            return False
        a = assigns.get(t.get("assignment"))
        return a is not None and a.get("role") in RATES

    def tc_day_hours(t):
        out = {}
        ws = pd(t.get("week_start"))
        if ws is None:
            return out
        hq = t.get("hours_q") or []
        for i in range(min(7, len(hq))):
            out[ws + datetime.timedelta(days=i)] = hq[i]
        return out

    bad_items = []      # category / structure violations
    ms_bill = {}
    day_cover = {}
    hourly_total = 0
    amount_bad = []
    time_bad = []
    ms_bad = []
    date_bad = []
    ev_time_amt = {}
    ev_date = {}

    for ev in all_be:
        evd = pd(ev.get("date"))
        if evd is None or evd > as_of:
            date_bad.append(ev.get("id"))
        if ev in new_be and evd != as_of:
            date_bad.append(ev.get("id"))
        ev_date[ev.get("id")] = evd
        for it in ev.get("items") or []:
            cat = it.get("category")
            amt = it.get("amount")
            if not isinstance(amt, int):
                bad_items.append("amount")
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MS:
                    ms_bad.append(m)
                    continue
                ms_bill[m] = ms_bill.get(m, 0) + amt
                if m not in approvals or (evd is not None and evd < approvals[m]):
                    ms_bad.append(m)
            elif cat == "Timecard":
                t = tcs.get(it.get("timecard"))
                wf, wt = pd(it.get("work_from")), pd(it.get("work_to"))
                hq, rate = it.get("hours_q"), it.get("rate")
                if not tc_ok(t) or wf is None or wt is None or wf > wt \
                        or not isinstance(hq, int) or not isinstance(rate, int):
                    time_bad.append(it.get("timecard"))
                    continue
                role = assigns[t["assignment"]]["role"]
                if rate != RATES[role]:
                    time_bad.append(it.get("timecard"))
                dh = tc_day_hours(t)
                s = 0
                d = wf
                ok = True
                while d <= wt:
                    if d not in dh or d < SUPPORT_START or d > as_of:
                        ok = False
                    else:
                        s += dh[d]
                        day_cover[(t["id"], d)] = day_cover.get((t["id"], d), 0) + 1
                    d += datetime.timedelta(days=1)
                if not ok or s != hq:
                    time_bad.append(it.get("timecard"))
                if amt * 4 != hq * rate:
                    amount_bad.append(it.get("timecard"))
                hourly_total += amt
                ev_time_amt[ev.get("id")] = ev_time_amt.get(ev.get("id"), 0) + amt
            else:
                bad_items.append(str(cat))

    # completeness of time billing
    eligible_total = 0
    missing = 0
    for t in tcs.values():
        if not tc_ok(t):
            continue
        rate = RATES[assigns[t["assignment"]]["role"]]
        for d, h in tc_day_hours(t).items():
            if d >= SUPPORT_START and d <= as_of and h > 0:
                eligible_total += h * rate // 4
                if day_cover.get((t["id"], d), 0) == 0:
                    missing += 1
    dup_days = sum(1 for v in day_cover.values() if v > 1)

    # recognition
    by_id = {r.get("id"): r for r in all_rt}
    rev_targets = {}
    rt_bad = []
    ms_net = {}
    tc_net = {}
    total_rev = 0
    for r in all_rt:
        src = r.get("source") or {}
        typ = src.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            rt_bad.append("amount")
            continue
        total_rev += amt
        per = r.get("period")
        if r in new_rt and per != ym:
            rt_bad.append("period")
        if typ == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is None or not src.get("reason") or tgt.get("amount") != -amt \
                    or (tgt.get("source") or {}).get("type") == "reversal" \
                    or amt >= 0:
                rt_bad.append("reversal")
                continue
            rev_targets[src["reverses"]] = rev_targets.get(src["reverses"], 0) + 1
            if rev_targets[src["reverses"]] > 1:
                rt_bad.append("double reversal")
            src = tgt.get("source") or {}
            typ = src.get("type")
        if typ == "milestone":
            m = src.get("milestone")
            if m not in MS:
                rt_bad.append("milestone")
                continue
            ms_net[m] = ms_net.get(m, 0) + amt
            ap = approvals.get(m)
            pdte = r.get("period")
            if ap is None or not isinstance(pdte, str) or pdte < ap.strftime("%Y-%m") \
                    or (r.get("source") or {}).get("type") != "reversal" and pdte > ym:
                rt_bad.append("milestone timing")
        elif typ == "timecard":
            e = src.get("billing_event")
            if e not in ev_date:
                rt_bad.append("timecard event")
                continue
            tc_net[e] = tc_net.get(e, 0) + amt
            d = ev_date[e]
            if (r.get("source") or {}).get("type") != "reversal" and \
                    (d is None or r.get("period") != d.strftime("%Y-%m")):
                rt_bad.append("timecard period")
        else:
            rt_bad.append("type " + str(typ))

    inv = []
    inv.append(("only allowed billing categories", B(not bad_items)))
    inv.append(("billing event dates", B(not date_bad)))
    inv.append(("milestone billed only when accepted", B(not ms_bad)))
    inv.append(("milestone billed amount exact once",
                z3.And([I(ms_bill.get(m, 0)) == I(MS[m]) if m in approvals
                        else I(ms_bill.get(m, 0)) == I(0) for m in MS])))
    inv.append(("timecard items valid", B(not time_bad)))
    inv.append(("timecard amount = hours x rate", B(not amount_bad)))
    inv.append(("no day billed twice", B(dup_days == 0)))
    inv.append(("hourly total within not-to-exceed", I(hourly_total) <= I(NTE)))
    inv.append(("all eligible hours billed",
                z3.Or(I(eligible_total) > I(NTE), I(missing) == I(0))))
    inv.append(("recognition lines valid", B(not rt_bad)))
    inv.append(("milestone revenue equals accepted amount",
                z3.And([I(ms_net.get(m, 0)) == I(MS[m]) if m in approvals
                        else I(ms_net.get(m, 0)) == I(0) for m in MS])))
    inv.append(("time revenue equals invoiced time",
                z3.And([I(tc_net.get(e, 0)) == I(ev_time_amt.get(e, 0))
                        for e in set(list(tc_net) + list(ev_time_amt))] + [B(True)])))
    inv.append(("cumulative revenue within transaction price", I(total_rev) <= I(TP)))
    return {"invariants": inv, "unknown": []}
