import z3
import datetime
import calendar

# ---- Contract constants (Statement of Work, Case Management Replacement Program) ----
RATE_BY_ROLE = {"Consultant": 16500, "Project Coordinator": 11000}   # cents per hour
MILESTONE_AMOUNT = {"M1": 11250000, "M2": 8450000, "M3": 11200000}  # cents
FIXED_FEE = 30900000                                                # cents
HOURLY_CAP = 31200000                                               # not-to-exceed, cents
TERM_START = datetime.date(2026, 4, 20)
TERM_END = datetime.date(2027, 1, 1)
SUPPORT_START = datetime.date(2026, 8, 31)
BILLING_CATEGORIES = ("Timecard", "Milestone")
RECOG_SOURCES = ("milestone", "timecard", "reversal")


# ---- helpers (never raise) ----
def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _date(s):
    if isinstance(s, str):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None
    return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _key(x):
    return x if isinstance(x, str) else None


def _month(s):
    if isinstance(s, str) and len(s) == 7 and s[4] == "-":
        try:
            y, m = int(s[:4]), int(s[5:])
            if 1 <= m <= 12:
                return (y, m)
        except Exception:
            return None
    return None


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _valid7(hv):
    return (isinstance(hv, list) and len(hv) == 7
            and all(_int(x) is not None and x >= 0 for x in hv))


def _total_hours(hq):
    if _int(hq) is not None:
        return hq
    if isinstance(hq, list) and hq and all(_int(x) is not None for x in hq):
        return sum(hq)
    return None


def _B(c):
    return z3.BoolVal(bool(c))


def _EQ(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _SUMX(vals):
    return z3.Sum([z3.IntVal(int(v)) for v in vals] + [z3.IntVal(0)])


def _LE_SUM(vals, cap):
    return _SUMX(vals) <= z3.IntVal(cap)


def _GE_SUM(vals, lo):
    return _SUMX(vals) >= z3.IntVal(lo)


def check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _date(action.get("as_of"))

    checks = []
    unknown = []

    def add(name, exprs):
        checks.append((name, z3.And(exprs) if exprs else z3.BoolVal(True)))

    add("as_of is a month end", [_B(_is_month_end(as_of))])

    # ---- structure ----
    malformed = False
    events = []
    for e, new in ([(e, False) for e in _list(ledger.get("billing_events"))]
                   + [(e, True) for e in _list(post.get("billing_events"))]):
        if (not isinstance(e, dict) or not isinstance(e.get("items", []), list)
                or any(not isinstance(i, dict) for i in _list(e.get("items")))):
            malformed = True
            continue
        events.append((e, new))
    lines = []
    for l, new in ([(l, False) for l in _list(ledger.get("recognition"))]
                   + [(l, True) for l in _list(post.get("recognition"))]):
        if not isinstance(l, dict) or not isinstance(l.get("source"), dict):
            malformed = True
            continue
        lines.append((l, new))
    add("entries are well formed", [_B(not malformed)])

    # ---- history lookups ----
    approved = {}
    for a in _list(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = _key(a.get("milestone"))
        d = _date(a.get("actual_date"))
        if m is not None and d is not None and as_of is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    tcs = {}
    for t in _list(history.get("timecards")):
        if isinstance(t, dict) and _key(t.get("id")) is not None:
            tcs.setdefault(t["id"], t)
    assigns = {}
    for a in _list(history.get("assignments")):
        if isinstance(a, dict) and _key(a.get("id")) is not None:
            assigns.setdefault(a["id"], a)

    def role_of(tc):
        if not tc:
            return None
        a = assigns.get(_key(tc.get("assignment")))
        r = a.get("role") if isinstance(a, dict) else None
        return r if isinstance(r, str) else None

    def eligible(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and role_of(tc) in RATE_BY_ROLE)

    def day_in_scope(d, tc):
        return (d is not None and as_of is not None
                and TERM_START <= d <= TERM_END and SUPPORT_START <= d
                and d <= as_of and eligible(tc))

    def scope_hours(tc, wf, wt):
        if tc is None or wf is None or wt is None:
            return None, None
        ws = _date(tc.get("week_start"))
        hv = tc.get("hours_q")
        if ws is None or not _valid7(hv):
            return None, None
        total = 0
        days = set()
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt and day_in_scope(d, tc) and hv[i] > 0:
                total += hv[i]
                days.add(d)
        return total, days

    # ---- billing events ----
    ev_by_id = {}
    for e, _ in events:
        ev_by_id.setdefault(repr(e.get("id")), e)
    ids = [repr(e.get("id")) for e, _ in events]
    add("billing event ids unique", [_B(len(ids) == len(set(ids)))])

    ev_conds = []
    for e, new in events:
        d = _date(e.get("date"))
        ev_conds.append(_B(_is_month_end(d)))
        ev_conds.append(_B(d is not None and as_of is not None and d <= as_of))
        if new:
            ev_conds.append(_B(d is not None and d == as_of))
    add("billing events dated at month end, not after as_of, new ones on as_of", ev_conds)

    # ---- billing items ----
    cat_conds = []
    ms_conds = []
    ms_count = {}
    tc_conds = []
    ov_conds = []
    tc_billed = {}
    tc_amounts = []
    for e, new in events:
        ed = _date(e.get("date"))
        for it in _list(e.get("items")):
            cat = it.get("category")
            cat_conds.append(_B(cat in BILLING_CATEGORIES))
            if cat == "Milestone":
                m = _key(it.get("milestone"))
                amt = _int(it.get("amount"))
                exp = MILESTONE_AMOUNT.get(m) if m is not None else None
                ap = approved.get(m) if m is not None else None
                ms_count[repr(it.get("milestone"))] = ms_count.get(repr(it.get("milestone")), 0) + 1
                ms_conds += [
                    _B(exp is not None),
                    _EQ(amt, exp),
                    _B(ap is not None and ed is not None and ap <= ed),
                ]
            elif cat == "Timecard":
                tcid = _key(it.get("timecard"))
                tc = tcs.get(tcid) if tcid is not None else None
                wf = _date(it.get("work_from"))
                wt = _date(it.get("work_to"))
                total = _total_hours(it.get("hours_q"))
                rate = _int(it.get("rate"))
                amt = _int(it.get("amount"))
                role = role_of(tc)
                exp_rate = RATE_BY_ROLE.get(role) if role is not None else None
                E, days = scope_hours(tc, wf, wt)
                tc_conds += [
                    _B(tc is not None),
                    _EQ(rate, exp_rate),
                    _B(wf is not None and wt is not None and wf <= wt
                       and ed is not None and wt <= ed),
                    _B(tc is not None and eligible(tc)),
                    _EQ(total, E),
                    _EQ(None if amt is None else amt * 4,
                        None if (total is None or rate is None) else total * rate),
                ]
                prev = tc_billed.get(tcid, set())
                ov_conds.append(_B(not (days and (days & prev))))
                if days:
                    tc_billed.setdefault(tcid, set()).update(days)
                tc_amounts.append(amt if amt is not None else 0)
    add("billing categories supported", cat_conds)
    add("milestone billing matches contract amount and prior written acceptance",
        ms_conds)
    add("milestone billed once", [_B(c <= 1) for c in ms_count.values()])
    add("timecard billing matches approved billable hours in scope, role rate and amount",
        tc_conds)
    add("timecard hours billed once", ov_conds)
    add("hourly billing within not-to-exceed amount",
        [_LE_SUM(tc_amounts, HOURLY_CAP)])

    # ---- recognition ----
    line_ids = [repr(l.get("id")) for l, _ in lines]
    add("recognition line ids unique", [_B(len(line_ids) == len(set(line_ids)))])
    lid_map = {}
    for l, _ in lines:
        lid_map.setdefault(repr(l.get("id")), l)
    reversed_ids = set()
    for l, _ in lines:
        if l["source"].get("type") == "reversal":
            reversed_ids.add(repr(l["source"].get("reverses")))

    src_conds = []
    rec_conds = []
    rev_conds = []
    pos_conds = []
    ms_rec = {}
    tc_rec = {}
    rev_count = {}
    net_ms = []
    net_tc = []
    all_amounts = []
    for l, new in lines:
        src = l["source"]
        typ = src.get("type")
        amt = _int(l.get("amount"))
        per = _month(l.get("period"))
        src_conds.append(_B(typ in RECOG_SOURCES))
        cat = None
        if typ == "milestone":
            m = _key(src.get("milestone"))
            exp = MILESTONE_AMOUNT.get(m) if m is not None else None
            ap = approved.get(m) if m is not None else None
            rec_conds += [
                _B(exp is not None),
                _EQ(amt, exp),
                _B(ap is not None and per is not None and per == (ap.year, ap.month)),
            ]
            if repr(l.get("id")) not in reversed_ids:
                ms_rec[repr(src.get("milestone"))] = ms_rec.get(repr(src.get("milestone")), 0) + 1
            cat = "milestone"
        elif typ == "timecard":
            eid = _key(src.get("billing_event"))
            ev = ev_by_id.get(repr(eid)) if eid is not None else None
            evd = _date(ev.get("date")) if ev else None
            tsum = None
            if ev is not None:
                tsum = sum((_int(i.get("amount")) or 0)
                           for i in _list(ev.get("items")) if i.get("category") == "Timecard")
            rec_conds += [
                _B(ev is not None),
                _B(evd is not None and per is not None and per == (evd.year, evd.month)),
                _EQ(amt, tsum),
            ]
            if repr(l.get("id")) not in reversed_ids:
                tc_rec[repr(src.get("billing_event"))] = tc_rec.get(repr(src.get("billing_event")), 0) + 1
            cat = "timecard"
        elif typ == "reversal":
            tgt = lid_map.get(repr(src.get("reverses")))
            reason = src.get("reason")
            tamt = _int(tgt.get("amount")) if tgt is not None else None
            tsrc = tgt.get("source") if tgt is not None else None
            ttyp = tsrc.get("type") if isinstance(tsrc, dict) else None
            rev_conds += [
                _B(tgt is not None and tgt is not l),
                _B(ttyp in RECOG_SOURCES and ttyp != "reversal"),
                _EQ(amt, None if tamt is None else -tamt),
                _B(isinstance(reason, str) and reason.strip() != ""),
                _B(per is not None and as_of is not None and per == (as_of.year, as_of.month)),
            ]
            k = repr(src.get("reverses"))
            rev_count[k] = rev_count.get(k, 0) + 1
            cat = ttyp if ttyp in ("milestone", "timecard") else None
        else:
            cat = None
        if typ != "reversal":
            pos_conds.append(_B(amt is not None and amt > 0))
        all_amounts.append(amt if amt is not None else 0)
        if amt is not None:
            if cat == "milestone":
                net_ms.append(amt)
            elif cat == "timecard":
                net_tc.append(amt)

    add("recognition sources supported", src_conds)
    add("recognition amounts, periods and support match milestones and billing events",
        rec_conds)
    add("reversals explicit, exact, supported and within the as_of month", rev_conds)
    add("reversal of a line at most once", [_B(c <= 1) for c in rev_count.values()])
    add("revenue lines have positive amounts", pos_conds)
    add("each milestone recognised once", [_B(c <= 1) for c in ms_rec.values()])
    add("each billing event recognised once", [_B(c <= 1) for c in tc_rec.values()])
    add("cumulative recognition within transaction price",
        [_LE_SUM(all_amounts, FIXED_FEE + HOURLY_CAP)])
    add("milestone revenue within fixed fee", [_LE_SUM(net_ms, FIXED_FEE),
                                               _GE_SUM(net_ms, 0)])
    add("hourly revenue within not-to-exceed amount", [_LE_SUM(net_tc, HOURLY_CAP),
                                                       _GE_SUM(net_tc, 0)])

    # ---- judgments with no recorded effect in the contract ----
    touched = set()
    for e, new in events:
        if new:
            for it in _list(e.get("items")):
                if it.get("category") == "Milestone" and isinstance(it.get("milestone"), str):
                    touched.add(it["milestone"])
    for l, new in lines:
        if new and l["source"].get("type") == "milestone" and isinstance(l["source"].get("milestone"), str):
            touched.add(l["source"]["milestone"])
    for dt in _list(history.get("determinations")):
        if not isinstance(dt, dict):
            continue
        j = dt.get("judgment")
        dd = _date(dt.get("date"))
        if dt.get("granted") is True and dd is not None and as_of is not None and dd <= as_of:
            for c in _list(history.get("claims")):
                if not isinstance(c, dict) or c.get("judgment") != j:
                    continue
                cd = _date(c.get("claimed_date"))
                m = c.get("milestone")
                if cd is None or as_of is None or cd > as_of:
                    continue
                if isinstance(m, str) and m not in approved and m in touched:
                    unknown.append(
                        "Judgment %s was granted on a claim for %s but the statement of work "
                        "does not contain the judgment clause and no written acceptance exists; "
                        "whether the determination makes %s payable is not settled."
                        % (str(j), m, m))

    return {"invariants": checks, "unknown": unknown}
