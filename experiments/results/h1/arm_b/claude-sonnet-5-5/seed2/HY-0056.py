import z3
import datetime

SUPPORT_START = datetime.date(2026, 11, 2)
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 4, 29)
RATES = {"Consultant": 18500, "QA Analyst": 13500}
NTE = 12500000
MIN_Q_AMT = 3375  # smallest amount of one quarter-hour (135*100/4)
MILESTONES = {"M1": 1600000, "M2": 4800000, "M3": 3200000, "M4": 3235000}
HOLDBACK = 2265000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def _all(conds):
    conds = [c for c in conds]
    return z3.And(*conds) if conds else z3.BoolVal(True)


def _b(x):
    return z3.BoolVal(bool(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of_s = action.get("as_of", "")
    as_of = _d(as_of_s) or datetime.date(1900, 1, 1)
    period = as_of_s[:7]

    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rt = list(ledger.get("recognition") or [])
    new_rt = list(post.get("recognition") or [])
    events = old_be + new_be
    recs = old_rt + new_rt

    # approvals
    appr = {}
    for a in history.get("approvals") or []:
        dt = _d(a.get("actual_date", ""))
        m = a.get("milestone")
        if dt and dt <= as_of and m in MILESTONES:
            if m not in appr or dt < appr[m]:
                appr[m] = dt
    final_acc = all(m in appr for m in MILESTONES)
    final_date = max(appr.values()) if final_acc else None

    # timecards
    roles = {}
    for a in history.get("assignments") or []:
        roles[a.get("id")] = a.get("role")
    cards = {}
    for c in history.get("timecards") or []:
        cards[c.get("id")] = c
    lo = max(SUPPORT_START, TERM_START)
    hi = min(as_of, TERM_END)

    def card_days(c):
        ws = _d(c.get("week_start", ""))
        out = {}
        if not ws:
            return out
        hrs = c.get("hours_q") or []
        for k in range(7):
            h = _i(hrs[k]) if k < len(hrs) else 0
            out[ws + datetime.timedelta(days=k)] = h
        return out

    def card_ok(c):
        return (c is not None and c.get("status") == "Approved"
                and c.get("billable") is True and roles.get(c.get("assignment")) in RATES)

    def card_rate(c):
        return RATES.get(roles.get(c.get("assignment")), 0)

    eligible_total = 0
    for c in cards.values():
        if card_ok(c):
            r = card_rate(c)
            for d, h in card_days(c).items():
                if lo <= d <= hi:
                    eligible_total += h * r // 4
    capbind = eligible_total > NTE

    inv = []

    # event ids unique, new events dated as_of
    ids = [e.get("id") for e in events]
    inv.append(("unique billing event ids", _b(len(ids) == len(set(ids)))))
    inv.append(("new invoices dated at as_of",
                _all([_b(e.get("date") == as_of_s) for e in new_be])))

    # categories
    cat_ok = []
    for e in events:
        for it in e.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard":
                cat_ok.append(True)
            elif cat == "Milestone":
                cat_ok.append(it.get("milestone") in MILESTONES)
            elif cat == "Miscellaneous Adjustment":
                cat_ok.append(it.get("component") == "holdback_release")
            else:
                cat_ok.append(False)
    inv.append(("billing item kinds allowed", _all([_b(x) for x in cat_ok])))

    # timecard items
    tc_conds = []
    cover = {}
    tc_total = 0
    ev_tc_sum = {}
    for e in events:
        for it in e.get("items") or []:
            if it.get("category") != "Timecard":
                continue
            amt = _i(it.get("amount"))
            tc_total += amt
            ev_tc_sum[e.get("id")] = ev_tc_sum.get(e.get("id"), 0) + amt
            c = cards.get(it.get("timecard"))
            f = _d(it.get("work_from", ""))
            t = _d(it.get("work_to", ""))
            if not card_ok(c) or not f or not t or f > t:
                tc_conds.append(z3.BoolVal(False))
                continue
            r = card_rate(c)
            days = card_days(c)
            exp = 0
            for d, h in days.items():
                if f <= d <= t:
                    cover[(c.get("id"), d)] = cover.get((c.get("id"), d), 0) + 1
                    if lo <= d <= hi:
                        exp += h
            hq = z3.IntVal(_i(it.get("hours_q")))
            tc_conds.append(z3.IntVal(_i(it.get("rate"))) == r)
            tc_conds.append(z3.IntVal(amt) == hq * r / 4 if False else z3.IntVal(amt) * 4 == hq * r)
            tc_conds.append(hq > 0)
            if capbind:
                tc_conds.append(hq <= exp)
            else:
                tc_conds.append(hq == exp)
            tc_conds.append(_b(t <= hi))
    inv.append(("timecard items valid", _all(tc_conds)))
    inv.append(("no hours billed twice",
                _all([_b(v <= 1) for v in cover.values()])))
    inv.append(("not-to-exceed cap", z3.IntVal(tc_total) <= NTE))
    if capbind:
        inv.append(("hours billed up to cap", z3.IntVal(tc_total + MIN_Q_AMT) > NTE))
    else:
        inv.append(("all eligible hours billed", z3.IntVal(tc_total) == eligible_total))

    # milestone billing
    mb = {m: 0 for m in MILESTONES}
    mb_dates_ok = []
    hb = 0
    hb_dates_ok = []
    for e in events:
        ed = _d(e.get("date", ""))
        for it in e.get("items") or []:
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                m = it["milestone"]
                mb[m] += _i(it.get("amount"))
                mb_dates_ok.append(bool(m in appr and ed and ed >= appr[m]))
            elif (it.get("category") == "Miscellaneous Adjustment"
                  and it.get("component") == "holdback_release"):
                hb += _i(it.get("amount"))
                hb_dates_ok.append(bool(final_acc and ed and ed >= final_date))
    for m, a in MILESTONES.items():
        inv.append(("milestone %s billed once when accepted" % m,
                    z3.IntVal(mb[m]) == (a if m in appr else 0)))
    inv.append(("milestone billing after acceptance", _all([_b(x) for x in mb_dates_ok])))
    inv.append(("holdback billed once at final acceptance",
                z3.IntVal(hb) == (HOLDBACK if final_acc else 0)))
    inv.append(("holdback billing after final acceptance", _all([_b(x) for x in hb_dates_ok])))

    # recognition
    line_by_id = {}
    for r in recs:
        line_by_id[r.get("id")] = r
    rids = [r.get("id") for r in recs]
    inv.append(("unique recognition ids", _b(len(rids) == len(set(rids)))))
    inv.append(("new recognition in current period",
                _all([_b(r.get("period") == period) for r in new_rt])))

    def key(r):
        s = r.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            return ("milestone", s.get("milestone"))
        if t == "holdback":
            return ("holdback", None)
        if t == "timecard":
            return ("timecard", s.get("billing_event"))
        return None

    net = {}
    type_ok = []
    rev_ok = []
    gross_ok = []
    ev_by_id = {e.get("id"): e for e in events}
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        amt = _i(r.get("amount"))
        if t in ("milestone", "holdback", "timecard"):
            k = key(r)
            net[k] = net.get(k, 0) + amt
            gross_ok.append(amt > 0)
            if t == "milestone":
                type_ok.append(s.get("milestone") in MILESTONES)
                if s.get("milestone") in MILESTONES:
                    gross_ok.append(amt == MILESTONES[s["milestone"]])
                    pm = appr.get(s["milestone"])
                    gross_ok.append(bool(pm and (r.get("period") or "") >= str(pm)[:7]))
            elif t == "holdback":
                type_ok.append(True)
                gross_ok.append(amt == HOLDBACK)
                gross_ok.append(bool(final_acc and (r.get("period") or "") >= str(final_date)[:7]))
            else:
                be = ev_by_id.get(s.get("billing_event"))
                type_ok.append(be is not None)
                if be is not None:
                    gross_ok.append((r.get("period") or "") == (be.get("date") or "")[:7])
        elif t == "reversal":
            tgt = line_by_id.get(s.get("reverses"))
            ok = (tgt is not None and tgt is not r and bool(s.get("reason"))
                  and amt == -_i(tgt.get("amount")) and amt < 0
                  and key(tgt) is not None)
            rev_ok.append(ok)
            type_ok.append(True)
            if ok:
                k = key(tgt)
                net[k] = net.get(k, 0) + amt
        else:
            type_ok.append(False)
    inv.append(("recognition source kinds allowed", _all([_b(x) for x in type_ok])))
    inv.append(("recognition lines valid", _all([_b(x) for x in gross_ok])))
    inv.append(("reversals explicit and supported", _all([_b(x) for x in rev_ok])))
    for m, a in MILESTONES.items():
        inv.append(("milestone %s revenue" % m,
                    z3.IntVal(net.get(("milestone", m), 0)) == (a if m in appr else 0)))
    inv.append(("holdback revenue",
                z3.IntVal(net.get(("holdback", None), 0)) == (HOLDBACK if final_acc else 0)))
    tc_rec = []
    for e in events:
        eid = e.get("id")
        tc_rec.append(z3.IntVal(net.get(("timecard", eid), 0)) == ev_tc_sum.get(eid, 0))
    inv.append(("time revenue equals invoiced when invoiced", _all(tc_rec)))
    total_rev = sum(net.values())
    inv.append(("revenue within transaction price",
                z3.IntVal(total_rev) <= 15100000 + NTE))

    return {"invariants": inv, "unknown": []}
