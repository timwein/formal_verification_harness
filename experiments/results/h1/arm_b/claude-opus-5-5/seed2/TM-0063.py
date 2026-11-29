import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) Integration Platform Build-out
# Northlake Consulting Group, LLC -> Marlowe & Tate Retail Group, Inc.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)

BASE_RATES = {                      # cents per hour
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}
# Change Order No. 1, effective 2027-01-16: Senior Consultant $220/h
CO1_EFFECTIVE = datetime.date(2027, 1, 16)
CO1_ROLE = "Senior Consultant"
CO1_RATE = 22000

NTE_CENTS = 83200000                # $832,000 hourly-fee not-to-exceed

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _pd(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _rate_on(role, day):
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role == CO1_ROLE and day is not None and day >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def _in_term(day):
    return TERM_START <= day <= TERM_END


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    invs = []

    def add(name, cond):
        if isinstance(cond, z3.BoolRef):
            invs.append((name, cond))
        else:
            invs.append((name, z3.BoolVal(bool(cond))))

    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("as_of is a valid date", F)
        return {"invariants": invs, "unknown": []}
    month_end = calendar.monthrange(as_of.year, as_of.month)[1]
    add("posting at month end", z3.IntVal(as_of.day) == z3.IntVal(month_end))
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---------------- history facts (dated on or before as_of) -------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    tcs = {}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        ws = _pd(tc.get("week_start"))
        if ws is None or ws > as_of or not isinstance(tc.get("id"), str):
            continue
        tcs[tc["id"]] = tc

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        return a.get("role")

    def tc_day_hours(tc, day):
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            return None
        i = (day - ws).days
        if i < 0 or i > 6 or i >= len(hrs):
            return None
        return _int(hrs[i])

    # ---------------- ledger + post billing events --------------------------
    ledger_bes = [_dict(b) for b in _list(ledger.get("billing_events"))]
    post_bes = [_dict(b) for b in _list(post.get("billing_events"))]
    all_bes = ledger_bes + post_bes
    ledger_be_ids = set(b.get("id") for b in ledger_bes)
    be_by_id = {}
    for b in all_bes:
        if isinstance(b.get("id"), str) and b["id"] not in be_by_id:
            be_by_id[b["id"]] = b

    def item_days(it):
        wf = _pd(it.get("work_from"))
        wt = _pd(it.get("work_to"))
        if wf is None or wt is None or wt < wf or (wt - wf).days > 6:
            return None
        return [wf + datetime.timedelta(days=k) for k in range((wt - wf).days + 1)]

    # billed (timecard, day) counts across everything
    billed_count = {}
    total_terms = []
    for b in all_bes:
        for it in _list(b.get("items")):
            it = _dict(it)
            if it.get("category") != "Timecard":
                continue
            amt = _int(it.get("amount"))
            if amt is not None:
                total_terms.append(z3.IntVal(amt))
            days = item_days(it)
            if days is None:
                continue
            for d in days:
                key = (it.get("timecard"), d)
                billed_count[key] = billed_count.get(key, 0) + 1

    cumulative = z3.Sum(total_terms) if total_terms else z3.IntVal(0)
    add("NTE $832,000 on hourly fees", cumulative <= z3.IntVal(NTE_CENTS))

    seen_post_ids = set()
    for bi, b in enumerate(post_bes):
        bid = b.get("id")
        tag = str(bid) if bid is not None else "#%d" % bi
        add("billing event %s has id" % tag, isinstance(bid, str))
        add("billing event %s not duplicate" % tag,
            isinstance(bid, str) and bid not in ledger_be_ids and bid not in seen_post_ids)
        seen_post_ids.add(bid)
        bdate = _pd(b.get("date"))
        add("billing event %s dated as_of month end" % tag, bdate is not None and bdate == as_of)
        items = _list(b.get("items"))
        add("billing event %s has items" % tag, len(items) > 0)
        for ii, it in enumerate(items):
            it = _dict(it)
            itag = "%s item %d" % (tag, ii)
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                add("%s category allowed (%s)" % (itag, cat), F)
                continue
            tcid = it.get("timecard")
            tc = tcs.get(tcid)
            if tc is None:
                add("%s timecard exists" % itag, F)
                continue
            add("%s timecard approved" % itag, tc.get("status") == "Approved")
            add("%s timecard billable" % itag, tc.get("billable") is True)
            role = tc_role(tc)
            add("%s assignment exists" % itag, role is not None)
            days = item_days(it)
            ws = _pd(tc.get("week_start"))
            if days is None or ws is None:
                add("%s work range valid" % itag, F)
                continue
            add("%s work range within timecard week" % itag,
                days[0] >= ws and days[-1] <= ws + datetime.timedelta(days=6))
            add("%s work not after invoice date" % itag, days[-1] <= as_of)
            add("%s work within Term" % itag, all(_in_term(d) for d in days))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            amt = _int(it.get("amount"))
            if hq is None or rate is None or amt is None:
                add("%s numeric fields valid" % itag, F)
                continue
            day_hours = [tc_day_hours(tc, d) for d in days]
            if any(h is None for h in day_hours):
                add("%s hours match timecard" % itag, F)
            else:
                add("%s hours match timecard" % itag,
                    z3.IntVal(hq) == z3.Sum([z3.IntVal(h) for h in day_hours] + [z3.IntVal(0)]))
            rate_conds = []
            for d in days:
                r = _rate_on(role, d) if role is not None else None
                if r is None:
                    rate_conds.append(F)
                else:
                    rate_conds.append(z3.IntVal(rate) == z3.IntVal(r))
            add("%s rate per role and date" % itag, z3.And(rate_conds) if rate_conds else F)
            add("%s amount = hours x rate" % itag,
                z3.IntVal(amt) * z3.IntVal(4) == z3.IntVal(hq) * z3.IntVal(rate))
            add("%s positive amount" % itag, z3.And(z3.IntVal(amt) > 0, z3.IntVal(hq) > 0))
            add("%s hours not already invoiced" % itag,
                z3.And([z3.IntVal(billed_count.get((tcid, d), 0)) == z3.IntVal(1) for d in days]))

    # ---------------- completeness: approved billable hours invoiced --------
    omission_conds = []
    for tcid, tc in tcs.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = tc_role(tc)
        ws = _pd(tc.get("week_start"))
        if role is None or ws is None:
            continue
        for k in range(7):
            d = ws + datetime.timedelta(days=k)
            if d > as_of or not _in_term(d):
                continue
            h = tc_day_hours(tc, d)
            if h is None or h <= 0:
                continue
            r = _rate_on(role, d)
            if r is None:
                continue
            if billed_count.get((tcid, d), 0) == 0:
                # unbilled is acceptable only if billing it would breach the NTE
                omission_conds.append(
                    cumulative * z3.IntVal(4) + z3.IntVal(h) * z3.IntVal(r) > z3.IntVal(NTE_CENTS * 4))
    add("approved billable hours invoiced (subject to NTE)",
        z3.And(omission_conds) if omission_conds else T)

    # ---------------- recognition --------------------------------------------
    ledger_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_rec = ledger_rec + post_rec
    ledger_rec_ids = set(r.get("id") for r in ledger_rec)
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r

    reversal_counts = {}
    for r in all_rec:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal":
            t = s.get("reverses")
            reversal_counts[t] = reversal_counts.get(t, 0) + 1

    referenced_events = set(b.get("id") for b in post_bes if isinstance(b.get("id"), str))
    seen_rec = set()
    for ri, r in enumerate(post_rec):
        rid = r.get("id")
        tag = "recognition %s" % (rid if rid is not None else "#%d" % ri)
        add("%s has id" % tag, isinstance(rid, str))
        add("%s not duplicate" % tag,
            isinstance(rid, str) and rid not in ledger_rec_ids and rid not in seen_rec)
        seen_rec.add(rid)
        add("%s period is as_of month" % tag, r.get("period") == as_of_period)
        amt = _int(r.get("amount"))
        s = _dict(r.get("source"))
        st = s.get("type")
        if st not in ALLOWED_REC_SOURCES:
            add("%s source type allowed (%s)" % (tag, st), F)
            continue
        if amt is None:
            add("%s amount valid" % tag, F)
            continue
        if st == "timecard":
            beid = s.get("billing_event")
            be = be_by_id.get(beid)
            add("%s billing event exists" % tag, be is not None)
            add("%s positive" % tag, z3.IntVal(amt) > 0)
            if be is not None:
                bd = _pd(be.get("date"))
                add("%s recognised in invoice month" % tag,
                    bd is not None and r.get("period") == "%04d-%02d" % (bd.year, bd.month))
                referenced_events.add(beid)
        else:  # reversal
            target = rec_by_id.get(s.get("reverses"))
            add("%s reverses existing line" % tag, target is not None and target is not r)
            reason = s.get("reason")
            add("%s has reason" % tag, isinstance(reason, str) and reason.strip() != "")
            if target is not None:
                ts = _dict(target.get("source"))
                tamt = _int(target.get("amount"))
                add("%s target not a reversal" % tag, ts.get("type") != "reversal")
                add("%s amount negates target" % tag,
                    tamt is not None and z3.IntVal(amt) == z3.IntVal(-tamt) if tamt is not None else F)
                add("%s target reversed once" % tag,
                    z3.IntVal(reversal_counts.get(s.get("reverses"), 0)) <= z3.IntVal(1))
                if ts.get("type") == "timecard" and isinstance(ts.get("billing_event"), str):
                    referenced_events.add(ts.get("billing_event"))

    # net recognition per billing event equals timecard fees invoiced (earned when invoiced)
    for beid in sorted(e for e in referenced_events if isinstance(e, str)):
        be = be_by_id.get(beid)
        if be is None:
            continue
        billed = []
        for it in _list(be.get("items")):
            it = _dict(it)
            if it.get("category") == "Timecard":
                a = _int(it.get("amount"))
                if a is not None:
                    billed.append(z3.IntVal(a))
        line_ids = set()
        rec_terms = []
        for r in all_rec:
            s = _dict(r.get("source"))
            if s.get("type") == "timecard" and s.get("billing_event") == beid:
                a = _int(r.get("amount"))
                if a is not None:
                    rec_terms.append(z3.IntVal(a))
                line_ids.add(r.get("id"))
        for r in all_rec:
            s = _dict(r.get("source"))
            if s.get("type") == "reversal" and s.get("reverses") in line_ids:
                a = _int(r.get("amount"))
                if a is not None:
                    rec_terms.append(z3.IntVal(a))
        add("revenue for %s equals amount invoiced" % beid,
            z3.Sum(rec_terms + [z3.IntVal(0)]) == z3.Sum(billed + [z3.IntVal(0)]))

    # cumulative revenue cannot exceed cumulative invoiced fees (transaction price earned)
    all_rec_amts = [z3.IntVal(_int(r.get("amount"))) for r in all_rec if _int(r.get("amount")) is not None]
    add("cumulative revenue <= cumulative invoiced",
        z3.Sum(all_rec_amts + [z3.IntVal(0)]) <= cumulative)

    return {"invariants": invs, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well-formed", z3.BoolVal(False))], "unknown": []}
