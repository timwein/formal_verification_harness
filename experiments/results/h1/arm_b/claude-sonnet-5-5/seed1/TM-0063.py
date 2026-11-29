import z3
import datetime as _dt

TERM_START = "2026-07-06"
TERM_END = "2027-02-26"
NTE = 83200000
BASE_RATES = {
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}
SENIOR_ROLE = "Senior Consultant"
SENIOR_RATE = 22000
SENIOR_FROM = "2027-01-16"


def _d(s):
    return _dt.date.fromisoformat(s)


def _rate(role, day):
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role == SENIOR_ROLE and day >= _d(SENIOR_FROM):
        return SENIOR_RATE
    return None


def check(history, ledger, action):
    inv = []
    unknown = []

    def eq(a, b):
        return z3.IntVal(int(a)) == z3.IntVal(int(b))

    def ok(c):
        return z3.BoolVal(bool(c))

    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    ts, te = _d(TERM_START), _d(TERM_END)
    post = action.get("post", {}) or {}
    led_events = list((ledger or {}).get("billing_events", []) or [])
    post_events = list(post.get("billing_events", []) or [])
    events = led_events + post_events
    recs = list((ledger or {}).get("recognition", []) or []) + list(post.get("recognition", []) or [])

    tcs = {}
    for t in (history or {}).get("timecards", []) or []:
        tcs[t.get("id")] = t
    asg = {}
    for a in (history or {}).get("assignments", []) or []:
        asg[a.get("id")] = a

    def day_info(tc, i):
        """return (date, hours, rate) for day i of timecard"""
        ws = _d(tc["week_start"])
        day = ws + _dt.timedelta(days=i)
        h = int(tc["hours_q"][i])
        role = asg[tc["assignment"]].get("role")
        return day, h, _rate(role, day)

    def eligible_tc(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    # ---- item checks
    item_ok = []
    cover = {}
    total_billed = 0
    for ev in events:
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                item_ok.append(ok(False))
                continue
            try:
                amt = int(it["amount"])
                total_billed += amt
                tc = tcs.get(it["timecard"])
                if tc is None or tc.get("assignment") not in asg:
                    item_ok.append(ok(False))
                    continue
                item_ok.append(ok(eligible_tc(tc)))
                wf, wt = _d(it["work_from"]), _d(it["work_to"])
                ws = _d(tc["week_start"])
                item_ok.append(ok(ws <= wf <= wt <= ws + _dt.timedelta(days=6)))
                item_ok.append(ok(wt <= as_of and wf >= ts and wt <= te))
                hrs = 0
                exp = 0
                rates = set()
                missing = False
                for i in range(7):
                    day, h, r = day_info(tc, i)
                    if wf <= day <= wt:
                        cover[(tc["id"], i)] = cover.get((tc["id"], i), 0) + 1
                        if h > 0:
                            hrs += h
                            if r is None:
                                missing = True
                            else:
                                exp += h * r // 4
                                rates.add(r)
                item_ok.append(ok(not missing))
                item_ok.append(eq(it["hours_q"], hrs))
                item_ok.append(eq(amt, exp))
                if len(rates) == 1:
                    item_ok.append(eq(it["rate"], list(rates)[0]))
            except Exception:
                item_ok.append(ok(False))
    inv.append(("timecard items valid and priced correctly", z3.And(*item_ok) if item_ok else z3.BoolVal(True)))

    inv.append(("no hours billed twice",
                z3.And(*[eq(1, 1) if c <= 1 else ok(False) for c in cover.values()]) if cover else z3.BoolVal(True)))

    inv.append(("not-to-exceed amount",
                z3.IntVal(total_billed) <= z3.IntVal(NTE)))

    # ---- omissions
    try:
        elig_total = 0
        missed = 0
        for tc in tcs.values():
            if not eligible_tc(tc) or tc.get("assignment") not in asg:
                continue
            for i in range(7):
                day, h, r = day_info(tc, i)
                if h > 0 and r is not None and ts <= day <= te and day <= as_of:
                    elig_total += h * r // 4
                    if cover.get((tc["id"], i), 0) == 0:
                        missed += 1
        if elig_total <= NTE:
            inv.append(("all approved billable hours invoiced", eq(missed, 0)))
    except Exception:
        inv.append(("all approved billable hours invoiced", z3.BoolVal(False)))

    # ---- events
    ids = [e.get("id") for e in events]
    inv.append(("billing event ids unique", ok(len(ids) == len(set(ids)))))
    dates_ok = []
    for e in post_events:
        dates_ok.append(ok(e.get("date") == action.get("as_of")))
        dates_ok.append(ok(len(e.get("items", []) or []) > 0))
    inv.append(("new invoices dated at month end", z3.And(*dates_ok) if dates_ok else z3.BoolVal(True)))
    rids = [r.get("id") for r in recs]
    inv.append(("recognition ids unique", ok(len(rids) == len(set(rids)))))

    # ---- recognition equals invoiced (earned when invoiced)
    ev_by_id = {e.get("id"): e for e in events}
    rec_ok = []
    sums = {}
    for r in recs:
        src = r.get("source", {}) or {}
        if src.get("type") != "timecard":
            rec_ok.append(ok(False))
            continue
        be = src.get("billing_event")
        e = ev_by_id.get(be)
        if e is None:
            rec_ok.append(ok(False))
            continue
        sums[be] = sums.get(be, 0) + int(r.get("amount", 0))
        rec_ok.append(ok(r.get("period") == str(e.get("date"))[:7]))
    for e in events:
        tot = 0
        for it in e.get("items", []) or []:
            try:
                tot += int(it.get("amount", 0))
            except Exception:
                pass
        rec_ok.append(eq(sums.get(e.get("id"), 0), tot))
    inv.append(("revenue recognised equals amount invoiced, in invoice month",
                z3.And(*rec_ok) if rec_ok else z3.BoolVal(True)))

    return {"invariants": inv, "unknown": unknown}
