import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration (T&M)
# Halcyon Wharf Partners, LLC  /  Orchard Valley Health System
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)
NTE_CENTS = 75100000  # $751,000; never raised by any Change Order

BASE_RATES = {
    "Solution Architect": 28500,
    "Senior Consultant": 24000,
    "Developer": 17000,
    "QA Analyst": 14000,
    "Project Coordinator": 11500,
}
CO1_EFFECTIVE = datetime.date(2026, 3, 15)
CO1_RATES = {"Senior Consultant": 25500, "Developer": 19000, "QA Analyst": 15000}
CO2_EFFECTIVE = datetime.date(2026, 5, 16)
CO2_RATES = {"Developer": 21000, "QA Analyst": 15500}

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_TYPES = {"timecard", "reversal"}


def _rate_for(role, d):
    if not isinstance(role, str) or role not in BASE_RATES or d is None:
        return None
    r = BASE_RATES[role]
    if d >= CO1_EFFECTIVE and role in CO1_RATES:
        r = CO1_RATES[role]
    if d >= CO2_EFFECTIVE and role in CO2_RATES:
        r = CO2_RATES[role]
    return r


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _B(c):
    return z3.BoolVal(bool(c))


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(lst)


def _month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _lst(x):
    return list(x) if isinstance(x, (list, tuple)) else []


def _check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _pd(action.get("as_of"))
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    post_bes = _lst(post.get("billing_events"))
    post_rec = _lst(post.get("recognition"))
    led_bes = _lst(ledger.get("billing_events"))
    led_rec = _lst(ledger.get("recognition"))

    inv = {k: [] for k in [
        "well_formed_action", "allowed_item_category", "billing_date_is_month_end_as_of",
        "timecard_approved_billable", "work_dates_valid", "rate_matches_role_and_date",
        "amount_equals_hours_times_rate", "hours_match_timecard", "no_double_billing",
        "not_to_exceed", "all_approved_hours_invoiced", "unique_ids",
        "recognition_type_allowed", "recognition_period", "recognition_equals_billing",
        "reversal_valid"]}

    inv["well_formed_action"].append(_B(as_of is not None))
    if as_of is None:
        return {"invariants": [(k, _conj(v)) for k, v in inv.items()], "unknown": []}
    as_of_month = as_of.strftime("%Y-%m")

    # ---- history (only facts dated on or before as_of) ----
    assignments = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a
    timecards = {}
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict) or not isinstance(tc.get("id"), str):
            continue
        ws = _pd(tc.get("week_start"))
        if ws is None or ws > as_of or tc["id"] in timecards:
            continue
        timecards[tc["id"]] = tc

    def tc_days(tc):
        ws = _pd(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list) or len(hq) != 7:
            return None
        out = {}
        for i in range(7):
            h = hq[i]
            out[ws + datetime.timedelta(days=i)] = h if _isint(h) and h >= 0 else 0
        return out

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if isinstance(a, dict) else None

    # ---- combined billing ----
    all_bes = [(be, False) for be in led_bes] + [(be, True) for be in post_bes]
    be_ids = []
    be_by_id = {}
    be_total = {}
    billed_total = 0
    coverage = {}  # (tc_id, date) -> [is_post,...]
    for be, is_post in all_bes:
        if not isinstance(be, dict):
            if is_post:
                inv["allowed_item_category"].append(_B(False))
            continue
        bid = be.get("id")
        be_ids.append(bid)
        if bid not in be_by_id:
            be_by_id[bid] = be
        tot = 0
        for it in _lst(be.get("items")):
            if not isinstance(it, dict) or it.get("category") not in ALLOWED_ITEM_CATEGORIES:
                continue
            amt = it.get("amount")
            if _isint(amt):
                tot += amt
                billed_total += amt
            tc = timecards.get(it.get("timecard"))
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            if tc is not None and wf and wt:
                days = tc_days(tc)
                if days:
                    for d in days:
                        if wf <= d <= wt:
                            coverage.setdefault((tc["id"], d), []).append(is_post)
        be_total[bid] = be_total.get(bid, 0) + tot

    inv["not_to_exceed"].append(z3.IntVal(billed_total) <= z3.IntVal(NTE_CENTS))
    inv["unique_ids"].append(z3.IntVal(len(be_ids)) == z3.IntVal(len(set(map(str, be_ids)))))

    # ---- post billing events: item-level checks ----
    for be in post_bes:
        if not isinstance(be, dict):
            continue
        inv["unique_ids"].append(_B(isinstance(be.get("id"), str) and be.get("id")))
        bd = _pd(be.get("date"))
        inv["billing_date_is_month_end_as_of"].append(_B(bd is not None and bd == as_of and _month_end(bd)))
        if not isinstance(be.get("items"), list):
            inv["allowed_item_category"].append(_B(False))
        for it in _lst(be.get("items")):
            if not isinstance(it, dict):
                inv["allowed_item_category"].append(_B(False))
                continue
            cat_ok = it.get("category") in ALLOWED_ITEM_CATEGORIES
            inv["allowed_item_category"].append(_B(cat_ok))
            if not cat_ok:
                continue
            tc = timecards.get(it.get("timecard"))
            role = tc_role(tc) if tc else None
            inv["timecard_approved_billable"].append(_B(
                tc is not None and tc.get("status") == "Approved" and tc.get("billable") is True
                and role in BASE_RATES))
            days = tc_days(tc) if tc else None
            wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
            if days is None or wf is None or wt is None:
                inv["work_dates_valid"].append(_B(False))
                continue
            ws = min(days)
            we = max(days)
            inv["work_dates_valid"].append(_B(ws <= wf <= wt <= we))
            hours_days = [d for d in days if wf <= d <= wt and days[d] > 0]
            for d in hours_days:
                inv["work_dates_valid"].append(_B(TERM_START <= d <= TERM_END and d <= as_of))
            range_sum = sum(days[d] for d in days if wf <= d <= wt)
            h = it.get("hours_q")
            rate = it.get("rate")
            amt = it.get("amount")
            if not (_isint(h) and _isint(rate) and _isint(amt)):
                inv["amount_equals_hours_times_rate"].append(_B(False))
                continue
            inv["amount_equals_hours_times_rate"].append(z3.And(
                z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(rate),
                z3.IntVal(h) > 0, z3.IntVal(amt) > 0))
            for d in hours_days:
                exp = _rate_for(role, d)
                if exp is None:
                    inv["rate_matches_role_and_date"].append(_B(False))
                else:
                    inv["rate_matches_role_and_date"].append(z3.IntVal(rate) == z3.IntVal(exp))
            inv["hours_match_timecard"].append(z3.Or(
                z3.IntVal(h) == z3.IntVal(range_sum),
                z3.And(z3.IntVal(h) < z3.IntVal(range_sum),
                       z3.IntVal(billed_total) == z3.IntVal(NTE_CENTS))))

    # ---- double billing ----
    for key, lst in coverage.items():
        if any(lst):
            inv["no_double_billing"].append(z3.IntVal(len(lst)) <= z3.IntVal(1))

    # ---- omission: every approved billable hour to date is invoiced ----
    for tid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = tc_role(tc)
        days = tc_days(tc)
        if days is None or role not in BASE_RATES:
            continue
        for d, hq in days.items():
            if hq <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                continue
            covered = (tid, d) in coverage
            cost = hq * _rate_for(role, d) // 4
            inv["all_approved_hours_invoiced"].append(z3.Or(
                _B(covered),
                z3.IntVal(billed_total) + z3.IntVal(cost) > z3.IntVal(NTE_CENTS)))

    # ---- recognition ----
    all_rec = [(r, False) for r in led_rec] + [(r, True) for r in post_rec]
    rec_ids = []
    rec_by_id = {}
    for r, _ in all_rec:
        if isinstance(r, dict):
            rec_ids.append(r.get("id"))
            if r.get("id") not in rec_by_id:
                rec_by_id[r.get("id")] = r
    inv["unique_ids"].append(z3.IntVal(len(rec_ids)) == z3.IntVal(len(set(map(str, rec_ids)))))

    reversal_counts = {}
    for r, _ in all_rec:
        if isinstance(r, dict) and isinstance(r.get("source"), dict) and r["source"].get("type") == "reversal":
            k = r["source"].get("reverses")
            reversal_counts[str(k)] = reversal_counts.get(str(k), 0) + 1

    def rec_be(r):
        s = r.get("source") if isinstance(r.get("source"), dict) else {}
        if s.get("type") == "timecard":
            return s.get("billing_event")
        if s.get("type") == "reversal":
            o = rec_by_id.get(s.get("reverses"))
            if isinstance(o, dict) and isinstance(o.get("source"), dict) and o["source"].get("type") == "timecard":
                return o["source"].get("billing_event")
        return None

    for r in post_rec:
        if not isinstance(r, dict):
            inv["recognition_type_allowed"].append(_B(False))
            continue
        inv["unique_ids"].append(_B(isinstance(r.get("id"), str) and r.get("id")))
        s = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = s.get("type")
        inv["recognition_type_allowed"].append(_B(t in ALLOWED_RECOGNITION_TYPES))
        inv["recognition_period"].append(_B(r.get("period") == as_of_month))
        amt = r.get("amount")
        if not _isint(amt):
            inv["recognition_equals_billing"].append(_B(False))
            continue
        if t == "timecard":
            be = be_by_id.get(s.get("billing_event"))
            bd = _pd(be.get("date")) if isinstance(be, dict) else None
            inv["recognition_equals_billing"].append(_B(be is not None))
            inv["recognition_period"].append(_B(bd is not None and r.get("period") == bd.strftime("%Y-%m")))
            inv["recognition_equals_billing"].append(z3.IntVal(amt) > z3.IntVal(0))
        elif t == "reversal":
            o = rec_by_id.get(s.get("reverses"))
            ok = (isinstance(o, dict) and o is not r and _isint(o.get("amount"))
                  and isinstance(o.get("source"), dict) and o["source"].get("type") != "reversal"
                  and isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
            inv["reversal_valid"].append(_B(ok))
            if ok:
                inv["reversal_valid"].append(z3.IntVal(amt) == z3.IntVal(-o["amount"]))
            inv["reversal_valid"].append(
                z3.IntVal(reversal_counts.get(str(s.get("reverses")), 0)) <= z3.IntVal(1))

    # net recognition per billing event equals its billed time
    net = {}
    for r, _ in all_rec:
        if not isinstance(r, dict) or not _isint(r.get("amount")):
            continue
        b = rec_be(r)
        if b is not None:
            net[str(b)] = net.get(str(b), 0) + r["amount"]
    seen = set()
    for bid, tot in be_total.items():
        if str(bid) in seen:
            continue
        seen.add(str(bid))
        inv["recognition_equals_billing"].append(
            z3.IntVal(net.get(str(bid), 0)) == z3.IntVal(tot))
    for b in net:
        if b not in seen:
            inv["recognition_equals_billing"].append(z3.IntVal(net[b]) == z3.IntVal(0))

    return {"invariants": [(k, _conj(v)) for k, v in inv.items()], "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}
