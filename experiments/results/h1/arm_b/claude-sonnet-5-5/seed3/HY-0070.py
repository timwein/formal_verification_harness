import z3
import datetime
import calendar

SUPPORT_START = "2026-07-27"
TERM_END_1 = "2026-10-23"
TERM_END_2 = "2027-01-08"
CO2_EFF = "2026-09-10"
NTE_1 = 17400000
NTE_2 = 22100000
RATES = {"Engagement Manager": 26000, "Developer": 15500,
         "QA Analyst": 13500, "Project Coordinator": 10500}
MILESTONES = {"M1": (1650000, "2026-03-09"), "M2": (2500000, "2026-03-09"),
              "M3": (3300000, "2026-03-09"), "M4": (3350000, "2026-03-09"),
              "M5": (2600000, "2026-06-22")}


def _d(s):
    return datetime.date.fromisoformat(s)


def _compute(history, ledger, action):
    v = {}  # name -> violation count

    def bad(name, n=1):
        v[name] = v.get(name, 0) + n

    for nm in ["entry kinds", "dates and ids", "milestone billing", "milestone revenue",
               "timecard items", "timecard completeness", "not-to-exceed",
               "timecard revenue", "reversals", "fixed fee cap"]:
        v[nm] = 0
    as_of = _d(action["as_of"])
    as_of_s = action["as_of"]
    month = as_of_s[:7]
    post = action.get("post", {}) or {}
    led_be = list(ledger.get("billing_events", []) or [])
    led_rc = list(ledger.get("recognition", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    new_rc = list(post.get("recognition", []) or [])
    all_be = led_be + new_be
    all_rc = led_rc + new_rc
    new_rc_ids = set(id(x) for x in new_rc)

    if as_of.day != calendar.monthrange(as_of.year, as_of.month)[1]:
        bad("dates and ids")
    ids = [b.get("id") for b in all_be]
    if len(ids) != len(set(ids)):
        bad("dates and ids")
    rids = [r.get("id") for r in all_rc]
    if len(rids) != len(set(rids)):
        bad("dates and ids")
    for b in new_be:
        if b.get("date") != as_of_s:
            bad("dates and ids")
    for r in new_rc:
        if r.get("period") != month:
            if (r.get("source") or {}).get("type") != "reversal":
                bad("dates and ids")

    approvals = {}
    for a in history.get("approvals", []) or []:
        try:
            dt = _d(a["actual_date"])
        except Exception:
            continue
        if dt <= as_of and (a["milestone"] not in approvals or dt < approvals[a["milestone"]]):
            approvals[a["milestone"]] = dt

    def ms_ok(m):
        if m not in MILESTONES or m not in approvals:
            return False
        return approvals[m] >= _d(MILESTONES[m][1]) and _d(MILESTONES[m][1]) <= as_of

    # timecards
    assign = {a.get("id"): a for a in history.get("assignments", []) or []}
    cards = {t.get("id"): t for t in history.get("timecards", []) or []}
    term_end = _d(TERM_END_2) if as_of >= _d(CO2_EFF) else _d(TERM_END_1)
    cap = NTE_2 if as_of >= _d(CO2_EFF) else NTE_1

    ms_billed = {}
    covered = {}  # (card, date) -> count
    hourly_total = 0
    ev_tc_total = {}
    for b in all_be:
        for it in b.get("items", []) or []:
            cat = it.get("category")
            if cat == "Milestone":
                m = it.get("milestone")
                ms_billed[m] = ms_billed.get(m, 0) + it.get("amount", 0)
                if not ms_ok(m) or it.get("amount") != MILESTONES[m][0]:
                    bad("milestone billing")
            elif cat == "Timecard":
                try:
                    tc = cards.get(it.get("timecard"))
                    if tc is None:
                        bad("timecard items"); continue
                    if tc.get("status") != "Approved" or not tc.get("billable"):
                        bad("timecard items")
                    asg = assign.get(tc.get("assignment"))
                    rate = RATES.get((asg or {}).get("role"))
                    if rate is None or it.get("rate") != rate:
                        bad("timecard items")
                    wf, wt = _d(it["work_from"]), _d(it["work_to"])
                    ws = _d(tc["week_start"])
                    if wf > wt or wf < ws or wt > ws + datetime.timedelta(days=6):
                        bad("timecard items"); continue
                    if wf < _d(SUPPORT_START) or wt > term_end or wt > as_of:
                        bad("timecard items")
                    hrs = 0
                    d = wf
                    while d <= wt:
                        idx = (d - ws).days
                        hrs += tc["hours_q"][idx]
                        k = (tc["id"], d)
                        covered[k] = covered.get(k, 0) + 1
                        d += datetime.timedelta(days=1)
                    if it.get("hours_q") != hrs:
                        bad("timecard items")
                    if rate is not None and it.get("amount", 0) * 4 != it.get("hours_q", 0) * rate:
                        bad("timecard items")
                    hourly_total += it.get("amount", 0)
                    ev_tc_total[b.get("id")] = ev_tc_total.get(b.get("id"), 0) + it.get("amount", 0)
                except Exception:
                    bad("timecard items")
            else:
                bad("entry kinds")
    for k, c in covered.items():
        if c > 1:
            bad("timecard items")
    if hourly_total > cap:
        bad("not-to-exceed")

    # completeness
    entitled = 0
    missing = 0
    for tc in cards.values():
        try:
            if tc.get("status") != "Approved" or not tc.get("billable"):
                continue
            asg = assign.get(tc.get("assignment"))
            rate = RATES.get((asg or {}).get("role"))
            if rate is None:
                continue
            ws = _d(tc["week_start"])
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                h = tc["hours_q"][i]
                if h > 0 and _d(SUPPORT_START) <= d <= min(term_end, as_of):
                    entitled += h * rate // 4
                    if (tc["id"], d) not in covered:
                        missing += 1
        except Exception:
            pass
    if entitled <= cap and missing:
        bad("timecard completeness", missing)

    # fixed fee cap
    ms_total = sum(MILESTONES[m][0] for m in ms_billed if m in MILESTONES)
    max_fee = sum(a for m, (a, e) in MILESTONES.items() if _d(e) <= as_of)
    if ms_total > max_fee:
        bad("fixed fee cap")
    for m, n in ms_billed.items():
        if m in MILESTONES and n > MILESTONES[m][0]:
            bad("milestone billing")
    for m in MILESTONES:
        if ms_ok(m) and ms_billed.get(m, 0) != MILESTONES[m][0]:
            bad("milestone billing")

    # recognition
    by_id = {r.get("id"): r for r in all_rc}
    ms_rec = {}
    ev_rec = {}
    rev_sum = {}
    for r in all_rc:
        s = r.get("source") or {}
        t = s.get("type")
        amt = r.get("amount", 0)
        if t == "milestone":
            m = s.get("milestone")
            ms_rec[m] = ms_rec.get(m, 0) + amt
            if amt <= 0 or not ms_ok(m):
                bad("milestone revenue")
            elif r.get("period", "") < approvals[m].isoformat()[:7]:
                bad("milestone revenue")
        elif t == "timecard":
            e = s.get("billing_event")
            ev_rec[e] = ev_rec.get(e, 0) + amt
            if amt <= 0:
                bad("timecard revenue")
        elif t == "reversal":
            tgt = by_id.get(s.get("reverses"))
            if tgt is None or amt >= 0 or not s.get("reason") or tgt is r:
                bad("reversals")
            else:
                rev_sum[s.get("reverses")] = rev_sum.get(s.get("reverses"), 0) + amt
                ts = tgt.get("source") or {}
                if ts.get("type") == "milestone":
                    ms_rec[ts.get("milestone")] = ms_rec.get(ts.get("milestone"), 0) + amt
                elif ts.get("type") == "timecard":
                    e = ts.get("billing_event")
                    ev_rec[e] = ev_rec.get(e, 0) + amt
                else:
                    bad("reversals")
        else:
            bad("entry kinds")
    for k, s_ in rev_sum.items():
        if k in by_id and -s_ > by_id[k].get("amount", 0):
            bad("reversals")
    for m in MILESTONES:
        want = MILESTONES[m][0] if ms_ok(m) else 0
        if ms_rec.get(m, 0) != want:
            bad("milestone revenue")
    for m in ms_rec:
        if m not in MILESTONES:
            bad("milestone revenue")
    for e in set(list(ev_rec.keys()) + list(ev_tc_total.keys())):
        if ev_rec.get(e, 0) != ev_tc_total.get(e, 0):
            bad("timecard revenue")
    return v


def check(history, ledger, action):
    names = ["entry kinds", "dates and ids", "milestone billing", "milestone revenue",
             "timecard items", "timecard completeness", "not-to-exceed",
             "timecard revenue", "reversals", "fixed fee cap"]
    try:
        v = _compute(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("input well-formed", z3.BoolVal(False))], "unknown": []}
    invs = []
    for n in names:
        invs.append((n, z3.IntVal(v.get(n, 0)) == 0))
    return {"invariants": invs, "unknown": []}
