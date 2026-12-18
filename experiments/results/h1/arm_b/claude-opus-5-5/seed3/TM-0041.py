import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) "Reporting and Analytics Uplift"
# Alder & Finch Consulting, LLP -> Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)
NTE_CENTS = 45400000  # $454,000 for hourly services

BASE_RATES = {  # cents per hour
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}

# Change Order No. 1: signed 2026-05-04, effective 2026-05-13
CO1_EFFECTIVE = datetime.date(2026, 5, 13)
CO1_ROLE = "Engagement Manager"
CO1_RATE = 31500

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _rate(role, day):
    if day is None or not isinstance(role, str):
        return None
    if day < TERM_START or day > TERM_END:
        return None
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role == CO1_ROLE and day >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def _ieq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _ile(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _d(action.get("as_of"))
    as_of_ok = as_of is not None and as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("action dated at a month end", z3.BoolVal(bool(as_of_ok))))
    as_of_period = as_of.strftime("%Y-%m") if as_of else None

    post = _dict(action.get("post"))
    new_bes = [b for b in _list(post.get("billing_events"))]
    new_recs = [r for r in _list(post.get("recognition"))]
    old_bes = [b for b in _list(ledger.get("billing_events"))]
    old_recs = [r for r in _list(ledger.get("recognition"))]

    # ---------------- history ----------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        if isinstance(t.get("id"), str):
            timecards[t["id"]] = t

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        r = a.get("role")
        return r if isinstance(r, str) else None

    def tc_days(tc):
        """list of (date, hours_q) for the timecard"""
        ws = _d(tc.get("week_start"))
        hrs = _list(tc.get("hours_q"))
        out = []
        if ws is None:
            return out
        for i in range(min(7, len(hrs))):
            h = _i(hrs[i])
            out.append((ws + datetime.timedelta(days=i), h if h is not None else 0))
        return out

    def billable_day(day):
        return (day is not None and TERM_START <= day <= TERM_END
                and as_of is not None and day <= as_of)

    # ---------------- billing items ----------------
    all_items = []  # (be_id, item, is_new, idx)
    be_ids_old = []
    for b in old_bes:
        b = _dict(b)
        be_ids_old.append(b.get("id"))
        for k, it in enumerate(_list(b.get("items"))):
            all_items.append((b.get("id"), _dict(it), False, k))
    be_ids_new = []
    for b in new_bes:
        b = _dict(b)
        be_ids_new.append(b.get("id"))
        for k, it in enumerate(_list(b.get("items"))):
            all_items.append((b.get("id"), _dict(it), True, k))

    be_map = {}
    for b in old_bes + new_bes:
        b = _dict(b)
        if isinstance(b.get("id"), str):
            be_map.setdefault(b["id"], b)

    def item_amount(it):
        a = _i(it.get("amount"))
        return a if a is not None else 0

    def be_time_total(bid):
        return [item_amount(it) for (b, it, _, _) in all_items
                if b == bid and it.get("category") == "Timecard"]

    # new billing event checks
    for b in new_bes:
        b = _dict(b)
        bid = b.get("id")
        nm = str(bid)
        uniq = isinstance(bid, str) and be_ids_old.count(bid) == 0 and be_ids_new.count(bid) == 1
        inv.append((f"billing event {nm} has a unique id", z3.BoolVal(bool(uniq))))
        bd = _d(b.get("date"))
        inv.append((f"billing event {nm} dated on the action month end",
                    z3.BoolVal(bool(bd is not None and as_of is not None and bd == as_of and as_of_ok))))
        if not isinstance(b.get("items"), list):
            inv.append((f"billing event {nm} has an item list", z3.BoolVal(False)))

    # new item checks
    for (bid, it, is_new, k) in all_items:
        if not is_new:
            continue
        nm = f"{bid} item {k}"
        cat = it.get("category")
        if cat not in ALLOWED_ITEM_CATEGORIES:
            inv.append((f"{nm}: only hourly timecard charges are billable under this SOW",
                        z3.BoolVal(False)))
            continue
        tcid = it.get("timecard")
        tc = timecards.get(tcid) if isinstance(tcid, str) else None
        if tc is None:
            inv.append((f"{nm}: timecard exists", z3.BoolVal(False)))
            continue
        inv.append((f"{nm}: timecard {tcid} approved",
                    z3.BoolVal(tc.get("status") == "Approved")))
        inv.append((f"{nm}: timecard {tcid} billable",
                    z3.BoolVal(tc.get("billable") is True)))
        role = tc_role(tc)
        inv.append((f"{nm}: timecard {tcid} has an assignment role", z3.BoolVal(role is not None)))
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        ws = _d(tc.get("week_start"))
        hours = _i(it.get("hours_q"))
        rate = _i(it.get("rate"))
        amount = _i(it.get("amount"))
        range_ok = (wf is not None and wt is not None and ws is not None and as_of is not None
                    and wf <= wt and wf >= ws and wt <= ws + datetime.timedelta(days=6))
        inv.append((f"{nm}: work range within the timecard week", z3.BoolVal(bool(range_ok))))
        if wf is not None and wt is not None:
            inv.append((f"{nm}: work within the Term",
                        z3.And(_ile(TERM_START.toordinal(), wf.toordinal()),
                               _ile(wt.toordinal(), TERM_END.toordinal()))))
            if as_of is not None:
                inv.append((f"{nm}: work performed on or before the invoice date",
                            _ile(wt.toordinal(), as_of.toordinal())))
        r_from = _rate(role, wf)
        r_to = _rate(role, wt)
        inv.append((f"{nm}: contract rate for {role} applies on {it.get('work_from')}",
                    _ieq(rate, r_from)))
        inv.append((f"{nm}: contract rate for {role} applies on {it.get('work_to')}",
                    _ieq(rate, r_to)))
        # hours within worked hours in range
        rng_hours = 0
        if range_ok:
            for (day, h) in tc_days(tc):
                if wf <= day <= wt and billable_day(day):
                    rng_hours += h
        if hours is None:
            inv.append((f"{nm}: hours are an integer", z3.BoolVal(False)))
        else:
            inv.append((f"{nm}: hours positive", z3.IntVal(hours) > z3.IntVal(0)))
            inv.append((f"{nm}: hours not above approved hours worked in range",
                        _ile(hours, rng_hours)))
        if hours is None or rate is None or amount is None:
            inv.append((f"{nm}: amount equals hours times rate", z3.BoolVal(False)))
        else:
            inv.append((f"{nm}: amount equals hours times rate",
                        z3.IntVal(amount) * 4 == z3.IntVal(hours) * z3.IntVal(rate)))
        # no duplicate billing of the same days
        overlap = False
        for (bid2, it2, new2, k2) in all_items:
            if (bid2, k2, new2) == (bid, k, is_new) and it2 is it:
                continue
            if it2.get("category") != "Timecard" or it2.get("timecard") != tcid:
                continue
            f2, t2 = _d(it2.get("work_from")), _d(it2.get("work_to"))
            if wf is None or wt is None or f2 is None or t2 is None:
                continue
            if not (t2 < wf or f2 > wt):
                overlap = True
        inv.append((f"{nm}: days of timecard {tcid} not already invoiced", z3.BoolVal(not overlap)))

    # cumulative per-timecard and NTE
    all_time_amounts = [item_amount(it) for (_, it, _, _) in all_items
                        if it.get("category") == "Timecard"]
    total_billed = sum(all_time_amounts)
    inv.append(("hourly fees within the $454,000 not-to-exceed",
                _sum(all_time_amounts) <= z3.IntVal(NTE_CENTS)))

    def tc_eligible_value(tc):
        role = tc_role(tc)
        v = 0
        ws = _d(tc.get("week_start"))
        if ws is None or as_of is None or ws > as_of:
            return 0
        for (day, h) in tc_days(tc):
            r = _rate(role, day)
            if r is not None and billable_day(day):
                v += h * r // 4
        return v

    def tc_billed(tcid):
        return [item_amount(it) for (_, it, _, _) in all_items
                if it.get("category") == "Timecard" and it.get("timecard") == tcid]

    new_tcids = sorted({it.get("timecard") for (_, it, n, _) in all_items
                        if n and it.get("category") == "Timecard"
                        and isinstance(it.get("timecard"), str)})
    for tcid in new_tcids:
        tc = timecards.get(tcid)
        if tc is None:
            continue
        inv.append((f"timecard {tcid}: billed value not above approved work value",
                    _sum(tc_billed(tcid)) <= z3.IntVal(tc_eligible_value(tc))))

    # omission: all approved billable hours to date invoiced, unless capped by NTE
    if as_of is not None:
        conds = []
        min_q = None
        for tcid in sorted(timecards):
            tc = timecards[tcid]
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            role = tc_role(tc)
            if role is None:
                continue
            elig = tc_eligible_value(tc)
            if elig <= 0:
                continue
            billed = tc_billed(tcid)
            conds.append(_sum(billed) >= z3.IntVal(elig))
            if sum(billed) < elig:
                for (day, h) in tc_days(tc):
                    r = _rate(role, day)
                    if r is not None and h > 0 and billable_day(day):
                        q = r // 4
                        min_q = q if min_q is None else min(min_q, q)
        headroom = z3.IntVal(NTE_CENTS) - _sum(all_time_amounts)
        cap_reached = (headroom < z3.IntVal(min_q)) if min_q is not None else z3.BoolVal(False)
        inv.append(("all approved billable hours to date invoiced (unless NTE reached)",
                    z3.Or(z3.And(conds) if conds else z3.BoolVal(True), cap_reached)))

    # ---------------- recognition ----------------
    all_recs = [_dict(r) for r in old_recs] + [_dict(r) for r in new_recs]
    rec_map = {}
    for r in all_recs:
        if isinstance(r.get("id"), str):
            rec_map.setdefault(r["id"], r)
    old_rec_ids = [_dict(r).get("id") for r in old_recs]
    new_rec_ids = [_dict(r).get("id") for r in new_recs]

    def src(r):
        return _dict(r.get("source"))

    touched = set(x for x in be_ids_new if isinstance(x, str))
    for r in new_recs:
        r = _dict(r)
        rid = r.get("id")
        nm = f"recognition {rid}"
        uniq = isinstance(rid, str) and old_rec_ids.count(rid) == 0 and new_rec_ids.count(rid) == 1
        inv.append((f"{nm}: unique id", z3.BoolVal(bool(uniq))))
        inv.append((f"{nm}: period is the action month",
                    z3.BoolVal(as_of_period is not None and r.get("period") == as_of_period)))
        amt = _i(r.get("amount"))
        s = src(r)
        st = s.get("type")
        if st not in ALLOWED_REC_SOURCES:
            inv.append((f"{nm}: revenue source allowed under this SOW", z3.BoolVal(False)))
            continue
        if st == "timecard":
            beid = s.get("billing_event")
            be = be_map.get(beid) if isinstance(beid, str) else None
            inv.append((f"{nm}: billing event exists", z3.BoolVal(be is not None)))
            if be is not None:
                touched.add(beid)
                bd = _d(be.get("date"))
                inv.append((f"{nm}: recognised in the month invoiced (fees earned when invoiced)",
                            z3.BoolVal(bd is not None and r.get("period") == bd.strftime("%Y-%m"))))
            inv.append((f"{nm}: amount positive",
                        z3.IntVal(amt) > z3.IntVal(0) if amt is not None else z3.BoolVal(False)))
        else:  # reversal
            tid = s.get("reverses")
            tgt = rec_map.get(tid) if isinstance(tid, str) else None
            ok = tgt is not None and src(tgt).get("type") != "reversal" and tid != rid
            inv.append((f"{nm}: reverses an existing revenue line", z3.BoolVal(bool(ok))))
            reason = s.get("reason")
            inv.append((f"{nm}: reversal reason stated",
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            if tgt is not None:
                ta = _i(tgt.get("amount"))
                inv.append((f"{nm}: reversal amount equals negative of reversed line",
                            z3.BoolVal(False) if (amt is None or ta is None)
                            else z3.IntVal(amt) == -z3.IntVal(ta)))
                n_rev = sum(1 for x in all_recs
                            if src(x).get("type") == "reversal" and src(x).get("reverses") == tid)
                inv.append((f"{nm}: line {tid} reversed at most once", _ile(n_rev, 1)))
                if src(tgt).get("type") == "timecard" and isinstance(src(tgt).get("billing_event"), str):
                    touched.add(src(tgt).get("billing_event"))
            else:
                inv.append((f"{nm}: reversal amount valid", z3.BoolVal(False)))

    def rec_amt(r):
        a = _i(r.get("amount"))
        return a if a is not None else 0

    for beid in sorted(touched):
        vals = []
        for r in all_recs:
            s = src(r)
            if s.get("type") == "timecard" and s.get("billing_event") == beid:
                vals.append(rec_amt(r))
            elif s.get("type") == "reversal":
                tgt = rec_map.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
                if tgt is not None and src(tgt).get("type") == "timecard" \
                        and src(tgt).get("billing_event") == beid:
                    vals.append(rec_amt(r))
        inv.append((f"billing event {beid}: revenue recognised equals fees invoiced",
                    _sum(vals) == _sum(be_time_total(beid))))

    inv.append(("cumulative revenue not above fees invoiced",
                _sum([rec_amt(r) for r in all_recs]) <= _sum(all_time_amounts)))
    inv.append(("cumulative revenue within the not-to-exceed",
                _sum([rec_amt(r) for r in all_recs]) <= z3.IntVal(NTE_CENTS)))

    return {"invariants": inv, "unknown": unknown}
