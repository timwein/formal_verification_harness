import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants (Alder & Finch / Bellamy Foods - Finance Transformation)
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 1, 9)
TERM_START = datetime.date(2026, 2, 2)
TERM_END = datetime.date(2026, 10, 28)
SUPPORT_START = datetime.date(2026, 6, 22)

CO1_EFF = datetime.date(2026, 4, 23)   # adds M4, +$36,000 fixed fee
CO2_EFF = datetime.date(2026, 7, 31)   # Developer $200
CO3_EFF = datetime.date(2026, 9, 16)   # new rate card incl. Senior Consultant

BASE_MILESTONES = {"M1": 5200000, "M2": 10400000, "M3": 10400000}
M4_AMOUNT = 3600000
BASE_FIXED_FEE = 26000000
NTE = 26600000                          # never raised by any change order
MAX_QUARTER_HOUR_VALUE = 24500 // 4     # largest rate / 4, for the cap slack

ALLOWED_BILLING_CATEGORIES = ("Timecard", "Milestone")
ALLOWED_RECOGNITION_SOURCES = ("milestone", "timecard", "reversal")


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate_on(role, d):
    """Rate in cents per hour for role on work date d, or None if no rate."""
    if role == "Senior Consultant":
        return 24500 if d >= CO3_EFF else None
    if role == "Consultant":
        return 21000 if d >= CO3_EFF else 19000
    if role == "Developer":
        if d >= CO3_EFF:
            return 22000
        if d >= CO2_EFF:
            return 20000
        return 19000
    if role == "Project Coordinator":
        return 10500 if d >= CO3_EFF else 10000
    return None


def _milestones(asof):
    ms = dict(BASE_MILESTONES)
    if asof >= CO1_EFF:
        ms["M4"] = M4_AMOUNT
    return ms


def _fixed_fee(asof):
    return BASE_FIXED_FEE + (M4_AMOUNT if asof >= CO1_EFF else 0)


def _conj(lst):
    lst = [x for x in lst]
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def _dicts(x):
    if not isinstance(x, list):
        return []
    return [e for e in x if isinstance(e, dict)]


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    F = z3.BoolVal(False)
    I = z3.IntVal
    inv = []
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    asof = _pd(action.get("as_of"))
    if asof is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    asof_month = asof.strftime("%Y-%m")
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    L_be = _dicts(ledger.get("billing_events"))
    L_rt = _dicts(ledger.get("recognition"))
    P_be = _dicts(post.get("billing_events"))
    P_rt = _dicts(post.get("recognition"))
    all_be = L_be + P_be
    all_rt = L_rt + P_rt

    MS = _milestones(asof)

    # ---- approvals known by as_of ----
    appr = {}
    for a in _dicts(history.get("approvals")):
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if m not in MS or d is None or d > asof:
            continue
        if m == "M4" and d < CO1_EFF:
            continue
        if m not in appr or d < appr[m]:
            appr[m] = d

    # ---- assignments / timecards ----
    roles = {}
    for a in _dicts(history.get("assignments")):
        if a.get("id") not in roles:
            roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in _dicts(history.get("timecards")):
        ws = _pd(t.get("week_start"))
        if ws is None or ws > asof:
            continue
        if t.get("id") not in tcs:
            tcs[t.get("id")] = t

    def tc_hours(t):
        h = t.get("hours_q")
        if isinstance(h, list) and len(h) == 7 and all(_isint(x) and x >= 0 for x in h):
            return h
        return None

    def day_eligible(t, d):
        if t.get("status") != "Approved" or t.get("billable") is not True:
            return False
        if d < SUPPORT_START or d > asof or d > TERM_END or d < TERM_START:
            return False
        role = roles.get(t.get("assignment"))
        return _rate_on(role, d) is not None

    def time_items(be):
        return [it for it in _dicts(be.get("items")) if it.get("category") == "Timecard"]

    # ---- 1. unique ids ----
    led_be_ids = [b.get("id") for b in L_be]
    led_rt_ids = [r.get("id") for r in L_rt]
    ok = True
    seen = set(led_be_ids)
    for b in P_be:
        if b.get("id") is None or b.get("id") in seen:
            ok = False
        seen.add(b.get("id"))
    seen = set(led_rt_ids)
    for r in P_rt:
        if r.get("id") is None or r.get("id") in seen:
            ok = False
        seen.add(r.get("id"))
    inv.append(("unique ids for new postings", z3.BoolVal(ok)))

    # ---- 2. billing event dates ----
    conds = []
    for b in P_be:
        d = _pd(b.get("date"))
        if d is None:
            conds.append(F)
            continue
        c = d <= asof and d.strftime("%Y-%m") == asof_month
        if time_items(b):
            c = c and d.day == calendar.monthrange(d.year, d.month)[1]
        conds.append(z3.BoolVal(c))
    inv.append(("billing event dated in the posting month", _conj(conds)))

    # ---- 3. allowed billing categories ----
    conds = []
    for b in P_be:
        if not isinstance(b.get("items"), list):
            conds.append(F)
            continue
        for it in b.get("items"):
            conds.append(z3.BoolVal(isinstance(it, dict) and
                                    it.get("category") in ALLOWED_BILLING_CATEGORIES))
    inv.append(("only timecard and milestone billing allowed", _conj(conds)))

    # ---- ranges per timecard (for overlap) ----
    ranges = {}
    for bi, b in enumerate(all_be):
        for ii, it in enumerate(time_items(b)):
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            if wf is None or wt is None:
                continue
            ranges.setdefault(it.get("timecard"), []).append((wf, wt, (bi, ii)))

    # ---- 4. timecard item validity ----
    conds = []
    nL = len(L_be)
    for pbi, b in enumerate(P_be):
        for ii, it in enumerate(time_items(b)):
            t = tcs.get(it.get("timecard"))
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            hq, rate, amt = it.get("hours_q"), it.get("rate"), it.get("amount")
            if t is None or wf is None or wt is None or not (_isint(hq) and _isint(rate) and _isint(amt)):
                conds.append(F)
                continue
            hrs = tc_hours(t)
            ws = _pd(t.get("week_start"))
            role = roles.get(t.get("assignment"))
            struct = hrs is not None and ws is not None and ws <= wf <= wt <= ws + datetime.timedelta(days=6)
            rng_h = 0
            if struct:
                d = wf
                while d <= wt:
                    h = hrs[(d - ws).days]
                    if h > 0:
                        if not day_eligible(t, d) or _rate_on(role, d) != rate:
                            struct = False
                        rng_h += h
                    d += datetime.timedelta(days=1)
            conds.append(z3.And(z3.BoolVal(struct), I(hq) > 0, I(hq) <= I(rng_h),
                                I(amt) * 4 == I(hq) * I(rate)))
    inv.append(("timecard items: eligible approved support hours at the role rate", _conj(conds)))

    # ---- 5. no double billing of time ----
    ok = True
    for pbi, b in enumerate(P_be):
        key_bi = nL + pbi
        for ii, it in enumerate(time_items(b)):
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            if wf is None or wt is None:
                continue
            for (of, ot, k) in ranges.get(it.get("timecard"), []):
                if k == (key_bi, ii):
                    continue
                if wf <= ot and of <= wt:
                    ok = False
    inv.append(("no time billed twice", z3.BoolVal(ok)))

    # ---- 6/7. completeness and Not-to-Exceed ----
    def amt_of(it):
        a = it.get("amount")
        return a if _isint(a) else 0
    prior = sum(amt_of(it) for b in L_be for it in time_items(b))
    new = sum(amt_of(it) for b in P_be for it in time_items(b))
    E = 0
    for tid, t in tcs.items():
        hrs = tc_hours(t)
        ws = _pd(t.get("week_start"))
        if hrs is None:
            continue
        role = roles.get(t.get("assignment"))
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if hrs[i] <= 0 or not day_eligible(t, d):
                continue
            covered = False
            for (of, ot, k) in ranges.get(tid, []):
                if k[0] < nL and of <= d <= ot:
                    covered = True
            if not covered:
                E += hrs[i] * _rate_on(role, d) // 4
    remaining = max(0, NTE - prior)
    if E <= remaining:
        comp = I(new) == I(E)
    else:
        comp = z3.And(I(new) <= I(remaining), I(new) > I(remaining - MAX_QUARTER_HOUR_VALUE))
    inv.append(("all approved billable hours invoiced up to the cap", comp))
    inv.append(("hourly fees within Not-to-Exceed $266,000",
                z3.Or(I(new) == 0, I(prior) + I(new) <= I(NTE))))

    # ---- 8/9. milestone billing ----
    conds = []
    for b in P_be:
        bd = _pd(b.get("date"))
        for it in _dicts(b.get("items")):
            if it.get("category") != "Milestone":
                continue
            m, a = it.get("milestone"), it.get("amount")
            if m not in MS or m not in appr or bd is None or not _isint(a):
                conds.append(F)
                continue
            conds.append(z3.And(z3.BoolVal(appr[m] <= bd), I(a) == I(MS[m])))
    inv.append(("milestone invoiced only after written acceptance, at its amount", _conj(conds)))
    conds = []
    counts = {}
    for b in all_be:
        for it in _dicts(b.get("items")):
            if it.get("category") == "Milestone":
                counts[it.get("milestone")] = counts.get(it.get("milestone"), 0) + 1
    for m, c in counts.items():
        conds.append(I(c) <= 1)
    inv.append(("each milestone invoiced at most once", _conj(conds)))

    # ---- recognition ----
    line_map = {}
    for r in all_rt:
        if r.get("id") is not None and r.get("id") not in line_map:
            line_map[r.get("id")] = r

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def eff_src(r):
        s = src(r)
        if s.get("type") == "reversal":
            o = line_map.get(s.get("reverses"))
            if o is None:
                return {}
            return src(o)
        return s

    def ramt(r):
        a = r.get("amount")
        return a if _isint(a) else 0

    # 10. period
    conds = [z3.BoolVal(r.get("period") == asof_month) for r in P_rt]
    inv.append(("revenue recognised in the posting month", _conj(conds)))
    # 11. allowed sources
    conds = [z3.BoolVal(src(r).get("type") in ALLOWED_RECOGNITION_SOURCES and _isint(r.get("amount")))
             for r in P_rt]
    inv.append(("only milestone, timecard and reversal revenue allowed", _conj(conds)))

    # 12. milestone lines
    conds = []
    for r in P_rt:
        s = src(r)
        if s.get("type") != "milestone":
            continue
        m = s.get("milestone")
        if m not in MS or m not in appr or not _isint(r.get("amount")):
            conds.append(F)
            continue
        conds.append(I(r.get("amount")) == I(MS[m]))
    inv.append(("milestone revenue only on acceptance, at its amount", _conj(conds)))

    # 13. milestone net totals
    conds = []
    net = {}
    for r in all_rt:
        s = eff_src(r)
        if s.get("type") == "milestone":
            net[s.get("milestone")] = net.get(s.get("milestone"), 0) + ramt(r)
    for m in set(list(net.keys()) + list(MS.keys())):
        exp = MS[m] if (m in MS and m in appr) else 0
        conds.append(I(net.get(m, 0)) == I(exp))
    inv.append(("accepted milestones recognised exactly once, others not at all", _conj(conds)))

    # 14. timecard revenue = invoiced time
    conds = []
    be_map = {}
    for b in all_be:
        if b.get("id") not in be_map:
            be_map[b.get("id")] = b
    tnet = {}
    for r in all_rt:
        s = eff_src(r)
        if s.get("type") == "timecard":
            tnet[s.get("billing_event")] = tnet.get(s.get("billing_event"), 0) + ramt(r)
    for r in P_rt:
        s = src(r)
        if s.get("type") == "timecard":
            b = be_map.get(s.get("billing_event"))
            conds.append(z3.BoolVal(b is not None and len(time_items(b)) > 0))
    for bid in set(list(tnet.keys()) + [b.get("id") for b in all_be]):
        b = be_map.get(bid)
        billed = sum(amt_of(it) for it in time_items(b)) if b is not None else 0
        conds.append(I(tnet.get(bid, 0)) == I(billed))
    inv.append(("hourly revenue equals hours invoiced", _conj(conds)))

    # 15. reversals
    conds = []
    rev_count = {}
    for r in all_rt:
        s = src(r)
        if s.get("type") == "reversal":
            rev_count[s.get("reverses")] = rev_count.get(s.get("reverses"), 0) + 1
    for r in P_rt:
        s = src(r)
        if s.get("type") != "reversal":
            continue
        o = line_map.get(s.get("reverses"))
        reason = s.get("reason")
        if o is None or src(o).get("type") == "reversal" or o is r or not _isint(r.get("amount")) \
                or not _isint(o.get("amount")) or not (isinstance(reason, str) and reason.strip()):
            conds.append(F)
            continue
        conds.append(z3.And(I(r.get("amount")) == -I(o.get("amount")),
                            I(rev_count.get(s.get("reverses"), 0)) <= 1))
    inv.append(("reversals explicit, supported and exact", _conj(conds)))

    # 16. transaction price ceiling
    total = sum(ramt(r) for r in all_rt)
    inv.append(("cumulative revenue within transaction price",
                I(total) <= I(_fixed_fee(asof)) + I(NTE)))

    return {"invariants": inv, "unknown": []}
