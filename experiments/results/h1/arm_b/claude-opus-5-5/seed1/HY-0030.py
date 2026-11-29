import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Alder & Finch Consulting / Bellamy Foods,
# Finance Transformation Program SOW dated 2026-01-09, with Change Orders 1-3
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 1, 9)
TERM_START = datetime.date(2026, 2, 2)
TERM_END = datetime.date(2026, 10, 28)
SUPPORT_START = datetime.date(2026, 6, 22)   # hourly support charged from this date
NTE_HOURLY = 26_600_000                      # $266,000 not-to-exceed on hourly fees
CO1_EFF = datetime.date(2026, 4, 23)
CO2_EFF = datetime.date(2026, 7, 31)
CO3_EFF = datetime.date(2026, 9, 16)

# milestone -> (amount in cents, date from which the milestone exists)
MILESTONES = {
    "M1": (5_200_000, AGREEMENT_DATE),
    "M2": (10_400_000, AGREEMENT_DATE),
    "M3": (10_400_000, AGREEMENT_DATE),
    "M4": (3_600_000, CO1_EFF),               # Change Order No. 1
}

# role -> list of (effective date for work performed, rate in cents per hour)
RATES = {
    "Consultant": [(AGREEMENT_DATE, 19000), (CO3_EFF, 21000)],
    "Developer": [(AGREEMENT_DATE, 19000), (CO2_EFF, 20000), (CO3_EFF, 22000)],
    "Project Coordinator": [(AGREEMENT_DATE, 10000), (CO3_EFF, 10500)],
    "Senior Consultant": [(CO3_EFF, 24500)],
}
MAX_QUARTER_VALUE = 24500 // 4  # value of one quarter-hour at the highest rate

I = z3.IntVal
B = z3.BoolVal


def _d(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _rate_for(role, day):
    if not isinstance(role, str) or role not in RATES or day is None:
        return None
    r = None
    for eff, rate in RATES[role]:
        if eff <= day:
            r = rate
    return r


def _all(conds):
    conds = [c for c in conds]
    if not conds:
        return B(True)
    return z3.And(*conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well-formed", B(False))], "unknown": []}


def _check(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    inv = []

    def add(name, conds):
        inv.append((name, _all(conds)))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", B(False))], "unknown": []}
    as_month = _month(as_of)
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]

    post = _dct(action.get("post"))
    raw_pbe = _lst(post.get("billing_events"))
    raw_prt = _lst(post.get("recognition"))
    add("post records well-formed",
        [B(isinstance(x, dict)) for x in raw_pbe + raw_prt]
        + [B(isinstance(post.get("billing_events", []), list)),
           B(isinstance(post.get("recognition", []), list))])
    P_be = [b for b in raw_pbe if isinstance(b, dict)]
    P_rt = [r for r in raw_prt if isinstance(r, dict)]
    L_be = [b for b in _lst(ledger.get("billing_events")) if isinstance(b, dict)]
    L_rt = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    C_be = L_be + P_be
    C_rt = L_rt + P_rt

    if P_be or P_rt:
        add("action posted at month end", [I(as_of.day) == I(last_day)])

    # ---------------- history (facts dated on or before as_of) -------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        if isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a
    tcs = {}
    for t in _lst(history.get("timecards")):
        t = _dct(t)
        tid = t.get("id")
        if not isinstance(tid, str) or tid in tcs:
            continue
        ws = _d(t.get("week_start"))
        hrs = t.get("hours_q")
        if not (isinstance(hrs, list) and len(hrs) == 7 and all(_i(h) is not None and h >= 0 for h in hrs)):
            hrs = None
        asg = assignments.get(t.get("assignment"))
        role = _dct(asg).get("role") if asg else None
        tcs[tid] = {"tc": t, "ws": ws, "hrs": hrs, "role": role,
                    "ok": t.get("status") == "Approved" and t.get("billable") is True
                    and ws is not None and hrs is not None and ws.weekday() == 0}

    def elig_hours(info, day):
        if not info or not info["ok"] or day is None:
            return 0
        idx = (day - info["ws"]).days
        if idx < 0 or idx > 6:
            return 0
        if day < SUPPORT_START or day > TERM_END or day > as_of:
            return 0
        if _rate_for(info["role"], day) is None:
            return 0
        return info["hrs"][idx]

    approvals = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        ad = _d(a.get("actual_date"))
        if m in MILESTONES and ad is not None and ad <= as_of and ad >= MILESTONES[m][1]:
            if m not in approvals or ad < approvals[m]:
                approvals[m] = ad

    # ---------------- billing events -----------------------------------------
    be_ids = [b.get("id") for b in C_be]
    be_by_id = {}
    for b in C_be:
        if isinstance(b.get("id"), str) and b["id"] not in be_by_id:
            be_by_id[b["id"]] = b

    def be_time_sum(b):
        s = 0
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                s += _i(it.get("amount")) or 0
        return s

    def be_has_time(b):
        return any(_dct(it).get("category") == "Timecard" for it in _lst(b.get("items")))

    for bi, b in enumerate(P_be):
        bid = b.get("id")
        bname = bid if isinstance(bid, str) else "post billing event #%d" % bi
        bd = _d(b.get("date"))
        add("%s: unique id" % bname,
            [B(isinstance(bid, str) and bid != ""), I(be_ids.count(bid)) == I(1)])
        add("%s: dated on action date" % bname,
            [B(bd is not None), I(bd.toordinal() if bd else 0) == I(as_of.toordinal())])
        add("%s: items list" % bname, [B(isinstance(b.get("items"), list))])
        for k, it in enumerate(_lst(b.get("items"))):
            nm = "%s item %d" % (bname, k)
            if not isinstance(it, dict):
                add(nm + ": malformed item", [B(False)])
                continue
            cat = it.get("category")
            if cat == "Timecard":
                tid = it.get("timecard")
                info = tcs.get(tid) if isinstance(tid, str) else None
                wf = _d(it.get("work_from"))
                wt = _d(it.get("work_to"))
                hq = _i(it.get("hours_q"))
                rate = _i(it.get("rate"))
                amt = _i(it.get("amount"))
                add(nm + ": approved billable timecard",
                    [B(info is not None), B(bool(info) and info["ok"])])
                if info is None or not info["ok"] or wf is None or wt is None:
                    add(nm + ": valid work range", [B(False)])
                    continue
                ws = info["ws"]
                add(nm + ": work range within timecard week, support phase, term and as_of",
                    [I(wf.toordinal()) >= I(ws.toordinal()),
                     I(wt.toordinal()) <= I((ws + datetime.timedelta(days=6)).toordinal()),
                     I(wf.toordinal()) <= I(wt.toordinal()),
                     I(wf.toordinal()) >= I(SUPPORT_START.toordinal()),
                     I(wt.toordinal()) <= I(TERM_END.toordinal()),
                     I(wt.toordinal()) <= I(as_of.toordinal())])
                days = []
                d = wf
                while d <= wt and len(days) < 8:
                    days.append(d)
                    d += datetime.timedelta(days=1)
                eh = [elig_hours(info, x) for x in days]
                add(nm + ": hours within approved hours for range",
                    [B(hq is not None), I(hq if hq is not None else 0) >= I(0),
                     I(hq if hq is not None else 0) <= z3.Sum([I(h) for h in eh] + [I(0)])])
                rconds = [B(rate is not None)]
                for x in days:
                    idx = (x - ws).days
                    if 0 <= idx <= 6 and info["hrs"][idx] > 0:
                        rr = _rate_for(info["role"], x)
                        if rr is None:
                            rconds.append(B(False))
                        else:
                            rconds.append(I(rate if rate is not None else -1) == I(rr))
                add(nm + ": rate for role on work date", rconds)
                add(nm + ": amount = hours x rate",
                    [B(amt is not None and hq is not None and rate is not None),
                     I(4 * (amt or 0)) == I(hq or 0) * I(rate or 0)])
            elif cat == "Milestone":
                m = it.get("milestone")
                amt = _i(it.get("amount"))
                if not (isinstance(m, str) and m in MILESTONES):
                    add(nm + ": milestone exists in contract", [B(False)])
                    continue
                exp, eff = MILESTONES[m]
                ad = approvals.get(m)
                add(nm + ": milestone %s accepted in writing before billing" % m,
                    [B(ad is not None),
                     I(ad.toordinal() if ad else 10**9) <= I(bd.toordinal() if bd else -1),
                     I(eff.toordinal()) <= I(as_of.toordinal())])
                add(nm + ": milestone %s amount" % m,
                    [B(amt is not None), I(amt if amt is not None else -1) == I(exp)])
            else:
                add(nm + ": category/component not allowed under this contract", [B(False)])

    # ---------------- aggregate billing checks -------------------------------
    for m in MILESTONES:
        cnt = 0
        for b in C_be:
            for it in _lst(b.get("items")):
                it = _dct(it)
                if it.get("category") == "Milestone" and it.get("milestone") == m:
                    cnt += 1
        add("milestone %s billed at most once" % m, [I(cnt) <= I(1)])
        if m in approvals:
            add("accepted milestone %s billed" % m, [I(cnt) >= I(1)])

    time_items = []
    for b in C_be:
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                time_items.append(it)
    total_hourly = sum(_i(it.get("amount")) or 0 for it in time_items)
    add("hourly fees within not-to-exceed",
        [z3.Sum([I(_i(it.get("amount")) or 0) for it in time_items] + [I(0)]) <= I(NTE_HOURLY)])

    dup_conds = []
    for tid, info in tcs.items():
        if info["hrs"] is None or info["ws"] is None:
            continue
        its = [it for it in time_items if it.get("timecard") == tid]
        if not its:
            continue
        for idx in range(7):
            if info["hrs"][idx] <= 0:
                continue
            day = info["ws"] + datetime.timedelta(days=idx)
            cov = 0
            for it in its:
                wf = _d(it.get("work_from"))
                wt = _d(it.get("work_to"))
                if wf and wt and wf <= day <= wt:
                    cov += 1
            dup_conds.append(I(cov) <= I(1))
        dup_conds.append(z3.Sum([I(_i(it.get("hours_q")) or 0) for it in its] + [I(0)])
                         <= I(sum(info["hrs"])))
    add("no timecard hours billed twice", dup_conds)

    elig4 = 0
    for tid, info in tcs.items():
        if not info["ok"]:
            continue
        for idx in range(7):
            day = info["ws"] + datetime.timedelta(days=idx)
            h = elig_hours(info, day)
            if h:
                elig4 += h * _rate_for(info["role"], day)
    billed4 = 4 * total_hourly
    if elig4 <= 4 * NTE_HOURLY:
        add("all approved billable support hours to date invoiced",
            [I(billed4) == I(elig4)])
    else:
        add("approved billable support hours invoiced up to not-to-exceed",
            [I(billed4) >= I(4 * (NTE_HOURLY - MAX_QUARTER_VALUE))])

    # ---------------- recognition --------------------------------------------
    rt_ids = [r.get("id") for r in C_rt]
    rt_by_id = {}
    for r in C_rt:
        if isinstance(r.get("id"), str) and r["id"] not in rt_by_id:
            rt_by_id[r["id"]] = r
    reversed_ids = []
    for r in C_rt:
        s = _dct(r.get("source"))
        if s.get("type") == "reversal":
            reversed_ids.append(s.get("reverses"))

    for ri, r in enumerate(P_rt):
        rid = r.get("id")
        rname = rid if isinstance(rid, str) else "post recognition #%d" % ri
        amt = _i(r.get("amount"))
        src = _dct(r.get("source"))
        st = src.get("type")
        add("%s: unique id" % rname,
            [B(isinstance(rid, str) and rid != ""), I(rt_ids.count(rid)) == I(1)])
        add("%s: period is action month" % rname,
            [B(r.get("period") == as_month), B(amt is not None)])
        if st == "milestone":
            m = src.get("milestone")
            if not (isinstance(m, str) and m in MILESTONES):
                add(rname + ": milestone exists in contract", [B(False)])
                continue
            ad = approvals.get(m)
            add(rname + ": milestone %s accepted before recognition" % m, [B(ad is not None)])
            add(rname + ": milestone %s revenue amount" % m,
                [I(amt if amt is not None else -1) == I(MILESTONES[m][0])])
        elif st == "timecard":
            beid = src.get("billing_event")
            b = be_by_id.get(beid) if isinstance(beid, str) else None
            bd = _d(b.get("date")) if b else None
            add(rname + ": references invoiced time",
                [B(b is not None and be_has_time(b)), B(bd is not None),
                 I(bd.toordinal() if bd else 10**9) <= I(as_of.toordinal())])
        elif st == "reversal":
            orig_id = src.get("reverses")
            orig = rt_by_id.get(orig_id) if isinstance(orig_id, str) and orig_id != rid else None
            oamt = _i(orig.get("amount")) if orig else None
            otype = _dct(orig.get("source")).get("type") if orig else None
            reason = src.get("reason")
            add(rname + ": explicit, supported reversal of an earlier line",
                [B(orig is not None), B(otype != "reversal"), B(oamt is not None),
                 I(amt if amt is not None else 0) == I(-(oamt or 0)) if oamt is not None else B(False),
                 B(isinstance(reason, str) and reason.strip() != ""),
                 I(reversed_ids.count(orig_id)) <= I(1)])
        else:
            add(rname + ": revenue source not allowed under this contract", [B(False)])

    effective = [r for r in C_rt
                 if _dct(r.get("source")).get("type") != "reversal"
                 and r.get("id") not in reversed_ids]

    for m in MILESTONES:
        lines = [r for r in effective
                 if _dct(r.get("source")).get("type") == "milestone"
                 and _dct(r.get("source")).get("milestone") == m]
        add("milestone %s revenue recognised at most once" % m, [I(len(lines)) <= I(1)])
        if m in approvals:
            add("accepted milestone %s revenue recognised" % m, [I(len(lines)) >= I(1)])

    for beid, b in be_by_id.items():
        if not be_has_time(b):
            continue
        lines = [r for r in effective
                 if _dct(r.get("source")).get("type") == "timecard"
                 and _dct(r.get("source")).get("billing_event") == beid]
        add("time revenue for %s equals amount invoiced" % beid,
            [z3.Sum([I(_i(r.get("amount")) or 0) for r in lines] + [I(0)]) == I(be_time_sum(b))])

    fixed_fee = sum(a for a, eff in MILESTONES.values() if eff <= as_of)
    add("cumulative revenue within transaction price",
        [z3.Sum([I(_i(r.get("amount")) or 0) for r in C_rt] + [I(0)])
         <= I(fixed_fee) + I(total_hourly)])

    return {"invariants": inv, "unknown": []}
