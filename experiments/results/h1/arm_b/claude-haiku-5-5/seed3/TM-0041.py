import z3
import datetime
import calendar
from collections import Counter

# ---- Contract figures -------------------------------------------------------
NTE_CENTS = 45400000                      # $454,000 not-to-exceed (hourly fees)
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)

ROLE_RATES = {                            # cents per hour
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}
# Change Order No. 1: Engagement Manager rate, effective 2026-05-13 (signed 2026-05-04)
EM_ROLE = "Engagement Manager"
EM_RATE = 31500
EM_EFFECTIVE = datetime.date(2026, 5, 13)

# Largest single-quarter-hour charge, used as rounding tolerance at the cap
MAX_QUARTER_CHARGE = 31500 // 4

ALLOWED_BILLING_CATEGORY = "Timecard"
ALLOWED_RECOG_SOURCES = {"timecard", "reversal"}


# ---- Helpers ----------------------------------------------------------------
def _lst(x):
    return x if isinstance(x, list) else []


def _date(s):
    if isinstance(s, str):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None
    return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _hours_total(h):
    if isinstance(h, bool):
        return None
    if isinstance(h, int):
        return h
    if isinstance(h, list) and all(isinstance(v, int) and not isinstance(v, bool) for v in h):
        return sum(h)
    return None


def _hours7(h):
    if isinstance(h, list) and len(h) == 7 and all(isinstance(v, int) and not isinstance(v, bool) for v in h):
        return h
    return None


def _rate_for(role, d):
    """Contract rate in cents/hour for a role on a work date, or None if no rate applies."""
    if role == EM_ROLE:
        if d is not None and d >= EM_EFFECTIVE:
            return EM_RATE
        return None
    return ROLE_RATES.get(role)


def _and(exprs):
    if not exprs:
        return z3.BoolVal(True)
    if len(exprs) == 1:
        return exprs[0]
    return z3.And(*exprs)


def _sum_int(values):
    total = z3.IntVal(0)
    for v in values:
        total = total + z3.IntVal(v)
    return total


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _date(action.get("as_of"))

    # Reference data from history (only facts dated on or before as_of are used)
    tcs = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and t.get("id") is not None:
            tcs[t.get("id")] = t
    asgs = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and a.get("id") is not None:
            asgs[a.get("id")] = a

    led_events = [e if isinstance(e, dict) else {} for e in _lst(ledger.get("billing_events"))]
    post_events = [e if isinstance(e, dict) else {} for e in _lst(post.get("billing_events"))]
    led_lines = [l if isinstance(l, dict) else {} for l in _lst(ledger.get("recognition"))]
    post_lines = [l if isinstance(l, dict) else {} for l in _lst(post.get("recognition"))]

    all_events = led_events + post_events
    all_lines = led_lines + post_lines
    post_line_ids = set(id(l) for l in post_lines)

    invariants = []
    unknown = []

    if as_of is None:
        invariants.append(("as_of_is_valid_date", z3.BoolVal(False)))
        return {"invariants": invariants, "unknown": ["as_of missing or invalid"]}

    month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    as_of_month = as_of.strftime("%Y-%m")

    # 1. Billing events are invoiced on the last day of the month being closed (as_of)
    date_exprs = [z3.BoolVal(month_end)]
    for ev in post_events:
        date_exprs.append(z3.BoolVal(_date(ev.get("date")) == as_of))
    invariants.append(("billing_event_dated_at_month_end_of_as_of", _and(date_exprs)))

    # 2. Billing event ids unique
    ids = [e.get("id") for e in all_events if e.get("id") is not None]
    dup_ids = sum(1 for v in Counter(ids).values() if v > 1)
    invariants.append(("billing_event_ids_unique", z3.IntVal(dup_ids) == z3.IntVal(0)))

    # 3. Only Timecard items are allowed by this contract
    cat_exprs = []
    for ev in all_events:
        for it in _lst(ev.get("items")):
            cat = it.get("category") if isinstance(it, dict) else None
            cat_exprs.append(z3.BoolVal(cat == ALLOWED_BILLING_CATEGORY))
    invariants.append(("billing_items_are_timecards_only", _and(cat_exprs)))

    # Timecard item list (all events)
    timecard_items = []
    for ev in all_events:
        for it in _lst(ev.get("items")):
            if isinstance(it, dict) and it.get("category") == ALLOWED_BILLING_CATEGORY:
                timecard_items.append(it)

    # 4. Each timecard item matches approved, billable, in-term, already-worked time at the contract rate
    def item_expr(item):
        tc = tcs.get(item.get("timecard"))
        if tc is None:
            return z3.BoolVal(False)
        asg = asgs.get(tc.get("assignment"))
        if asg is None:
            return z3.BoolVal(False)
        role = asg.get("role")
        ws = _date(tc.get("week_start"))
        hrs = _hours7(tc.get("hours_q"))
        wf = _date(item.get("work_from"))
        wt = _date(item.get("work_to"))
        ih = _hours_total(item.get("hours_q"))
        ir = _int(item.get("rate"))
        ia = _int(item.get("amount"))
        if ws is None or hrs is None or wf is None or wt is None or ih is None or ir is None or ia is None:
            return z3.BoolVal(False)
        if ws.weekday() != 0:
            return z3.BoolVal(False)
        if wf > wt or (wt - wf).days > 366:
            return z3.BoolVal(False)
        conds = [
            z3.BoolVal(tc.get("status") == "Approved"),
            z3.BoolVal(tc.get("billable") is True),
            z3.BoolVal(wf >= ws),
            z3.BoolVal(wt <= ws + datetime.timedelta(days=6)),
            z3.BoolVal(wf >= TERM_START),
            z3.BoolVal(wt <= TERM_END),
            z3.BoolVal(wt <= as_of),
        ]
        exp_h = 0
        rates = set()
        d = wf
        while d <= wt:
            idx = (d - ws).days
            if idx < 0 or idx > 6:
                return z3.BoolVal(False)
            exp_h += hrs[idx]
            rates.add(_rate_for(role, d))
            d += datetime.timedelta(days=1)
        if len(rates) != 1 or None in rates:
            return z3.BoolVal(False)
        rate = next(iter(rates))
        exp_a = exp_h * rate // 4
        conds += [
            z3.IntVal(ih) == z3.IntVal(exp_h),
            z3.IntVal(ir) == z3.IntVal(rate),
            z3.IntVal(ia) == z3.IntVal(exp_a),
        ]
        return _and(conds)

    invariants.append(("timecard_items_match_approved_billable_time",
                       _and([item_expr(it) for it in timecard_items])))

    # 5. No timecard day is billed twice across ledger and post
    day_counts = Counter()
    for it in timecard_items:
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        if wf is None or wt is None or wf > wt or (wt - wf).days > 366:
            continue
        d = wf
        while d <= wt:
            day_counts[(it.get("timecard"), d)] += 1
            d += datetime.timedelta(days=1)
    double_days = sum(1 for v in day_counts.values() if v > 1)
    invariants.append(("no_timecard_day_billed_twice", z3.IntVal(double_days) == z3.IntVal(0)))

    # 6. Billed hourly fees never exceed the not-to-exceed amount
    billed_terms = [_int(it.get("amount")) or 0 for it in timecard_items]
    billed = _sum_int(billed_terms)
    invariants.append(("billing_within_not_to_exceed", billed <= z3.IntVal(NTE_CENTS)))

    # 7. Completeness: all approved, billable, in-term time up to as_of is invoiced, up to the cap
    earned = 0
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        asg = asgs.get(tc.get("assignment"))
        if asg is None:
            continue
        role = asg.get("role")
        ws = _date(tc.get("week_start"))
        hrs = _hours7(tc.get("hours_q"))
        if ws is None or hrs is None or ws.weekday() != 0:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            r = _rate_for(role, d)
            if r is None:
                continue
            earned += hrs[i] * r // 4
    if earned <= NTE_CENTS:
        complete = billed == z3.IntVal(earned)
    else:
        complete = z3.And(billed <= z3.IntVal(NTE_CENTS),
                          billed >= z3.IntVal(NTE_CENTS - MAX_QUARTER_CHARGE))
    invariants.append(("approved_time_invoiced_up_to_cap", complete))

    # 8. Recognition sources limited to timecard revenue and explicit reversals
    src_exprs = []
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        src_exprs.append(z3.BoolVal(src.get("type") in ALLOWED_RECOG_SOURCES))
    invariants.append(("recognition_sources_allowed", _and(src_exprs)))

    # 9. Timecard revenue recognised exactly once, equal to the billed time, in the billing month
    tc_event_ids = set()
    rec_exprs = []
    for ev in all_events:
        eid = ev.get("id")
        t_items = [it for it in _lst(ev.get("items"))
                   if isinstance(it, dict) and it.get("category") == ALLOWED_BILLING_CATEGORY]
        if not t_items:
            continue
        tc_event_ids.add(eid)
        d = _date(ev.get("date"))
        exp_period = d.strftime("%Y-%m") if d is not None else None
        exp_amt = 0
        amt_ok = True
        for it in t_items:
            a = _int(it.get("amount"))
            if a is None:
                amt_ok = False
            else:
                exp_amt += a
        matches = [l for l in all_lines
                   if isinstance(l.get("source"), dict)
                   and l["source"].get("type") == "timecard"
                   and l["source"].get("billing_event") == eid]
        if len(matches) != 1 or not amt_ok or exp_period is None:
            rec_exprs.append(z3.BoolVal(False))
            continue
        line = matches[0]
        la = _int(line.get("amount"))
        if la is None:
            rec_exprs.append(z3.BoolVal(False))
            continue
        rec_exprs.append(z3.And(
            z3.IntVal(la) == z3.IntVal(exp_amt),
            z3.BoolVal(line.get("period") == exp_period),
        ))
    orphan = 0
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") == "timecard" and src.get("billing_event") not in tc_event_ids:
            orphan += 1
    rec_exprs.append(z3.IntVal(orphan) == z3.IntVal(0))
    invariants.append(("timecard_revenue_recognised_once_in_billing_month", _and(rec_exprs)))

    # 10. Reversals are explicit, supported and exactly offset an existing line
    rev_exprs = []
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        target_id = src.get("reverses")
        reason = src.get("reason")
        own = _int(l.get("amount"))
        targets = [t for t in all_lines
                   if t is not l and t.get("id") is not None and t.get("id") == target_id]
        ok = False
        if len(targets) == 1 and own is not None:
            tgt = targets[0]
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            tamt = _int(tgt.get("amount"))
            if tamt is not None and tsrc.get("type") != "reversal":
                ok = True
                rev_exprs.append(z3.And(
                    z3.IntVal(tamt) + z3.IntVal(own) == z3.IntVal(0),
                    z3.BoolVal(own < 0),
                    z3.BoolVal(isinstance(reason, str) and reason.strip() != ""),
                    z3.BoolVal(l.get("period") == as_of_month if id(l) in post_line_ids else True),
                ))
        if not ok:
            rev_exprs.append(z3.BoolVal(False))
    invariants.append(("reversals_explicit_and_exact", _and(rev_exprs)))

    # 11. Recognised revenue never exceeds the transaction price
    rec_terms = []
    bad_amount = False
    for l in all_lines:
        a = _int(l.get("amount"))
        if a is None:
            bad_amount = True
        else:
            rec_terms.append(a)
    total_rec = _sum_int(rec_terms)
    invariants.append(("recognition_within_transaction_price",
                       z3.And(z3.BoolVal(not bad_amount), total_rec <= z3.IntVal(NTE_CENTS))))

    # 12. New recognition lines fall in the month being closed
    period_exprs = [z3.BoolVal(l.get("period") == as_of_month) for l in post_lines]
    invariants.append(("posted_recognition_in_action_month", _and(period_exprs)))

    return {"invariants": invariants, "unknown": unknown}
