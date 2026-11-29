import z3
import datetime
import calendar

FIXED_FEE_CENTS = 30900000
NTE_CENTS = 31200000
SUPPORT_START = datetime.date(2026, 8, 31)
MILESTONE_AMOUNTS = {"M1": 11250000, "M2": 8450000, "M3": 11200000}
ROLE_RATES = {"Consultant": 16500, "Project Coordinator": 11000}
RECOGNITION_SOURCES = {"milestone", "timecard", "reversal"}
BILLING_CATEGORIES = {"Timecard", "Milestone"}


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y, m = int(s[:4]), int(s[5:])
    except Exception:
        return None
    return (y, m) if 1 <= m <= 12 else None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _lst(x):
    return x if isinstance(x, list) else []


def _month_end(d):
    return datetime.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def _b(x):
    return z3.BoolVal(bool(x))


def _conj(bools):
    bools = list(bools)
    if not bools:
        return z3.BoolVal(True)
    return z3.And(*[z3.BoolVal(bool(b)) for b in bools])


def _zsum(vals):
    total = z3.IntVal(0)
    for v in vals:
        total = total + z3.IntVal(v)
    return total


def check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _date(action.get("as_of"))

    if as_of is None:
        return {"invariants": [("well_formed_action", _b(False))], "unknown": []}
    as_of_period = (as_of.year, as_of.month)

    malformed = False
    bes, rts = [], []
    for src in (ledger, post):
        for b in _lst(src.get("billing_events")):
            if isinstance(b, dict):
                bes.append(b)
            else:
                malformed = True
        for r in _lst(src.get("recognition")):
            if isinstance(r, dict):
                rts.append(r)
            else:
                malformed = True

    # ---- history facts up to as_of ----
    approved = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if isinstance(m, str) and m in MILESTONE_AMOUNTS and d is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            tcs[t["id"]] = t

    roles = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    def _tc_billable(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    def _tc_rate(t):
        a = t.get("assignment")
        role = roles.get(a) if isinstance(a, str) else None
        return ROLE_RATES.get(role) if isinstance(role, str) else None

    def _week(t):
        ws = _date(t.get("week_start"))
        hrs = t.get("hours_q")
        if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        if not all(_int(h) is not None and h >= 0 for h in hrs):
            return None
        return ws, hrs

    # ---- total due: approved billable hours on or after support start, up to as_of ----
    due = 0
    for t in tcs.values():
        rate = _tc_rate(t)
        w = _week(t)
        if rate is None or w is None or not _tc_billable(t):
            continue
        ws, hrs = w
        for i, h in enumerate(hrs):
            d = ws + datetime.timedelta(days=i)
            if h > 0 and SUPPORT_START <= d <= as_of:
                due += h * rate // 4

    def _tc_item(it):
        tid = it.get("timecard")
        if not isinstance(tid, str):
            return False, []
        t = tcs.get(tid)
        if t is None or not _tc_billable(t):
            return False, []
        rate = _tc_rate(t)
        w = _week(t)
        if rate is None or w is None:
            return False, []
        ws, hrs = w
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        if wf is None or wt is None or wf > wt or wf < ws or wt > ws + datetime.timedelta(days=6):
            return False, []
        rate_ok = it.get("rate") == rate
        hq = it.get("hours_q")
        if isinstance(hq, list):
            if not all(_int(h) is not None for h in hq):
                return False, []
            hours = sum(hq)
        else:
            hours = _int(hq)
            if hours is None:
                return False, []
        amt = _int(it.get("amount"))
        exp = 0
        days = []
        for i, h in enumerate(hrs):
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt and d >= SUPPORT_START and d <= as_of and h > 0:
                exp += h
                days.append((tid, d))
        ok = (rate_ok and hours == exp and amt is not None
              and (hours * rate) % 4 == 0 and amt == hours * rate // 4)
        return ok, days

    # ---- billing events ----
    tc_ok = True
    ms_ok = True
    cat_ok = True
    be_bad = False
    tc_amounts = []
    be_tc_amounts = {}
    day_count = {}
    ms_count = {}
    be_ids = []
    be_dates = {}
    for be in bes:
        bid = be.get("id")
        bdate = _date(be.get("date"))
        be_ids.append(bid)
        if bdate is None or bdate > as_of or bdate != _month_end(bdate):
            be_bad = True
        if isinstance(bid, str) and bdate is not None:
            be_dates[bid] = bdate
        for it in _lst(be.get("items")):
            if not isinstance(it, dict):
                malformed = True
                continue
            cat = it.get("category")
            if cat == "Timecard":
                ok, days = _tc_item(it)
                tc_ok = tc_ok and ok
                for k in days:
                    day_count[k] = day_count.get(k, 0) + 1
                amt = _int(it.get("amount"))
                amt = amt if amt is not None else 0
                tc_amounts.append(amt)
                if isinstance(bid, str):
                    be_tc_amounts.setdefault(bid, []).append(amt)
            elif cat == "Milestone":
                m = it.get("milestone")
                amt = _int(it.get("amount"))
                m_str = isinstance(m, str) and m in MILESTONE_AMOUNTS
                ok = (m_str and amt == MILESTONE_AMOUNTS[m] and m in approved)
                ms_ok = ms_ok and ok
                key = m if isinstance(m, str) else None
                ms_count[key] = ms_count.get(key, 0) + 1
            else:
                cat_ok = False

    billed_expr = _zsum(tc_amounts)
    ids_unique = all(isinstance(i, str) for i in be_ids) and len(set(be_ids)) == len(be_ids)
    day_ok = all(v <= 1 for v in day_count.values())
    ms_count_ok = all(v <= 1 for v in ms_count.values())

    # ---- recognition lines ----
    rt_by_id = {}
    for r in rts:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in rt_by_id:
            rt_by_id[rid] = r
    rt_ids = [r.get("id") for r in rts]
    rt_ids_unique = all(isinstance(i, str) for i in rt_ids) and len(set(rt_ids)) == len(rt_ids)

    def _src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def _key(r):
        s = _src(r)
        typ = s.get("type")
        if typ == "milestone":
            m = s.get("milestone")
            return ("M", m) if isinstance(m, str) and m in MILESTONE_AMOUNTS else None
        if typ == "timecard":
            b = s.get("billing_event")
            return ("B", b) if isinstance(b, str) else None
        return None

    def _target(r):
        rv = _src(r).get("reverses")
        return rt_by_id.get(rv) if isinstance(rv, str) else None

    src_ok = True
    timing_ok = True
    rev_ok = True
    contrib = []          # (key, amount) attributed to revenue keys
    all_amounts = []
    rev_count = {}
    nonrev_count = {}

    for r in rts:
        amt = _int(r.get("amount"))
        typ = _src(r).get("type")
        per = _period(r.get("period"))
        if typ not in RECOGNITION_SOURCES or amt is None:
            src_ok = False
            continue
        all_amounts.append(amt)
        if typ == "reversal":
            rv = _src(r).get("reverses")
            if isinstance(rv, str):
                rev_count[rv] = rev_count.get(rv, 0) + 1
            tgt = _target(r)
            reason = _src(r).get("reason")
            tgt_typ = _src(tgt).get("type") if tgt is not None else None
            tgt_amt = _int(tgt.get("amount")) if tgt is not None else None
            key = _key(tgt) if tgt is not None else None
            valid = (tgt is not None and tgt_typ in {"milestone", "timecard"}
                     and tgt_amt is not None and tgt_amt == -amt
                     and isinstance(reason, str) and reason.strip() != ""
                     and per == as_of_period
                     and tgt.get("id") != r.get("id") and key is not None)
            rev_ok = rev_ok and valid
            if key is not None:
                contrib.append((key, amt))
            continue
        # non-reversal recognition
        key = _key(r)
        if key is None or amt <= 0:
            src_ok = False
            continue
        contrib.append((key, amt))
        nonrev_count[key] = nonrev_count.get(key, 0) + 1
        if key[0] == "M":
            m = key[1]
            if m not in approved:
                timing_ok = False
            else:
                ap = approved[m]
                timing_ok = timing_ok and per == (ap.year, ap.month)
        else:
            b = key[1]
            bd = be_dates.get(b)
            if bd is None:
                timing_ok = False
            else:
                timing_ok = timing_ok and per == (bd.year, bd.month)
        if per is None or per > as_of_period:
            timing_ok = False

    rev_ok = rev_ok and all(v <= 1 for v in rev_count.values())
    rt_amount_expr = _zsum(all_amounts)

    def _net(key):
        return _zsum([a for k, a in contrib if k == key])

    inv = []
    inv.append(("well_formed_entries", _b(not malformed)))
    inv.append(("billing_categories_allowed", _b(cat_ok)))
    inv.append(("billing_event_dates_and_ids", _b((not be_bad) and ids_unique)))
    inv.append(("timecard_items_match_contract", _b(tc_ok)))
    inv.append(("milestone_billing_matches_acceptance", _b(ms_ok and ms_count_ok)))
    inv.append(("no_duplicate_hour_billing", _b(day_ok)))
    inv.append(("hourly_billing_within_nte", billed_expr <= z3.IntVal(NTE_CENTS)))
    inv.append(("approved_hours_invoiced_up_to_nte",
                billed_expr == z3.IntVal(min(NTE_CENTS, due))))
    inv.append(("recognition_sources_allowed", _b(src_ok)))
    inv.append(("recognition_periods_and_links", _b(timing_ok and rt_ids_unique)))
    inv.append(("reversals_explicit_and_supported", _b(rev_ok)))

    ms_terms = []
    for m, amt in MILESTONE_AMOUNTS.items():
        expected = amt if m in approved else 0
        count_ok = nonrev_count.get(("M", m), 0) == (1 if m in approved else 0)
        ms_terms.append(_net(("M", m)) == z3.IntVal(expected))
        ms_terms.append(_b(count_ok))
    inv.append(("milestone_revenue_on_acceptance", z3.And(*ms_terms)))

    bids = set(be_tc_amounts.keys())
    for k, _ in contrib:
        if k[0] == "B":
            bids.add(k[1])
    tc_terms = []
    for bid in sorted(bids, key=lambda x: str(x)):
        expected = _zsum(be_tc_amounts.get(bid, []))
        actual = _net(("B", bid))
        tc_terms.append(actual == expected)
    inv.append(("timecard_revenue_matches_invoices", _conj(tc_terms)))

    inv.append(("revenue_within_transaction_price",
                z3.And(rt_amount_expr <= z3.IntVal(FIXED_FEE_CENTS + NTE_CENTS),
                       rt_amount_expr >= z3.IntVal(0))))

    return {"invariants": inv, "unknown": []}
