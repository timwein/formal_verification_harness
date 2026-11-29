import z3
import datetime as _dt

FIXED_MS = {"M1": 1650000, "M2": 2500000, "M3": 3300000, "M4": 3350000}
CO1_MS = {"M5": 2600000}
CO1_EFF = _dt.date(2026, 6, 22)
CO2_EFF = _dt.date(2026, 9, 10)
TERM_START = _dt.date(2026, 3, 9)
TERM_END_0 = _dt.date(2026, 10, 23)
TERM_END_2 = _dt.date(2027, 1, 8)
SUPPORT_START = _dt.date(2026, 7, 27)
RATES = {"Engagement Manager": 26000, "Developer": 15500,
         "QA Analyst": 13500, "Project Coordinator": 10500}
NTE_0 = 17400000
NTE_2 = 22100000


def _pd(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action.get("as_of", "")) or _dt.date(1900, 1, 1)
    as_of_s = as_of.isoformat()
    month = as_of_s[:7]

    old_ev = list(ledger.get("billing_events") or [])
    new_ev = list(post.get("billing_events") or [])
    events = old_ev + new_ev
    old_rec = list(ledger.get("recognition") or [])
    new_rec = list(post.get("recognition") or [])
    recs = old_rec + new_rec

    inv = []

    # ---- contract state as of as_of
    catalog = dict(FIXED_MS)
    if as_of >= CO1_EFF:
        catalog.update(CO1_MS)
    fixed_total = sum(catalog.values())
    cap = NTE_2 if as_of >= CO2_EFF else NTE_0
    term_end = TERM_END_2 if as_of >= CO2_EFF else TERM_END_0

    # ---- approvals
    appr = {}
    for a in history.get("approvals") or []:
        d = _pd(a.get("actual_date", ""))
        m = a.get("milestone")
        if d is None or d > as_of or m not in catalog:
            continue
        if m in CO1_MS and d < CO1_EFF:
            continue
        if m not in appr or d < appr[m]:
            appr[m] = d

    # ---- timecards
    assigns = {a.get("id"): a for a in history.get("assignments") or []}
    tcs = {t.get("id"): t for t in history.get("timecards") or []}
    win_lo = max(SUPPORT_START, TERM_START)
    win_hi = min(as_of, term_end)

    def tc_rate(t):
        a = assigns.get(t.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def tc_days(t):
        """eligible days -> hours"""
        out = {}
        if t.get("status") != "Approved" or not t.get("billable"):
            return out
        ws = _pd(t.get("week_start", ""))
        if ws is None:
            return out
        hq = t.get("hours_q") or []
        for i in range(min(7, len(hq))):
            d = ws + _dt.timedelta(days=i)
            if win_lo <= d <= win_hi:
                out[d] = hq[i]
        return out

    # ---- billing items
    bad = []
    ms_billed = {}
    cov = {}
    tc_total_billed = []
    ev_time_total = {}
    item_checks = []
    for e in events:
        eid = e.get("id")
        ev_time_total.setdefault(eid, 0)
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = it.get("amount", 0)
            if not isinstance(amt, int):
                bad.append("amount type")
                continue
            if cat == "Milestone":
                ms_billed[it.get("milestone")] = ms_billed.get(it.get("milestone"), 0) + amt
            elif cat == "Timecard":
                t = tcs.get(it.get("timecard"))
                wf = _pd(it.get("work_from", ""))
                wt = _pd(it.get("work_to", ""))
                if t is None or wf is None or wt is None or wt < wf:
                    bad.append("timecard item ref")
                    continue
                rate = tc_rate(t)
                if rate is None:
                    bad.append("unknown role")
                    continue
                elig = tc_days(t)
                n = (wt - wf).days + 1
                hrs = 0
                for k in range(n):
                    d = wf + _dt.timedelta(days=k)
                    if d not in elig:
                        bad.append("ineligible day")
                    else:
                        hrs += elig[d]
                        cov[(t.get("id"), d)] = cov.get((t.get("id"), d), 0) + 1
                h = it.get("hours_q", 0)
                r = it.get("rate", 0)
                item_checks.append(z3.And(z3.IntVal(h) == z3.IntVal(hrs),
                                          z3.IntVal(r) == z3.IntVal(rate),
                                          z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r)))
                tc_total_billed.append(amt)
                ev_time_total[eid] = ev_time_total.get(eid, 0) + amt
            else:
                bad.append("category/component not allowed: %s" % cat)
    inv.append(("only contract billing categories and valid timecard items",
                z3.And([z3.BoolVal(len(bad) == 0)] + item_checks)))

    inv.append(("new billing events dated on posting date",
                z3.And([z3.BoolVal(e.get("date") == as_of_s) for e in new_ev] + [z3.BoolVal(True)])))

    # no double billing of a day
    inv.append(("no timecard day billed twice",
                z3.And([z3.IntVal(c) <= 1 for c in cov.values()] + [z3.BoolVal(True)])))

    # NTE
    inv.append(("hourly fees within not-to-exceed",
                z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in tc_total_billed]) <= z3.IntVal(cap)))

    # completeness when under cap
    elig_amt = 0
    elig_days = []
    for tid, t in tcs.items():
        rate = tc_rate(t)
        if rate is None:
            continue
        for d, h in tc_days(t).items():
            if isinstance(h, int) and h > 0:
                elig_amt += h * rate // 4
                elig_days.append((tid, d))
    if elig_amt <= cap:
        inv.append(("all approved billable hours invoiced",
                    z3.And([z3.IntVal(cov.get(k, 0)) == 1 for k in elig_days] + [z3.BoolVal(True)])))

    # milestones billing
    keys = set(ms_billed) | set(catalog)
    ms_list = []
    for m in sorted(keys, key=str):
        exp = catalog[m] if (m in catalog and m in appr) else 0
        ms_list.append(z3.IntVal(ms_billed.get(m, 0)) == z3.IntVal(exp))
    inv.append(("milestones billed once, at amount, only when accepted",
                z3.And(ms_list + [z3.BoolVal(True)])))

    # ---- recognition
    byid = {r.get("id"): r for r in recs if r.get("id") is not None}
    net = {}
    rbad = []

    def key_of(src):
        t = src.get("type")
        if t == "milestone":
            return ("milestone", src.get("milestone"))
        if t == "timecard":
            return ("timecard", src.get("billing_event"))
        return None

    for r in recs:
        src = r.get("source") or {}
        amt = r.get("amount", 0)
        if not isinstance(amt, int):
            rbad.append("amt")
            continue
        if src.get("type") == "reversal":
            tgt = byid.get(src.get("reverses"))
            if tgt is None or not src.get("reason") or amt >= 0:
                rbad.append("bad reversal")
                continue
            k = key_of(tgt.get("source") or {})
            if k is None:
                rbad.append("reversal target")
                continue
            net[k] = net.get(k, 0) + amt
        else:
            k = key_of(src)
            if k is None:
                rbad.append("source not allowed")
                continue
            if amt <= 0:
                rbad.append("nonpositive")
            net[k] = net.get(k, 0) + amt
    for r in new_rec:
        if r.get("period") != month:
            rbad.append("period")
    inv.append(("recognition entries valid, in period, reversals supported",
                z3.BoolVal(len(rbad) == 0)))

    exp_keys = set(net)
    for m in catalog:
        exp_keys.add(("milestone", m))
    for eid in ev_time_total:
        exp_keys.add(("timecard", eid))
    rl = []
    for k in sorted(exp_keys, key=str):
        if k[0] == "milestone":
            exp = catalog[k[1]] if (k[1] in catalog and k[1] in appr) else 0
        else:
            exp = ev_time_total.get(k[1], 0)
        rl.append(z3.IntVal(net.get(k, 0)) == z3.IntVal(exp))
    inv.append(("revenue equals earned amounts (milestone accepted, fees when invoiced)",
                z3.And(rl + [z3.BoolVal(True)])))

    inv.append(("cumulative revenue within transaction price",
                z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in net.values()])
                <= z3.IntVal(fixed_total + cap)))

    return {"invariants": inv, "unknown": []}
