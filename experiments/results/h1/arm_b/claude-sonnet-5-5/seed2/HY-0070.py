import z3
from datetime import date, timedelta

TERM_START = date(2026, 3, 9)
TERM_END_0 = date(2026, 10, 23)
TERM_END_2 = date(2027, 1, 8)
CO2_EFF = date(2026, 9, 10)
SUPPORT_START = date(2026, 7, 27)
NTE_0 = 17400000
NTE_2 = 22100000
RATES = {"Engagement Manager": 26000, "Developer": 15500,
         "QA Analyst": 13500, "Project Coordinator": 10500}
MILESTONES = {"M1": (1650000, date(2026, 1, 1)), "M2": (2500000, date(2026, 1, 1)),
              "M3": (3300000, date(2026, 1, 1)), "M4": (3350000, date(2026, 1, 1)),
              "M5": (2600000, date(2026, 6, 22))}


def check(history, ledger, action):
    I = z3.IntVal
    inv = {}

    def add(name, e):
        inv.setdefault(name, []).append(e)

    F = z3.BoolVal(False)
    try:
        as_of = date.fromisoformat(action["as_of"])
    except Exception:
        return {"invariants": [("as_of valid", F)], "unknown": []}
    post = action.get("post", {}) or {}
    led_be = list((ledger or {}).get("billing_events", []) or [])
    led_rt = list((ledger or {}).get("recognition", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    new_rt = list(post.get("recognition", []) or [])
    all_be = led_be + new_be
    all_rt = led_rt + new_rt
    inv["well-formed"] = [z3.BoolVal(True)]

    term_end = TERM_END_2 if as_of >= CO2_EFF else TERM_END_0
    cap = NTE_2 if as_of >= CO2_EFF else NTE_0
    win_hi = min(as_of, term_end)

    # approvals
    approved = {}
    for a in (history.get("approvals", []) or []):
        try:
            d = date.fromisoformat(a["actual_date"])
            if d <= as_of and a["milestone"] in MILESTONES:
                if a["milestone"] not in approved or d < approved[a["milestone"]]:
                    approved[a["milestone"]] = d
        except Exception:
            pass
    for m, d in list(approved.items()):
        if d < MILESTONES[m][1]:
            approved[m] = MILESTONES[m][1]

    # timecards
    assign = {a.get("id"): a for a in (history.get("assignments", []) or [])}
    cards = {}
    for t in (history.get("timecards", []) or []):
        try:
            ws = date.fromisoformat(t["week_start"])
            a = assign.get(t["assignment"])
            role = a["role"] if a else None
            days = {}
            for i, h in enumerate(t["hours_q"]):
                days[ws + timedelta(days=i)] = h
            cards[t["id"]] = {"days": days, "role": role,
                              "ok": t.get("status") == "Approved" and bool(t.get("billable")) and role in RATES}
        except Exception:
            pass

    def elig_hours(c, lo, hi):
        lo = max(lo, SUPPORT_START)
        hi = min(hi, win_hi)
        return sum(h for d, h in c["days"].items() if lo <= d <= hi)

    # billing
    ms_billed = {}
    card_hours = {}
    ev_time = {}
    ev_date = {}
    time_total = 0
    for ev in all_be:
        try:
            ed = date.fromisoformat(ev["date"])
        except Exception:
            add("well-formed", F)
            continue
        eid = ev.get("id")
        ev_date[eid] = ed
        add("billing date", I(1) if ed <= as_of else F == F and F)
        for it in ev.get("items", []) or []:
            cat = it.get("category")
            try:
                if cat == "Milestone":
                    m = it["milestone"]
                    if m not in MILESTONES:
                        add("milestone billing", F)
                        continue
                    ms_billed[m] = ms_billed.get(m, 0) + it["amount"]
                    add("milestone billing", I(it["amount"]) == I(MILESTONES[m][0]))
                    add("milestone billing", z3.BoolVal(m in approved))
                elif cat == "Timecard":
                    c = cards.get(it["timecard"])
                    if c is None:
                        add("timecard item", F)
                        continue
                    wf = date.fromisoformat(it["work_from"])
                    wt = date.fromisoformat(it["work_to"])
                    add("timecard item", z3.BoolVal(c["ok"]))
                    add("timecard item", z3.BoolVal(wf <= wt and wf >= SUPPORT_START and wt <= win_hi
                                                    and wf in c["days"] and wt in c["days"]))
                    exp = elig_hours(c, wf, wt)
                    add("timecard hours", I(it["hours_q"]) == I(exp))
                    rate = RATES.get(c["role"], -1)
                    add("rate", I(it["rate"]) == I(rate))
                    add("amount", I(it["amount"]) * 4 == I(it["hours_q"]) * I(it["rate"]))
                    card_hours[it["timecard"]] = card_hours.get(it["timecard"], 0) + it["hours_q"]
                    ev_time[eid] = ev_time.get(eid, 0) + it["amount"]
                    time_total += it["amount"]
                else:
                    add("allowed item category", F)
            except Exception:
                add("well-formed", F)
    for ev in new_be:
        try:
            add("billing date", z3.BoolVal(date.fromisoformat(ev["date"]) == as_of))
        except Exception:
            add("billing date", F)

    for m, amt in ms_billed.items():
        add("milestone billed once", I(amt) == I(MILESTONES[m][0]))
    for m in approved:
        add("approved milestone billed", I(ms_billed.get(m, 0)) == I(MILESTONES[m][0]))

    add("not-to-exceed", I(time_total) <= I(cap))
    elig_total = 0
    for cid, c in cards.items():
        if c["ok"]:
            eh = elig_hours(c, SUPPORT_START, win_hi)
            elig_total += eh * RATES[c["role"]] // 4
    for cid, c in cards.items():
        eh = elig_hours(c, SUPPORT_START, win_hi) if c["ok"] else 0
        bh = card_hours.get(cid, 0)
        add("no double billing", I(bh) <= I(eh))
        if elig_total <= cap:
            add("hours billed", I(bh) == I(eh))

    # recognition
    byid = {}
    for r in all_rt:
        if isinstance(r, dict) and r.get("id") is not None:
            byid[r["id"]] = r

    def key(r, depth=0):
        s = r.get("source", {}) or {}
        t = s.get("type")
        if t == "milestone":
            return ("m", s.get("milestone"))
        if t == "timecard":
            return ("t", s.get("billing_event"))
        if t == "reversal" and depth == 0:
            tg = byid.get(s.get("reverses"))
            if tg is None or tg is r:
                return None
            return key(tg, 1)
        return None

    net = {}
    for r in all_rt:
        try:
            s = r.get("source", {}) or {}
            t = s.get("type")
            amt = r["amount"]
            k = key(r)
            if t not in ("milestone", "timecard", "reversal") or k is None:
                add("recognition source allowed", F)
                continue
            net[k] = net.get(k, 0) + amt
            if t == "reversal":
                tg = byid[s["reverses"]]
                add("reversal supported", z3.BoolVal(bool(s.get("reason")) and
                                                     (tg.get("source", {}) or {}).get("type") != "reversal"))
                add("reversal supported", I(amt) < 0)
                add("reversal supported", I(-amt) <= I(tg["amount"]))
            else:
                add("recognition amount positive", I(amt) > 0)
                p = r["period"]
                if t == "milestone":
                    m = s.get("milestone")
                    if m not in approved:
                        add("milestone recognized when accepted", F)
                    else:
                        d = approved[m]
                        add("milestone recognized when accepted", z3.BoolVal(p == "%04d-%02d" % (d.year, d.month)))
                else:
                    d = ev_date.get(s.get("billing_event"))
                    if d is None:
                        add("fees recognized when invoiced", F)
                    else:
                        add("fees recognized when invoiced", z3.BoolVal(p == "%04d-%02d" % (d.year, d.month)))
        except Exception:
            add("well-formed", F)

    for m in MILESTONES:
        want = MILESTONES[m][0] if m in approved else 0
        add("milestone revenue", I(net.get(("m", m), 0)) == I(want))
    evs = set(ev_time.keys()) | {k[1] for k in net if k[0] == "t"}
    for e in evs:
        add("time revenue equals invoiced", I(net.get(("t", e), 0)) == I(ev_time.get(e, 0)))

    out = []
    for n, lst in inv.items():
        out.append((n, z3.And(*lst) if lst else z3.BoolVal(True)))
    return {"invariants": out, "unknown": []}
