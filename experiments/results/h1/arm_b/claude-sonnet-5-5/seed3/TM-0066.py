import z3
import datetime

TERM_START = "2026-01-12"
TERM_END = "2026-07-10"
NTE = 75100000
BASE = {"Solution Architect": 28500, "Senior Consultant": 24000, "Developer": 17000,
        "QA Analyst": 14000, "Project Coordinator": 11500}
CHANGES = [("2026-03-15", {"Senior Consultant": 25500, "Developer": 19000, "QA Analyst": 15000}),
           ("2026-05-16", {"Developer": 21000, "QA Analyst": 15500})]


def _d(s):
    return datetime.date.fromisoformat(s)


def _rate(role, day):
    r = BASE.get(role)
    for eff, m in CHANGES:
        if day >= _d(eff) and role in m:
            r = m[role]
    return r


def _check(history, ledger, action):
    inv = []
    as_of_s = action["as_of"]
    as_of = _d(as_of_s)
    post = action.get("post", {}) or {}
    ledger = ledger or {}
    L_be = list(ledger.get("billing_events", []) or [])
    P_be = list(post.get("billing_events", []) or [])
    L_rt = list(ledger.get("recognition", []) or [])
    P_rt = list(post.get("recognition", []) or [])
    all_be = L_be + P_be
    all_rt = L_rt + P_rt
    tcs = {t["id"]: t for t in history.get("timecards", [])}
    asg = {a["id"]: a for a in history.get("assignments", [])}
    ts, te = _d(TERM_START), _d(TERM_END)

    def tc_days(tc):
        ws = _d(tc["week_start"])
        return [(ws + datetime.timedelta(days=i), int(h)) for i, h in enumerate(tc["hours_q"])]

    def tc_role(tc):
        a = asg.get(tc.get("assignment"))
        return a.get("role") if a else None

    def tc_ok(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True and tc_role(tc) in BASE

    # events
    inv.append(("billing event dated at as_of month end",
                z3.BoolVal(all(e.get("date") == as_of_s for e in P_be))))
    ids = [e.get("id") for e in all_be]
    inv.append(("billing event ids unique", z3.BoolVal(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in all_rt]
    inv.append(("recognition ids unique", z3.BoolVal(len(rids) == len(set(rids)))))

    cover = {}
    cat_ok = True
    item_conds = []
    billed_terms = []
    ev_total = {}
    for e in all_be:
        tot = 0
        for it in e.get("items", []) or []:
            if it.get("category") != "Timecard":
                cat_ok = False
                continue
            amt = int(it.get("amount", 0))
            tot += amt
            billed_terms.append(z3.IntVal(amt))
            try:
                tc = tcs.get(it.get("timecard"))
                if tc is None:
                    item_conds.append(z3.BoolVal(False))
                    continue
                f, t = _d(it["work_from"]), _d(it["work_to"])
                ws = _d(tc["week_start"])
                ok = tc_ok(tc) and f <= t and ws <= f and t <= ws + datetime.timedelta(days=6)
                ok = ok and ts <= f and t <= te and t <= as_of
                days = [(d, h) for d, h in tc_days(tc) if f <= d <= t]
                hrs = sum(h for _, h in days)
                role = tc_role(tc)
                rate = int(it["rate"])
                rate_ok = all(_rate(role, d) == rate for d, h in days if h > 0)
                item_conds.append(z3.BoolVal(bool(ok and rate_ok)))
                item_conds.append(z3.IntVal(int(it["hours_q"])) == z3.IntVal(hrs))
                item_conds.append(z3.IntVal(amt) ==
                                  (z3.IntVal(int(it["hours_q"])) * z3.IntVal(rate)) / 4)
                for d, h in days:
                    if h > 0:
                        cover[(tc["id"], d)] = cover.get((tc["id"], d), 0) + 1
            except Exception:
                item_conds.append(z3.BoolVal(False))
        ev_total[e.get("id")] = tot
    inv.append(("only timecard items billed", z3.BoolVal(cat_ok)))
    inv.append(("timecard items valid: approved, billable, in term, hours and rate correct",
                z3.And(*item_conds) if item_conds else z3.BoolVal(True)))
    inv.append(("no hours billed twice", z3.BoolVal(all(v == 1 for v in cover.values()))))
    total = z3.Sum(*billed_terms) if billed_terms else z3.IntVal(0)
    inv.append(("billing within not-to-exceed", total <= z3.IntVal(NTE)))

    # completeness
    elig = []
    elig_amt = 0
    for tc in tcs.values():
        try:
            if not tc_ok(tc):
                continue
            role = tc_role(tc)
            for d, h in tc_days(tc):
                if h > 0 and ts <= d <= te and d <= as_of:
                    elig.append((tc["id"], d))
                    elig_amt += h * _rate(role, d) // 4
        except Exception:
            pass
    if elig_amt <= NTE:
        inv.append(("all approved billable hours to date invoiced",
                    z3.BoolVal(all(cover.get(k, 0) >= 1 for k in elig))))

    # recognition
    ev_date = {e.get("id"): e.get("date") for e in all_be}
    rec_ok = True
    rec_sum = {}
    rec_terms = []
    for r in all_rt:
        src = r.get("source", {}) or {}
        rec_terms.append(z3.IntVal(int(r.get("amount", 0))))
        if src.get("type") != "timecard" or src.get("billing_event") not in ev_date:
            rec_ok = False
            continue
        be = src["billing_event"]
        if r.get("period") != str(ev_date[be])[:7]:
            rec_ok = False
        rec_sum[be] = rec_sum.get(be, 0) + int(r.get("amount", 0))
    inv.append(("recognition only time revenue, tied to its invoice and month", z3.BoolVal(rec_ok)))
    inv.append(("revenue equals amount invoiced per invoice",
                z3.BoolVal(all(rec_sum.get(k, 0) == v for k, v in ev_total.items()))))
    rtot = z3.Sum(*rec_terms) if rec_terms else z3.IntVal(0)
    inv.append(("revenue within not-to-exceed", rtot <= z3.IntVal(NTE)))
    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        inv = _check(history, ledger, action)
    except Exception:
        inv = [("malformed input", z3.BoolVal(False))]
    return {"invariants": inv, "unknown": []}
