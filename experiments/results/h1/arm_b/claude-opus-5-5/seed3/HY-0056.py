import z3
import datetime
import calendar

# ---------------- Contract constants ----------------
CONTRACT = "Order Management Implementation and Stabilization - Halcyon Wharf Partners / Pinecrest Mutual"
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 4, 29)
SUPPORT_START = datetime.date(2026, 11, 2)

FIXED_FEE = 15100000            # $151,000 in cents
MILESTONES = {                  # amounts in cents
    "M1": 1600000,
    "M2": 4800000,
    "M3": 3200000,
    "M4": 3235000,
}
HOLDBACK = 2265000              # 15% of fixed fee
RATES = {"Consultant": 18500, "QA Analyst": 13500}   # cents per hour
NTE = 12500000                  # hourly not-to-exceed, cents
# No change orders have been signed on this contract.

F = z3.BoolVal(False)
T = z3.BoolVal(True)


def _d(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _o(d):
    return d.toordinal() if isinstance(d, datetime.date) else None


def _gi(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _per(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return y * 12 + m - 1


def _pm(d):
    return d.year * 12 + d.month - 1 if isinstance(d, datetime.date) else None


def _lst(x):
    return x if isinstance(x, list) else []


def _key(x):
    try:
        hash(x)
        return x
    except Exception:
        return repr(x)


def _AND(xs):
    xs = list(xs)
    if not xs:
        return T
    if len(xs) == 1:
        return xs[0]
    return z3.And(xs)


def _S(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    return z3.Sum(xs)


def _eq(a, b):
    if a is None or b is None:
        return F
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return F
    return z3.IntVal(a) <= z3.IntVal(b)


def _hours_list(tc):
    hq = tc.get("hours_q") if isinstance(tc, dict) else None
    if not isinstance(hq, list) or len(hq) != 7:
        return None
    out = []
    for h in hq:
        hi = _gi(h)
        if hi is None or hi < 0:
            return None
        out.append(hi)
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    order = []
    inv = {}

    def add(name, e):
        if name not in inv:
            inv[name] = []
            order.append(name)
        inv[name].append(e)

    if not isinstance(action, dict):
        return {"invariants": [("valid action", F)], "unknown": []}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid action date", F)], "unknown": []}
    as_of_o = _o(as_of)

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    raw = [_lst(ledger.get("billing_events")), _lst(post.get("billing_events")),
           _lst(ledger.get("recognition")), _lst(post.get("recognition"))]
    add("entries well-formed", z3.BoolVal(all(isinstance(e, dict) for r in raw for e in r)))
    lbe = [e for e in raw[0] if isinstance(e, dict)]
    pbe = [e for e in raw[1] if isinstance(e, dict)]
    lrt = [e for e in raw[2] if isinstance(e, dict)]
    prt = [e for e in raw[3] if isinstance(e, dict)]
    cbe = lbe + pbe
    crt = lrt + prt

    # action is at a month end
    last = calendar.monthrange(as_of.year, as_of.month)[1]
    add("action dated at month end", _eq(as_of.day, last))

    # ---------------- history (facts on or before as_of) ----------------
    appr = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    final = max(appr.values()) if all(m in appr for m in MILESTONES) else None

    roles = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in roles:
            roles[a["id"]] = a.get("role")
    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"] not in tcs:
            tcs[t["id"]] = t

    def tc_rate(tc):
        if not isinstance(tc, dict):
            return None
        role = roles.get(tc.get("assignment")) if isinstance(tc.get("assignment"), str) else None
        return RATES.get(role) if isinstance(role, str) else None

    # ---------------- unique ids ----------------
    be_ids = [_key(e.get("id")) for e in cbe]
    add("billing event ids unique", z3.BoolVal(len(be_ids) == len(set(be_ids)) and all(i is not None for i in be_ids)))
    rt_ids = [_key(r.get("id")) for r in crt]
    add("recognition ids unique", z3.BoolVal(len(rt_ids) == len(set(rt_ids)) and all(i is not None for i in rt_ids)))

    be_by_id = {}
    for e in cbe:
        k = _key(e.get("id"))
        if k not in be_by_id:
            be_by_id[k] = e

    # ---------------- posted billing events ----------------
    for ev in pbe:
        ed = _d(ev.get("date"))
        add("posted billing events dated on action date", _eq(_o(ed), as_of_o))
        items = ev.get("items")
        if not isinstance(items, list) or not items:
            add("billing event has items", F)
            continue
        for it in items:
            if not isinstance(it, dict):
                add("billing items well-formed", F)
                continue
            cat = it.get("category")
            amt = _gi(it.get("amount"))
            if cat == "Timecard":
                tcid = it.get("timecard")
                tc = tcs.get(tcid) if isinstance(tcid, str) else None
                ok = tc is not None and tc.get("status") == "Approved" and tc.get("billable") is True
                add("timecard item: approved billable timecard", z3.BoolVal(ok))
                ws = _d(tc.get("week_start")) if tc else None
                wf = _d(it.get("work_from"))
                wt = _d(it.get("work_to"))
                if ws is None or wf is None or wt is None:
                    add("timecard item: work dates within timecard week", F)
                    add("timecard item: work in support phase within term", F)
                    add("timecard item: work not after invoice date", F)
                else:
                    add("timecard item: work dates within timecard week",
                        z3.And(z3.IntVal(_o(wf)) >= z3.IntVal(_o(ws)),
                               z3.IntVal(_o(wt)) <= z3.IntVal(_o(ws) + 6),
                               z3.IntVal(_o(wf)) <= z3.IntVal(_o(wt))))
                    add("timecard item: work in support phase within term",
                        z3.And(z3.IntVal(_o(wf)) >= z3.IntVal(_o(SUPPORT_START)),
                               z3.IntVal(_o(wt)) <= z3.IntVal(_o(TERM_END))))
                    add("timecard item: work not after invoice date", _le(_o(wt), _o(ed)))
                rate_exp = tc_rate(tc)
                rate = _gi(it.get("rate"))
                hq = _gi(it.get("hours_q"))
                add("timecard item: rate for role", _eq(rate, rate_exp))
                hours = _hours_list(tc) if tc else None
                exp_h = None
                if hours is not None and ws is not None and wf is not None and wt is not None:
                    exp_h = sum(hours[i] for i in range(7)
                                if wf <= ws + datetime.timedelta(days=i) <= wt)
                add("timecard item: hours match timecard", _eq(hq, exp_h))
                add("timecard item: positive hours", F if hq is None else z3.IntVal(hq) > 0)
                if amt is None or hq is None or rate is None:
                    add("timecard item: amount equals hours times rate", F)
                else:
                    add("timecard item: amount equals hours times rate",
                        z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            elif cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    add("milestone item: known milestone", F)
                    continue
                add("milestone item: contract amount", _eq(amt, MILESTONES[m]))
                add("milestone item: billed only after written acceptance",
                    _le(_o(appr.get(m)), _o(ed)) if m in appr else F)
            elif cat == "Miscellaneous Adjustment":
                comp = it.get("component")
                if comp != "holdback_release":
                    add("adjustment: only holdback release allowed", F)
                    continue
                add("holdback release: amount", _eq(amt, HOLDBACK))
                add("holdback release: billed only after final acceptance",
                    _le(_o(final), _o(ed)) if final is not None else F)
            else:
                add("billing item category allowed", F)

    # ---------------- combined billing checks ----------------
    tc_items = []
    ms_count = {m: 0 for m in MILESTONES}
    hb_count = 0
    for ev in cbe:
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                continue
            cat = it.get("category")
            if cat == "Timecard":
                tc_items.append((_key(it.get("timecard")), _d(it.get("work_from")),
                                 _d(it.get("work_to")), _gi(it.get("amount"))))
            elif cat == "Milestone" and it.get("milestone") in MILESTONES:
                ms_count[it.get("milestone")] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_count += 1

    # no hours invoiced twice
    for i in range(len(tc_items)):
        for j in range(i + 1, len(tc_items)):
            a = tc_items[i]
            b = tc_items[j]
            if a[0] != b[0] or None in (a[1], a[2], b[1], b[2]):
                continue
            add("timecard hours not invoiced twice",
                z3.Or(z3.IntVal(_o(a[2])) < z3.IntVal(_o(b[1])),
                      z3.IntVal(_o(b[2])) < z3.IntVal(_o(a[1]))))
    covered = set()
    for (tid, wf, wt, _a) in tc_items:
        if wf is None or wt is None or wt < wf or (wt - wf).days > 6:
            continue
        for k in range((wt - wf).days + 1):
            covered.add((tid, _o(wf) + k))

    billed_total = _S([z3.IntVal(a) for (_t, _f, _w, a) in tc_items if a is not None])
    add("hourly invoicing within not-to-exceed", billed_total <= z3.IntVal(NTE))

    # all approved billable support hours invoiced (up to the NTE)
    unbilled = 0
    min_q = None
    for tid, tc in tcs.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hours = _hours_list(tc)
        rate = tc_rate(tc)
        if ws is None or hours is None or rate is None:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d < SUPPORT_START or d > TERM_END or d > as_of or hours[i] <= 0:
                continue
            if (tid, _o(d)) in covered:
                continue
            unbilled += hours[i] * rate // 4
            q = rate // 4
            min_q = q if min_q is None else min(min_q, q)
    if min_q is None:
        add("approved billable hours invoiced at month end", z3.IntVal(unbilled) == z3.IntVal(0))
    else:
        add("approved billable hours invoiced at month end",
            z3.Or(z3.IntVal(unbilled) == z3.IntVal(0),
                  z3.IntVal(NTE) - billed_total < z3.IntVal(min_q)))

    for m in MILESTONES:
        add("milestone billed at most once", z3.IntVal(ms_count[m]) <= z3.IntVal(1))
        if m in appr:
            add("accepted milestone invoiced", z3.IntVal(ms_count[m]) >= z3.IntVal(1))
    add("holdback billed at most once", z3.IntVal(hb_count) <= z3.IntVal(1))
    if final is not None:
        add("holdback invoiced on final acceptance", z3.IntVal(hb_count) >= z3.IntVal(1))

    # ---------------- recognition ----------------
    rt_by_id = {}
    for r in crt:
        k = _key(r.get("id"))
        if k not in rt_by_id:
            rt_by_id[k] = r

    def src_of(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def tc_sum(ev):
        vals = []
        n = 0
        for it in _lst(ev.get("items")):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                n += 1
                a = _gi(it.get("amount"))
                if a is None:
                    return None, n
                vals.append(a)
        return sum(vals), n

    for r in prt:
        add("posted revenue in action month", _eq(_per(r.get("period")), _pm(as_of)))
        amt = _gi(r.get("amount"))
        src = src_of(r)
        st = src.get("type")
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                add("milestone revenue: known milestone", F)
                continue
            add("milestone revenue: contract amount", _eq(amt, MILESTONES[m]))
            add("milestone revenue: in month of written acceptance",
                _eq(_per(r.get("period")), _pm(appr[m])) if m in appr else F)
        elif st == "holdback":
            add("holdback revenue: amount", _eq(amt, HOLDBACK))
            add("holdback revenue: in month of final acceptance",
                _eq(_per(r.get("period")), _pm(final)) if final is not None else F)
        elif st == "timecard":
            ev = be_by_id.get(_key(src.get("billing_event")))
            if ev is None:
                add("hourly revenue: billing event exists", F)
                continue
            s, n = tc_sum(ev)
            add("hourly revenue: billing event has time items", z3.BoolVal(n > 0))
            add("hourly revenue: equals amount invoiced", _eq(amt, s))
            add("hourly revenue: in month invoiced",
                _eq(_per(r.get("period")), _pm(_d(ev.get("date")))))
        elif st == "reversal":
            tgt = rt_by_id.get(_key(src.get("reverses")))
            if tgt is None or tgt is r or src_of(tgt).get("type") == "reversal":
                add("reversal: reverses an existing revenue line", F)
                continue
            add("reversal: negates original amount",
                _eq(amt, -_gi(tgt.get("amount")) if _gi(tgt.get("amount")) is not None else None))
            reason = src.get("reason")
            add("reversal: reason given", z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
        else:
            add("revenue source type allowed", F)

    # reversals: at most one per original line
    rev_count = {}
    for r in crt:
        s = src_of(r)
        if s.get("type") == "reversal":
            k = _key(s.get("reverses"))
            rev_count[k] = rev_count.get(k, 0) + 1
    for k, c in rev_count.items():
        add("line reversed at most once", z3.IntVal(c) <= z3.IntVal(1))
    reversed_ids = set(rev_count.keys())
    eff = [r for r in crt if src_of(r).get("type") != "reversal"
           and _key(r.get("id")) not in reversed_ids]

    ms_rev = {m: 0 for m in MILESTONES}
    hb_rev = 0
    tc_rev = {}
    fixed_amts = []
    hourly_amts = []
    for r in eff:
        s = src_of(r)
        st = s.get("type")
        a = _gi(r.get("amount"))
        if st == "milestone" and s.get("milestone") in MILESTONES:
            ms_rev[s.get("milestone")] += 1
            if a is not None:
                fixed_amts.append(z3.IntVal(a))
        elif st == "holdback":
            hb_rev += 1
            if a is not None:
                fixed_amts.append(z3.IntVal(a))
        elif st == "timecard":
            k = _key(s.get("billing_event"))
            tc_rev[k] = tc_rev.get(k, 0) + 1
            if a is not None:
                hourly_amts.append(z3.IntVal(a))

    for m in MILESTONES:
        if m in appr:
            add("accepted milestone recognised exactly once", z3.IntVal(ms_rev[m]) == z3.IntVal(1))
        else:
            add("no revenue for unaccepted milestone", z3.IntVal(ms_rev[m]) == z3.IntVal(0))
    if final is not None:
        add("holdback recognised exactly once on final acceptance", z3.IntVal(hb_rev) == z3.IntVal(1))
    else:
        add("no holdback revenue before final acceptance", z3.IntVal(hb_rev) == z3.IntVal(0))

    for k, c in tc_rev.items():
        add("hourly revenue at most once per invoice", z3.IntVal(c) <= z3.IntVal(1))
    for ev in cbe:
        s, n = tc_sum(ev)
        if n > 0:
            c = tc_rev.get(_key(ev.get("id")), 0)
            add("invoiced hours recognised", z3.IntVal(c) == z3.IntVal(1))

    add("fixed fee revenue within fixed fee", _S(fixed_amts) <= z3.IntVal(FIXED_FEE))
    add("hourly revenue within not-to-exceed", _S(hourly_amts) <= z3.IntVal(NTE))

    invariants = [(name, _AND(inv[name])) for name in order]
    return {"invariants": invariants, "unknown": []}
