import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration (T&M SOW + Change Order 1)
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 11, 24)
TERM_END = datetime.date(2026, 6, 29)

NTE_CENTS = 54_300_000  # $543,000 cap on hourly fees (no change order raises it)

CO1_EFFECTIVE = datetime.date(2026, 1, 7)

BASE_RATES = {  # cents per hour
    "Engagement Manager": 28000,
    "Senior Consultant": 24000,
    "Project Coordinator": 10000,
}
CO1_RATES = {  # work performed on or after 2026-01-07
    "Engagement Manager": 29500,
    "Project Coordinator": 11000,
}

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}


def _rate_for(role, d):
    if role not in BASE_RATES or d is None:
        return None
    if d >= CO1_EFFECTIVE and role in CO1_RATES:
        return CO1_RATES[role]
    return BASE_RATES[role]


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10]) if len(s) == 10 else None
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    invs = {}
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        invs.setdefault(name, []).append(cond)

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _pd(action.get("as_of"))
    add("valid_as_of_date", as_of is not None)
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)
    add("posting_at_month_end",
        as_of.day == calendar.monthrange(as_of.year, as_of.month)[1])

    # ---------------- history ----------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        if isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in _lst(history.get("timecards")):
        t = _dct(t)
        if isinstance(t.get("id"), str):
            timecards[t["id"]] = t

    def tc_info(tc_id):
        """returns (week_start, hours list, role) or None"""
        t = timecards.get(tc_id)
        if t is None:
            return None
        ws = _pd(t.get("week_start"))
        hrs = t.get("hours_q")
        if ws is None or ws > as_of or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        hrs2 = []
        for h in hrs:
            hi = _int(h)
            hrs2.append(hi if hi is not None and hi > 0 else 0)
        a = assignments.get(t.get("assignment"))
        role = _dct(a).get("role") if a is not None else None
        return ws, hrs2, role

    def tc_billable(tc_id):
        t = timecards.get(tc_id)
        return t is not None and t.get("status") == "Approved" and t.get("billable") is True

    def hours_in_range(info, wf, wt):
        ws, hrs, _ = info
        tot = 0
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt:
                tot += hrs[i]
        return tot

    # Determination on the "completion of work in progress" judgment (latest on/before as_of)
    det = None
    for dd in _lst(history.get("determinations")):
        dd = _dct(dd)
        ddate = _pd(dd.get("date"))
        if ddate is None or ddate > as_of:
            continue
        if det is None or ddate >= det[0]:
            det = (ddate, dd)

    # ---------------- billing events ----------------
    ledger_bes = [_dct(b) for b in _lst(ledger.get("billing_events"))]
    post_bes = [_dct(b) for b in _lst(post.get("billing_events"))]
    all_bes = [(b, False) for b in ledger_bes] + [(b, True) for b in post_bes]

    be_ids = [b.get("id") for b, _ in all_bes]
    add("unique_billing_event_ids",
        all(isinstance(i, str) and i for i in be_ids) and len(set(be_ids)) == len(be_ids))

    be_total = {}       # billing event id -> sum of timecard item amounts
    tc_items = {}       # timecard id -> list of (wf, wt, hq)
    prev_billed = 0
    post_billed = 0

    for b, is_new in all_bes:
        bid = b.get("id")
        items = _lst(b.get("items"))
        tot = 0
        if is_new:
            add("invoice_dated_at_month_end", _pd(b.get("date")) == as_of)
            add("invoice_has_items", len(items) > 0)
        for it in items:
            it = _dct(it)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if is_new:
                add("allowed_item_category", cat in ALLOWED_ITEM_CATEGORIES)
            if cat != "Timecard":
                if amt is not None:
                    if is_new:
                        post_billed += amt
                    else:
                        prev_billed += amt
                continue
            tcid = it.get("timecard")
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            hq = _int(it.get("hours_q"))
            rate = _int(it.get("rate"))
            if amt is not None:
                tot += amt
                if is_new:
                    post_billed += amt
                else:
                    prev_billed += amt
            if wf is not None and wt is not None and hq is not None:
                tc_items.setdefault(tcid, []).append((wf, wt, hq))
            if not is_new:
                continue
            info = tc_info(tcid)
            ok_fields = (info is not None and wf is not None and wt is not None
                         and hq is not None and rate is not None and amt is not None)
            add("timecard_item_well_formed", ok_fields)
            if not ok_fields:
                continue
            ws, hrs, role = info
            add("timecard_approved_and_billable", tc_billable(tcid))
            add("role_has_contract_rate", role in BASE_RATES)
            add("work_range_valid", wf <= wt)
            add("work_range_within_timecard_week",
                ws <= wf and wt <= ws + datetime.timedelta(days=6))
            add("work_within_term", TERM_START <= wf and wt <= TERM_END)
            add("work_not_after_invoice_date", wt <= as_of)
            rng = hours_in_range(info, wf, wt)
            add("item_hours_positive", z3.IntVal(hq) > 0)
            add("item_hours_not_above_timecard",
                z3.IntVal(hq) <= z3.IntVal(rng))
            day_rates = set()
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                if wf <= d <= wt and hrs[i] > 0:
                    day_rates.add(_rate_for(role, d))
            add("rate_matches_role_and_work_date",
                len(day_rates) == 1 and None not in day_rates
                and z3.IntVal(rate) == z3.IntVal(next(iter(day_rates)) if len(day_rates) == 1 and None not in day_rates else -1))
            add("amount_equals_hours_times_rate",
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            add("amount_positive", z3.IntVal(amt) > 0)
        be_total[bid] = tot

    # Duplicate billing of the same time
    for tcid, lst in tc_items.items():
        info = tc_info(tcid)
        if info is None:
            continue
        ws, hrs, _ = info
        add("no_duplicate_timecard_billing",
            z3.Sum([z3.IntVal(x[2]) for x in lst] + [z3.IntVal(0)]) <= z3.IntVal(sum(hrs)))
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a, b2 = lst[i], lst[j]
                if a[0] <= b2[1] and b2[0] <= a[1]:
                    uni = hours_in_range(info, min(a[0], b2[0]), max(a[1], b2[1]))
                    add("no_duplicate_timecard_billing",
                        z3.IntVal(a[2]) + z3.IntVal(b2[2]) <= z3.IntVal(uni))

    # ---------------- Not-to-exceed ----------------
    new_total = prev_billed + post_billed
    cap = NTE_CENTS
    cap_known = True
    if new_total > NTE_CENTS and post_billed > 0:
        if det is None:
            cap_known = False
            unknown.append("Invoicing above the $543,000 NTE requires Client agreement on a "
                           "reasonable work-in-progress overage; no determination recorded")
        else:
            dd = det[1]
            damt = _int(dd.get("amount"))
            if dd.get("granted") is True:
                if damt is None or damt < 0:
                    cap_known = False
                    unknown.append("WIP overage granted but no agreed amount recorded")
                else:
                    cap = NTE_CENTS + damt
    elif det is not None and det[1].get("granted") is True:
        damt = _int(det[1].get("amount"))
        if damt is not None and damt > 0:
            cap = NTE_CENTS + damt

    if cap_known:
        add("cumulative_billing_within_not_to_exceed",
            z3.IntVal(prev_billed) + z3.IntVal(post_billed) <= z3.IntVal(cap))

    # ---------------- Omission: all approved billable hours invoiced ----------------
    if cap_known:
        total_unbilled = 0
        min_rate = None
        for tcid in timecards:
            if not tc_billable(tcid):
                continue
            info = tc_info(tcid)
            if info is None:
                continue
            ws, hrs, role = info
            if role not in BASE_RATES:
                continue
            elig = 0
            rates = []
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                if TERM_START <= d <= TERM_END and d <= as_of and hrs[i] > 0:
                    elig += hrs[i]
                    rates.append(_rate_for(role, d))
            billed = sum(x[2] for x in tc_items.get(tcid, []))
            unb = elig - billed
            if unb > 0:
                total_unbilled += unb
                r = min(rates) if rates else None
                if r is not None and (min_rate is None or r < min_rate):
                    min_rate = r
        headroom = cap - new_total
        if total_unbilled > 0 and min_rate is not None:
            add("all_approved_billable_hours_invoiced",
                z3.Or(z3.IntVal(total_unbilled) == 0,
                      z3.IntVal(headroom) * 4 < z3.IntVal(min_rate)))
        else:
            add("all_approved_billable_hours_invoiced", z3.IntVal(total_unbilled) == 0)

    # ---------------- Recognition ----------------
    ledger_rl = [_dct(r) for r in _lst(ledger.get("recognition"))]
    post_rl = [_dct(r) for r in _lst(post.get("recognition"))]
    all_rl = [(r, False) for r in ledger_rl] + [(r, True) for r in post_rl]
    rl_ids = [r.get("id") for r, _ in all_rl]
    add("unique_recognition_ids",
        all(isinstance(i, str) and i for i in rl_ids) and len(set(rl_ids)) == len(rl_ids))
    by_id = {}
    for r, _ in all_rl:
        if isinstance(r.get("id"), str):
            by_id[r["id"]] = r

    reversed_count = {}
    for r, is_new in all_rl:
        src = _dct(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        if is_new:
            add("recognition_amount_integer", amt is not None)
            add("recognition_in_current_period", r.get("period") == as_of_period)
            add("allowed_recognition_source", st in ALLOWED_RECOGNITION_SOURCES)
            if st == "timecard":
                add("recognition_references_known_invoice", src.get("billing_event") in be_total)
                add("recognition_amount_positive", amt is not None and amt > 0)
        if st == "reversal":
            tgt = src.get("reverses")
            reversed_count[tgt] = reversed_count.get(tgt, 0) + 1
            if is_new:
                t = by_id.get(tgt)
                ok = (t is not None and t is not r
                      and _dct(t.get("source")).get("type") != "reversal")
                add("reversal_targets_existing_line", ok)
                tamt = _int(t.get("amount")) if t is not None else None
                add("reversal_negates_original",
                    ok and amt is not None and tamt is not None
                    and z3.IntVal(amt) == -z3.IntVal(tamt))
                rs = src.get("reason")
                add("reversal_has_reason", isinstance(rs, str) and rs.strip() != "")
    add("line_reversed_at_most_once", all(c <= 1 for c in reversed_count.values()))

    # Revenue earned when invoiced: net recognition per invoice equals its time fees
    rev_by_be = {bid: [] for bid in be_total}
    for r, _ in all_rl:
        src = _dct(r.get("source"))
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        if src.get("type") == "timecard":
            bid = src.get("billing_event")
            if bid in rev_by_be:
                rev_by_be[bid].append(amt)
        elif src.get("type") == "reversal":
            t = by_id.get(src.get("reverses"))
            if t is not None:
                tsrc = _dct(t.get("source"))
                if tsrc.get("type") == "timecard" and tsrc.get("billing_event") in rev_by_be:
                    rev_by_be[tsrc.get("billing_event")].append(amt)
    for bid, amts in rev_by_be.items():
        add("revenue_equals_invoiced_fees",
            z3.Sum([z3.IntVal(a) for a in amts] + [z3.IntVal(0)]) == z3.IntVal(be_total[bid]))

    total_rev = [z3.IntVal(_int(r.get("amount"))) for r, _ in all_rl if _int(r.get("amount")) is not None]
    if cap_known:
        add("cumulative_revenue_within_transaction_price",
            z3.Sum(total_rev + [z3.IntVal(0)]) <= z3.IntVal(cap))

    out = []
    for name, terms in invs.items():
        out.append((name, z3.And(terms) if len(terms) > 1 else terms[0]))
    return {"invariants": out, "unknown": unknown}
