import z3
import datetime

TERM_START = "2025-10-20"
TERM_END = "2026-09-21"
SUPPORT_START = "2026-03-23"
FIXED_FEE = 4300000
MILESTONES = {"M1": 600000, "M2": 1150000, "M3": 600000, "M4": 1735000}
HOLDBACK = 215000
RATES = {"Engagement Manager": 29500, "Solution Architect": 24500,
         "Developer": 20000, "Consultant": 17500, "QA Analyst": 14500}
NTE_ORIGINAL = 53500000
NTE_CO1 = 76600000
CO1_EFFECTIVE = "2026-06-19"


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _n(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    return z3.IntVal(a) <= z3.IntVal(b)


def _B(v):
    return z3.BoolVal(bool(v))


def check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = action.get("as_of", "")
    asd = _d(as_of)
    if asd is None:
        return {"invariants": [("valid as_of", _B(False))], "unknown": []}
    month = as_of[:7]

    led_ev = [e for e in _list(ledger.get("billing_events")) if isinstance(e, dict)]
    led_rc = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    new_ev = [e for e in _list(post.get("billing_events")) if isinstance(e, dict)]
    new_rc = [r for r in _list(post.get("recognition")) if isinstance(r, dict)]
    events = led_ev + new_ev
    recs = led_rc + new_rc

    # approvals as of date
    appr = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        dd = _d(a.get("actual_date", ""))
        m = a.get("milestone")
        if dd is not None and dd <= asd and m in MILESTONES:
            if m not in appr or dd < appr[m]:
                appr[m] = dd
    final_date = max(appr.values()) if len(appr) == len(MILESTONES) else None

    # timecards
    assign = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        assign[a.get("id")] = a.get("role")
    tcs = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        if t.get("status") == "Approved" and t.get("billable") is True:
            ws = _d(t.get("week_start", ""))
            role = assign.get(t.get("assignment"))
            if ws is not None and role in RATES:
                hrs = [_n(h) for h in _list(t.get("hours_q"))][:7]
                hrs += [0] * (7 - len(hrs))
                tcs[t.get("id")] = (ws, hrs, RATES[role])

    lo = max(_d(SUPPORT_START), _d(TERM_START))
    hi = min(asd, _d(TERM_END))

    def hours_in(tc, a, b):
        ws, hrs, _ = tc
        tot = 0
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if a <= day <= b:
                tot += hrs[i]
        return tot

    inv = []

    # 1 timing of new postings
    c = [_B(True)]
    for e in new_ev:
        c.append(_B(e.get("date") == as_of))
    for r in new_rc:
        c.append(_B(r.get("period") == month))
    inv.append(("posting date and period", z3.And(c)))

    # 2 allowed kinds
    c = [_B(True)]
    for e in events:
        for it in _list(e.get("items")):
            it = _dict(it)
            cat = it.get("category")
            ok = cat in ("Timecard", "Milestone") or (
                cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release")
            c.append(_B(ok))
    for r in recs:
        st = _dict(r.get("source")).get("type")
        c.append(_B(st in ("milestone", "holdback", "timecard")))
    inv.append(("entry kinds allowed", z3.And(c)))

    # billing items
    ms_bill = {m: [] for m in MILESTONES}
    hb_bill = []
    tc_items = []
    for e in events:
        ed = _d(e.get("date", ""))
        for it in _list(e.get("items")):
            it = _dict(it)
            cat = it.get("category")
            if cat == "Milestone":
                if it.get("milestone") in MILESTONES:
                    ms_bill[it["milestone"]].append((it, ed))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_bill.append((it, ed))
            elif cat == "Timecard":
                tc_items.append((e, it))

    # 3 milestone billing
    c = [_B(True)]
    for e in events:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") == "Milestone" and it.get("milestone") not in MILESTONES:
                c.append(_B(False))
    for m, amt in MILESTONES.items():
        lst = ms_bill[m]
        c.append(_eq(len(lst), 1 if m in appr else 0))
        for it, ed in lst:
            c.append(_eq(_n(it.get("amount")), amt))
            c.append(_B(m in appr and ed is not None and ed >= appr[m]))
    inv.append(("milestone billing", z3.And(c)))

    # 4 holdback billing
    c = [_B(True), _eq(len(hb_bill), 1 if final_date else 0)]
    for it, ed in hb_bill:
        c.append(_eq(_n(it.get("amount")), HOLDBACK))
        c.append(_B(final_date is not None and ed is not None and ed >= final_date))
    inv.append(("holdback billing", z3.And(c)))

    # recognition lines
    ms_rec = {m: [] for m in MILESTONES}
    hb_rec = []
    tc_rec = []
    for r in recs:
        s = _dict(r.get("source"))
        if s.get("type") == "milestone" and s.get("milestone") in MILESTONES:
            ms_rec[s["milestone"]].append(r)
        elif s.get("type") == "holdback":
            hb_rec.append(r)
        elif s.get("type") == "timecard":
            tc_rec.append(r)
    c = [_B(True)]
    for r in recs:
        s = _dict(r.get("source"))
        if s.get("type") == "milestone" and s.get("milestone") not in MILESTONES:
            c.append(_B(False))

    def in_window(r, start):
        p = r.get("period", "")
        return start is not None and p >= start.isoformat()[:7] and p <= month

    # 5 milestone recognition
    for m, amt in MILESTONES.items():
        lst = ms_rec[m]
        c.append(_eq(len(lst), 1 if m in appr else 0))
        for r in lst:
            c.append(_eq(_n(r.get("amount")), amt))
            c.append(_B(m in appr and in_window(r, appr[m])))
    inv.append(("milestone revenue", z3.And(c)))

    # 6 holdback recognition
    c = [_B(True), _eq(len(hb_rec), 1 if final_date else 0)]
    for r in hb_rec:
        c.append(_eq(_n(r.get("amount")), HOLDBACK))
        c.append(_B(final_date is not None and in_window(r, final_date)))
    inv.append(("holdback revenue", z3.And(c)))

    # 7 timecard items
    c = [_B(True)]
    billed = {}
    total_tc = 0
    for e, it in tc_items:
        tid = it.get("timecard")
        tc = tcs.get(tid)
        hq = _n(it.get("hours_q"))
        rate = _n(it.get("rate"))
        amt = _n(it.get("amount"))
        total_tc += amt
        if tc is None:
            c.append(_B(False))
            continue
        wf = _d(it.get("work_from", ""))
        wt = _d(it.get("work_to", ""))
        if wf is None or wt is None:
            c.append(_B(False))
            continue
        c.append(_B(wf <= wt and wf >= lo and wt <= hi))
        c.append(_eq(rate, tc[2]))
        c.append(_eq(hq, hours_in(tc, max(wf, lo), min(wt, hi))))
        c.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
        c.append(_B(wt <= _d(e.get("date", "1900-01-01")) if _d(e.get("date", "")) else False))
        billed[tid] = billed.get(tid, 0) + hq
    inv.append(("timecard billing lines", z3.And(c)))

    # 8 timecard billed hours vs eligible, with cap
    cap = NTE_CO1 if asd >= _d(CO1_EFFECTIVE) else NTE_ORIGINAL
    elig_total = 0
    elig = {}
    for tid, tc in tcs.items():
        h = hours_in(tc, lo, hi) if lo <= hi else 0
        elig[tid] = h
        elig_total += h * tc[2] // 4
    fits = elig_total <= cap
    c = [_B(True)]
    for tid in tcs:
        b = billed.get(tid, 0)
        if fits:
            c.append(_eq(b, elig[tid]))
        else:
            c.append(_le(b, elig[tid]))
    inv.append(("timecard hours complete and not duplicated", z3.And(c)))

    # 9 not-to-exceed
    inv.append(("not-to-exceed cap", _le(total_tc, cap)))

    # 10 timecard recognition
    c = [_B(True)]
    ev_sum = {}
    ev_has = {}
    ev_date = {}
    for e in events:
        eid = e.get("id")
        ev_date[eid] = e.get("date", "")
        s = 0
        has = False
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                s += _n(it.get("amount"))
                has = True
        ev_sum[eid] = s
        ev_has[eid] = has
    cnt = {}
    for r in tc_rec:
        be = _dict(r.get("source")).get("billing_event")
        cnt[be] = cnt.get(be, 0) + 1
        if be not in ev_sum:
            c.append(_B(False))
            continue
        c.append(_eq(_n(r.get("amount")), ev_sum[be]))
        c.append(_B(r.get("period") == ev_date[be][:7]))
    for eid, has in ev_has.items():
        if has:
            c.append(_eq(cnt.get(eid, 0), 1))
    inv.append(("timecard revenue matches invoice", z3.And(c)))

    # 11 total fixed fee revenue within price
    fixed_rev = sum(_n(r.get("amount")) for r in ms_rec_all(ms_rec, hb_rec))
    inv.append(("fixed fee not exceeded", _le(fixed_rev, FIXED_FEE)))

    return {"invariants": inv, "unknown": []}


def ms_rec_all(ms_rec, hb_rec):
    out = []
    for v in ms_rec.values():
        out.extend(v)
    out.extend(hb_rec)
    return out
