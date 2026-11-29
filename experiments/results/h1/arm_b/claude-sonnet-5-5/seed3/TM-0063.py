import z3
import datetime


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
CO1_EFFECTIVE = "2027-01-16"
CO1_RATES = {"Senior Consultant": 22000}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, d):
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role in CO1_RATES and d is not None and d >= _d(CO1_EFFECTIVE):
        return CO1_RATES[role]
    return None


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of", ""))
    ts, te = _d(TERM_START), _d(TERM_END)
    unknown = []

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    post_events = list(post.get("billing_events") or [])
    post_recs = list(post.get("recognition") or [])

    assigns = {a.get("id"): a for a in history.get("assignments") or []}
    tcs = {t.get("id"): t for t in history.get("timecards") or []}

    def tc_role(tc):
        a = assigns.get(tc.get("assignment"))
        return a.get("role") if a else None

    def tc_hours(tc, d):
        ws = _d(tc.get("week_start", ""))
        if ws is None:
            return 0
        i = (d - ws).days
        h = tc.get("hours_q") or []
        if 0 <= i < 7 and i < len(h) and isinstance(h[i], int):
            return h[i]
        return 0

    c_elig, c_rate, c_hours, c_amt, c_cat = [], [], [], [], []
    billed_days = {}
    overlap = 0
    total_billed = 0
    ev_total = {}
    ev_ids = set()
    dup_ev = 0

    for ev in events:
        eid = ev.get("id")
        if eid in ev_ids:
            dup_ev += 1
        ev_ids.add(eid)
        ev_total[eid] = 0
        for it in ev.get("items") or []:
            if it.get("category") != "Timecard":
                c_cat.append(z3.BoolVal(False))
                continue
            amt = it.get("amount")
            amt = amt if isinstance(amt, int) else 0
            hq = it.get("hours_q")
            hq = hq if isinstance(hq, int) else 0
            rt = it.get("rate")
            rt = rt if isinstance(rt, int) else 0
            total_billed += amt
            ev_total[eid] += amt
            c_amt.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rt))
            tc = tcs.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if tc is None or wf is None or wt is None or wf > wt:
                c_elig.append(z3.BoolVal(False))
                c_hours.append(z3.BoolVal(False))
                c_rate.append(z3.BoolVal(False))
                continue
            ws = _d(tc.get("week_start", ""))
            ok = (tc.get("status") == "Approved" and tc.get("billable") is True
                  and ws is not None and as_of is not None and ws <= as_of)
            c_elig.append(z3.BoolVal(bool(ok)))
            r1, r2 = _rate(tc_role(tc), wf), _rate(tc_role(tc), wt)
            c_rate.append(z3.BoolVal(r1 is not None and r1 == r2 and r1 == rt))
            inrange = (ws is not None and wf >= ws and wt <= ws + datetime.timedelta(days=6)
                       and wf >= ts and wt <= te and as_of is not None and wt <= as_of)
            s = 0
            d = wf
            n = 0
            while d <= wt and n < 400:
                s += tc_hours(tc, d)
                key = (tc.get("id"), d)
                if key in billed_days:
                    overlap += 1
                billed_days[key] = True
                d += datetime.timedelta(days=1)
                n += 1
            c_hours.append(z3.And(z3.BoolVal(bool(inrange)), _eq(hq, s)))

    inv = []
    inv.append(("only timecard items", z3.And(c_cat)))
    inv.append(("timecard approved and billable", z3.And(c_elig)))
    inv.append(("rate for role and date", z3.And(c_rate)))
    inv.append(("hours match timecard within term", z3.And(c_hours)))
    inv.append(("amount equals hours times rate", z3.And(c_amt)))
    inv.append(("no double billing", _eq(overlap + dup_ev, 0)))
    inv.append(("not-to-exceed cap", z3.IntVal(total_billed) <= z3.IntVal(NTE)))

    # timing
    timing = []
    if as_of is None:
        timing.append(z3.BoolVal(False))
    else:
        nxt = as_of + datetime.timedelta(days=1)
        timing.append(z3.BoolVal(nxt.month != as_of.month))
        for ev in post_events:
            timing.append(z3.BoolVal(ev.get("date") == as_of.isoformat()))
    inv.append(("invoice on month end", z3.And(timing)))

    # omissions
    om = []
    if as_of is not None:
        for tid, tc in tcs.items():
            if not (tc.get("status") == "Approved" and tc.get("billable") is True):
                continue
            role = tc_role(tc)
            ws = _d(tc.get("week_start", ""))
            if ws is None:
                continue
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                if d < ts or d > te or d > as_of:
                    continue
                h = tc_hours(tc, d)
                if h <= 0 or (tid, d) in billed_days:
                    continue
                r = _rate(role, d)
                if r is None:
                    continue
                a = h * r // 4
                om.append(z3.IntVal(total_billed) + z3.IntVal(a) > z3.IntVal(NTE))
    inv.append(("all approved hours invoiced", z3.And(om)))

    # recognition
    rc = []
    lines = {r.get("id"): r for r in recs}
    net = {}
    for r in recs:
        src = r.get("source") or {}
        amt = r.get("amount")
        amt = amt if isinstance(amt, int) else 0
        t = src.get("type")
        if t == "timecard":
            be = src.get("billing_event")
            if be not in ev_total:
                rc.append(z3.BoolVal(False))
                continue
            net[be] = net.get(be, 0) + amt
            evd = None
            for ev in events:
                if ev.get("id") == be:
                    evd = ev.get("date")
            rc.append(z3.BoolVal(isinstance(evd, str) and r.get("period") == evd[:7]))
        elif t == "reversal":
            tgt = lines.get(src.get("reverses"))
            tsrc = (tgt or {}).get("source") or {}
            if (tgt is None or tsrc.get("type") != "timecard" or not src.get("reason")
                    or amt >= 0):
                rc.append(z3.BoolVal(False))
                continue
            be = tsrc.get("billing_event")
            net[be] = net.get(be, 0) + amt
        else:
            rc.append(z3.BoolVal(False))
    for ev in events:
        eid = ev.get("id")
        has_tc = any(i.get("category") == "Timecard" for i in ev.get("items") or [])
        if has_tc or net.get(eid, 0) != 0:
            rc.append(_eq(net.get(eid, 0), ev_total.get(eid, 0)))
    if as_of is not None:
        for r in post_recs:
            if (r.get("source") or {}).get("type") != "reversal":
                rc.append(z3.BoolVal(r.get("period") == as_of.isoformat()[:7]))
    inv.append(("revenue equals invoiced time, in invoice month", z3.And(rc)))

    return {"invariants": inv, "unknown": unknown}
