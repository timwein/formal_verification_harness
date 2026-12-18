import z3
import datetime
import calendar

# Rates in integer cents per hour (whole-dollar rates x 100), per the SOW rate table.
ROLE_RATE_CENTS = {
    "Senior Consultant": 20500,
    "Developer": 19500,
    "Business Analyst": 15000,
    "QA Analyst": 13000,
    "Project Coordinator": 13000,
}
# Not-to-exceed amount for hourly Services: $1,102,000 in cents.
NTE_CENTS = 110200000
# Term: May 18, 2026 to February 9, 2027.
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)
# No Change Order appears in the record, so the base SOW terms apply throughout.
CATEGORY_ALLOWED = "Timecard"
REC_TYPES_ALLOWED = {"timecard", "reversal"}
BILLABLE_STATUS = "Approved"


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _month(d):
    return d.strftime("%Y-%m") if d is not None else None


def _zsum(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(int(v)) for v in vals])


def _all(conds):
    items = [z3.BoolVal(c) if isinstance(c, bool) else c for c in conds]
    if not items:
        return z3.BoolVal(True)
    return z3.And(*items)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _pd(action.get("as_of"))
    malformed = [False]

    def rows(container, key):
        v = container.get(key)
        if v is None:
            return []
        if not isinstance(v, list):
            malformed[0] = True
            return []
        out = []
        for x in v:
            if isinstance(x, dict):
                out.append(x)
            else:
                malformed[0] = True
        return out

    l_ev = rows(ledger, "billing_events")
    p_ev = rows(post, "billing_events")
    l_rc = rows(ledger, "recognition")
    p_rc = rows(post, "recognition")
    events = [(e, False) for e in l_ev] + [(e, True) for e in p_ev]
    recs = [(r, False) for r in l_rc] + [(r, True) for r in p_rc]

    # ---- history: timecards and roles ----
    tcs = {}
    for t in rows(history, "timecards"):
        if isinstance(t.get("id"), str):
            tcs[t["id"]] = t
    roles = {}
    for a in rows(history, "assignments"):
        if isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    def tc_info(tid):
        if not isinstance(tid, str) or tid not in tcs:
            return None
        t = tcs[tid]
        ws = _pd(t.get("week_start"))
        hq = t.get("hours_q")
        if ws is None or not isinstance(hq, list) or len(hq) != 7:
            return None
        if not all(_isint(h) and h >= 0 for h in hq):
            return None
        days = {ws + datetime.timedelta(days=i): hq[i] for i in range(7)}
        a = t.get("assignment")
        role = roles.get(a) if isinstance(a, str) else None
        rate = ROLE_RATE_CENTS.get(role) if isinstance(role, str) else None
        elig = t.get("status") == BILLABLE_STATUS and t.get("billable") is True
        return {"elig": elig, "rate": rate, "days": days, "ws": ws}

    # ---- billing event ids and items ----
    ev_by_id = {}
    ids = []
    for e, isp in events:
        eid = e.get("id")
        ids.append(eid)
        if isinstance(eid, str):
            ev_by_id.setdefault(eid, (e, isp))
        else:
            malformed[0] = True

    item_rows = []
    non_tc = False
    for e, isp in events:
        d = _pd(e.get("date"))
        items = e.get("items", [])
        if not isinstance(items, list):
            malformed[0] = True
            items = []
        for it in items:
            if not isinstance(it, dict):
                malformed[0] = True
                continue
            if it.get("category") != CATEGORY_ALLOWED:
                non_tc = True
                continue
            item_rows.append((e.get("id"), isp, d, it))

    # Days already covered by ledger billing.
    ledger_cov = set()
    for eid, isp, d, it in item_rows:
        if isp:
            continue
        tid = it.get("timecard")
        info = tc_info(tid)
        wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
        if info is None or wf is None or wt is None:
            continue
        for dd, h in info["days"].items():
            if wf <= dd <= wt and h > 0:
                ledger_cov.add((tid, dd))

    # Eligible, uncovered, billable-to-date hours, in cents.
    uncovered = {}
    if as_of is not None:
        for tid in tcs:
            info = tc_info(tid)
            if info is None or not info["elig"] or info["rate"] is None:
                continue
            for dd, h in info["days"].items():
                if h > 0 and TERM_START <= dd <= TERM_END and dd <= as_of and (tid, dd) not in ledger_cov:
                    uncovered[(tid, dd)] = h * info["rate"] // 4
    U = sum(uncovered.values())

    # ---- item checks ----
    cnt = {}
    checks_known, checks_rate, checks_amt, checks_hours = [], [], [], []
    checks_window, checks_post_elig = [], []
    billed_all, billed_post, billed_ledger = [], [], []
    ev_sum = {}
    for eid, isp, d, it in item_rows:
        tid = it.get("timecard")
        amt = it.get("amount")
        amt_int = _isint(amt)
        if amt_int:
            billed_all.append(amt)
            (billed_post if isp else billed_ledger).append(amt)
            if isinstance(eid, str):
                ev_sum[eid] = ev_sum.get(eid, 0) + amt
        info = tc_info(tid)
        wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
        known = info is not None and wf is not None and wt is not None and d is not None and wf <= wt
        checks_known.append(known)
        if not known:
            checks_rate.append(False)
            checks_amt.append(False)
            checks_hours.append(False)
            checks_window.append(False)
            if isp:
                checks_post_elig.append(False)
            continue
        rate = info["rate"]
        days = info["days"]
        ws = info["ws"]
        sel = {dd: h for dd, h in days.items() if wf <= dd <= wt}
        tot = sum(sel.values())
        checks_rate.append(rate is not None and it.get("rate") == rate)
        checks_amt.append(rate is not None and amt_int and amt * 4 == tot * rate)
        hq = it.get("hours_q")
        if _isint(hq):
            hok = hq == tot
        elif isinstance(hq, list) and len(hq) == 7 and all(_isint(x) for x in hq):
            hok = True
            for i in range(7):
                day = ws + datetime.timedelta(days=i)
                exp = days[day] if wf <= day <= wt else 0
                if hq[i] != exp:
                    hok = False
        else:
            hok = False
        checks_hours.append(hok)
        checks_window.append(TERM_START <= wf and wt <= TERM_END and wt <= d)
        for dd, h in sel.items():
            if h > 0:
                cnt[(tid, dd)] = cnt.get((tid, dd), 0) + 1
        if isp:
            checks_post_elig.append(
                info["elig"] and all((tid, dd) in uncovered for dd, h in sel.items() if h > 0)
            )

    checks_once = all(v <= 1 for v in cnt.values())

    # ---- recognition checks ----
    rec_by_id = {}
    for r, isp in recs:
        rid = r.get("id")
        if isinstance(rid, str):
            rec_by_id.setdefault(rid, (r, isp))
    net = {}
    rec_amts = []
    checks_rsrc, checks_refs, checks_period, checks_rev, checks_rint = [], [], [], [], []
    rev_targets = []
    for r, isp in recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        amt = r.get("amount")
        rint = _isint(amt)
        checks_rint.append(rint)
        if rint:
            rec_amts.append(amt)
        allowed = isinstance(typ, str) and typ in REC_TYPES_ALLOWED
        checks_rsrc.append(allowed)
        post_period_ok = (not isp) or (as_of is not None and r.get("period") == _month(as_of))
        if isinstance(typ, str) and typ == "timecard":
            beid = src.get("billing_event")
            e_ok = isinstance(beid, str) and beid in ev_by_id
            checks_refs.append(e_ok)
            if e_ok:
                ed = _pd(ev_by_id[beid][0].get("date"))
                checks_period.append(ed is not None and r.get("period") == _month(ed) and post_period_ok)
                if rint:
                    net[beid] = net.get(beid, 0) + amt
            else:
                checks_period.append(False)
        elif isinstance(typ, str) and typ == "reversal":
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = src.get("reason")
            if isinstance(tgt_id, str):
                rev_targets.append(tgt_id)
            ok = False
            if tgt is not None and tgt[0] is not r:
                tsrc = tgt[0].get("source") if isinstance(tgt[0].get("source"), dict) else {}
                ok = (
                    tsrc.get("type") == "timecard"
                    and _isint(tgt[0].get("amount"))
                    and rint
                    and amt == -tgt[0]["amount"]
                    and isinstance(reason, str)
                    and reason.strip() != ""
                )
            checks_rev.append(ok)
            checks_period.append(post_period_ok)
            if ok:
                tb = tsrc.get("billing_event")
                if isinstance(tb, str) and rint:
                    net[tb] = net.get(tb, 0) + amt
        else:
            checks_refs.append(False)

    rev_once = all(rev_targets.count(t) <= 1 for t in set(rev_targets))

    rec_match = []
    for eid in ev_by_id:
        rec_match.append(z3.IntVal(net.get(eid, 0)) == z3.IntVal(ev_sum.get(eid, 0)))

    # ---- invariants ----
    inv = []
    inv.append(("entries_well_formed", z3.BoolVal(not malformed[0])))
    inv.append(("as_of_is_month_end", z3.BoolVal(_month_end(as_of))))
    inv.append((
        "ledger_billing_dated_month_end",
        _all([_month_end(_pd(e.get("date"))) for e in l_ev]),
    ))
    inv.append((
        "post_billing_dated_as_of_month_end",
        _all([as_of is not None and _pd(e.get("date")) == as_of and _month_end(as_of) for e in p_ev]),
    ))
    all_ids = ids + [r.get("id") for r, _ in recs]
    inv.append((
        "unique_identifiers",
        z3.BoolVal(all(isinstance(x, str) for x in all_ids) and len(set(all_ids)) == len(all_ids)),
    ))
    inv.append(("billing_items_timecard_only", z3.BoolVal(not non_tc)))
    inv.append(("timecard_known_and_work_window_valid", _all(checks_known)))
    inv.append(("item_rate_is_role_rate", _all(checks_rate)))
    inv.append(("item_amount_is_hours_times_rate", _all(checks_amt)))
    inv.append(("item_hours_match_timecard_days", _all(checks_hours)))
    inv.append(("work_in_term_and_invoiced_on_or_after_work", _all(checks_window)))
    inv.append(("no_day_billed_twice", z3.BoolVal(checks_once)))
    inv.append(("post_work_is_approved_billable_uncovered", _all(checks_post_elig)))

    T = _zsum(billed_post)
    Uz = z3.IntVal(U)
    Rz = z3.IntVal(NTE_CENTS - sum(billed_ledger))
    inv.append((
        "post_billing_equals_uncovered_hours_within_cap",
        z3.Or(z3.And(Uz <= Rz, T == Uz), z3.And(Uz > Rz, T <= Rz)),
    ))
    inv.append(("cumulative_billing_within_nte", _zsum(billed_all) <= z3.IntVal(NTE_CENTS)))

    inv.append(("recognition_sources_allowed", _all(checks_rsrc)))
    inv.append(("recognition_references_billing_event", _all(checks_refs)))
    inv.append(("recognition_period_is_billing_month", _all(checks_period)))
    inv.append(("reversals_explicit_and_match_timecard_line", _all(checks_rev + [z3.BoolVal(rev_once)])))
    inv.append(("recognition_amounts_are_integers", _all(checks_rint)))
    inv.append(("recognition_equals_billing_per_event", _all(rec_match)))
    inv.append((
        "recognition_within_billing_and_nte",
        z3.And(_zsum(rec_amts) <= _zsum(billed_all), _zsum(rec_amts) <= z3.IntVal(NTE_CENTS)),
    ))

    return {"invariants": inv, "unknown": []}
