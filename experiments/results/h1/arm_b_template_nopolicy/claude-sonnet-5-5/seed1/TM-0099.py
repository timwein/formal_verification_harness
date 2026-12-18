import z3
import datetime

TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)
RATES = {"Engagement Manager": 29000, "Consultant": 19000, "Senior Consultant": 19000}
NTE_STEPS = [(datetime.date(2025, 7, 18), 47700000), (datetime.date(2025, 9, 29), 64900000)]


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _b(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    cap = 0
    for dt, v in NTE_STEPS:
        if as_of >= dt:
            cap = v

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    tcs = {}
    for t in history.get("timecards") or []:
        tcs[t.get("id")] = t
    asg = {}
    for a in history.get("assignments") or []:
        asg[a.get("id")] = a

    def role_rate(tc):
        a = asg.get(tc.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def day_hours(tc, day):
        ws = _d(tc.get("week_start"))
        if ws is None:
            return 0
        i = (day - ws).days
        h = tc.get("hours_q") or []
        if 0 <= i < 7 and i < len(h) and isinstance(h[i], int):
            return h[i]
        return 0

    # eligible amount
    eligible = 0
    for t in tcs.values():
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        r = role_rate(t)
        ws = _d(t.get("week_start"))
        if r is None or ws is None:
            continue
        hq = 0
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if TERM_START <= day <= TERM_END and day <= as_of:
                hq += day_hours(t, day)
        eligible += hq * r // 4

    bad_items = []
    other_items = []
    cover = {}
    total_billed = []
    ev_sum = {}
    ev_ids = []
    date_ok = []
    for e in events:
        eid = e.get("id")
        ev_ids.append(eid)
        ed = _d(e.get("date"))
        date_ok.append(ed is not None and ed <= as_of)
        s = 0
        for it in e.get("items") or []:
            if it.get("category") != "Timecard":
                other_items.append(1)
                continue
            amt = it.get("amount")
            amt = amt if isinstance(amt, int) else 0
            s += amt
            total_billed.append(z3.IntVal(amt))
            t = tcs.get(it.get("timecard"))
            ok = t is not None
            if ok:
                r = role_rate(t)
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                ws = _d(t.get("week_start"))
                ok = (t.get("status") == "Approved" and t.get("billable") is True
                      and r is not None and wf is not None and wt is not None and ws is not None
                      and wf <= wt and ws <= wf and wt <= ws + datetime.timedelta(days=6)
                      and ed_le(wt, e, as_of))
                if ok:
                    exp = 0
                    d = wf
                    while d <= wt:
                        if TERM_START <= d <= TERM_END:
                            exp += day_hours(t, d)
                            if day_hours(t, d) > 0:
                                k = (t.get("id"), d)
                                cover[k] = cover.get(k, 0) + 1
                        d += datetime.timedelta(days=1)
                    ok = (it.get("hours_q") == exp and it.get("rate") == r
                          and isinstance(it.get("hours_q"), int)
                          and amt * 4 == exp * r)
            bad_items.append(0 if ok else 1)
        if eid is not None:
            ev_sum[eid] = ev_sum.get(eid, 0) + s

    billed = z3.Sum(total_billed) if total_billed else z3.IntVal(0)
    inv = []
    inv.append(("only timecard billing items", _b(not other_items)))
    inv.append(("timecard items valid", _b(sum(bad_items) == 0)))
    inv.append(("no double billing of time", _b(all(v <= 1 for v in cover.values()))))
    inv.append(("unique billing event ids", _b(len(ev_ids) == len(set(ev_ids)))))
    inv.append(("billing event dates", _b(all(date_ok))))
    pe = post.get("billing_events") or []
    inv.append(("posted events dated as_of", _b(all(_d(e.get("date")) == as_of for e in pe))))
    inv.append(("within not-to-exceed", billed <= z3.IntVal(cap)))
    inv.append(("all eligible hours billed up to cap", billed == z3.IntVal(min(cap, eligible))))

    # recognition
    ids = [r.get("id") for r in recs]
    inv.append(("unique recognition ids", _b(len(ids) == len(set(ids)))))
    line_ok = []
    seen_ev = {}
    net = []
    byid = {r.get("id"): r for r in recs}
    pos_ids = set(r.get("id") for r in post.get("recognition") or [])
    for r in recs:
        src = r.get("source") or {}
        a = r.get("amount")
        a = a if isinstance(a, int) else 0
        net.append(z3.IntVal(a))
        ty = src.get("type")
        if ty == "timecard":
            be = src.get("billing_event")
            ev = next((e for e in events if e.get("id") == be), None)
            ok = ev is not None and a == ev_sum.get(be) and be not in seen_ev
            if ev is not None:
                ed = _d(ev.get("date"))
                ok = ok and ed is not None and r.get("period") == ed.strftime("%Y-%m")
            seen_ev[be] = True
            line_ok.append(ok)
        elif ty == "reversal":
            tgt = byid.get(src.get("reverses"))
            line_ok.append(bool(src.get("reason")) and tgt is not None and a < 0
                           and a >= -(tgt.get("amount") or 0) if tgt else False)
        else:
            line_ok.append(False)
    inv.append(("recognition lines valid", _b(all(line_ok))))
    inv.append(("every billing event recognised once",
                _b(all(i in seen_ev for i in ev_ids if i is not None))))
    netsum = z3.Sum(net) if net else z3.IntVal(0)
    inv.append(("net revenue equals billed time", netsum == billed))
    inv.append(("revenue within cap", netsum <= z3.IntVal(cap)))
    return {"invariants": inv, "unknown": []}


def ed_le(wt, e, as_of):
    ed = _d(e.get("date"))
    return ed is not None and wt <= ed and wt <= as_of
