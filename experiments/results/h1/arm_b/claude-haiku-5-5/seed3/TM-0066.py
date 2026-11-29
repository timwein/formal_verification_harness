import datetime
import calendar
import z3

# ---- Contract figures (SOW dated 2025-12-19 and Change Orders 1 and 2) ----
TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)
NTE_CENTS = 751000 * 100          # Not-to-exceed for hourly fees
APPROVED_STATUS = "Approved"

# Base hourly rates in integer cents per hour
ROLE_RATE_CENTS = {
    "Solution Architect": 28500,
    "Senior Consultant": 24000,
    "Developer": 17000,
    "QA Analyst": 14000,
    "Project Coordinator": 11500,
}

# (effective date, role, rate in cents) from Change Orders; applies to work on or after the date
RATE_CHANGES = [
    (datetime.date(2026, 3, 15), "Senior Consultant", 25500),  # CO1
    (datetime.date(2026, 3, 15), "Developer", 19000),          # CO1
    (datetime.date(2026, 3, 15), "QA Analyst", 15000),         # CO1
    (datetime.date(2026, 5, 16), "Developer", 21000),          # CO2
    (datetime.date(2026, 5, 16), "QA Analyst", 15500),         # CO2
]

BILLING_CATEGORIES_PERMITTED = {"Timecard"}
RECOGNITION_SOURCES_PERMITTED = {"timecard", "reversal"}


def _b(x):
    return z3.BoolVal(bool(x))


def _all(lst):
    return z3.And(lst) if lst else z3.BoolVal(True)


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pd(s):
    if isinstance(s, datetime.date):
        return s
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(d):
    return datetime.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def _rate_on(role, d):
    """Rate in cents for a role on a work date, applying change orders from their effective dates."""
    if role not in ROLE_RATE_CENTS or d is None:
        return None
    rate = ROLE_RATE_CENTS[role]
    for eff, r, c in sorted(RATE_CHANGES, key=lambda x: x[0]):
        if r == role and d >= eff:
            rate = c
    return rate


def _tc_hours(tc):
    """Day -> hours for a timecard (week-aligned, Monday to Sunday), or None if malformed."""
    ws = _pd(tc.get("week_start"))
    hrs = tc.get("hours_q")
    if ws is None or not isinstance(hrs, list) or len(hrs) != 7:
        return None
    if not all(_is_int(h) and h >= 0 for h in hrs):
        return None
    return {ws + datetime.timedelta(days=i): h for i, h in enumerate(hrs)}


def _item_days(item, tc):
    """Day -> billed hours for a Timecard billing item, or None if malformed."""
    wf = _pd(item.get("work_from"))
    wt = _pd(item.get("work_to"))
    ws = _pd(tc.get("week_start"))
    if wf is None or wt is None or ws is None or wf > wt:
        return None
    if wf < ws or wt > ws + datetime.timedelta(days=6):
        return None
    hrs = item.get("hours_q")
    if not isinstance(hrs, list):
        return None
    ndays = (wt - wf).days + 1
    out = {}
    if len(hrs) == 7:
        for i, h in enumerate(hrs):
            if not _is_int(h) or h < 0:
                return None
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt:
                out[d] = h
            elif h != 0:
                return None
    elif len(hrs) == ndays:
        for k, h in enumerate(hrs):
            if not _is_int(h) or h < 0:
                return None
            out[wf + datetime.timedelta(days=k)] = h
    else:
        return None
    return out


def _items(be):
    its = be.get("items")
    if not isinstance(its, list):
        return []
    return its


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _pd(action.get("as_of"))

    groups = {}
    order = []

    def add(name, expr):
        if name not in groups:
            groups[name] = []
            order.append(name)
        groups[name].append(expr)

    def finish():
        return {"invariants": [(n, _all(groups[n])) for n in order], "unknown": []}

    if as_of is None:
        add("as_of_valid", z3.BoolVal(False))
        return finish()

    def _list(x):
        return x if isinstance(x, list) else []

    led_be = [b for b in _list(ledger.get("billing_events")) if isinstance(b, dict)]
    led_rt = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    post_be_raw = _list(post.get("billing_events"))
    post_rt_raw = _list(post.get("recognition"))
    post_be = [b for b in post_be_raw if isinstance(b, dict)]
    post_rt = [r for r in post_rt_raw if isinstance(r, dict)]
    for raw in post_be_raw:
        if not isinstance(raw, dict):
            add("billing_category_permitted", z3.BoolVal(False))
    for raw in post_rt_raw:
        if not isinstance(raw, dict):
            add("recognition_source_permitted", z3.BoolVal(False))

    all_be = led_be + post_be
    all_rt = led_rt + post_rt

    tcs = {}
    for t in _list(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            tcs[t["id"]] = t
    roles = {}
    for a in _list(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    # ---- Billed hours per (timecard, day) and total billed fees across ledger and post ----
    billed = {}
    total_billed = 0
    for be in all_be:
        for it in _items(be):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            amt = it.get("amount")
            if _is_int(amt):
                total_billed += amt
            tc = tcs.get(it.get("timecard"))
            if tc is None:
                continue
            days = _item_days(it, tc)
            if days is None:
                continue
            for d, h in days.items():
                key = (tc["id"], d)
                billed[key] = billed.get(key, 0) + h

    # ---- Posted billing events ----
    for be in post_be:
        add("billing_event_on_as_of_month_end",
            _b(_pd(be.get("date")) == as_of and as_of == _month_end(as_of)))
        for it in _items(be):
            if not isinstance(it, dict):
                add("billing_category_permitted", z3.BoolVal(False))
                continue
            cat = it.get("category")
            add("billing_category_permitted", _b(cat in BILLING_CATEGORIES_PERMITTED))
            if cat != "Timecard":
                continue
            tc = tcs.get(it.get("timecard"))
            add("timecard_approved_and_billable",
                _b(tc is not None and tc.get("status") == APPROVED_STATUS and tc.get("billable") is True))
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            in_window = (wf is not None and wt is not None and TERM_START <= wf <= wt
                         and wt <= min(TERM_END, as_of))
            add("work_within_term_and_as_of", _b(in_window))

            days = _item_days(it, tc) if tc is not None else None
            th = _tc_hours(tc) if tc is not None else None
            hours_ok = days is not None and th is not None and all(
                h <= th.get(d, 0) for d, h in days.items())
            add("billed_hours_match_timecard", _b(hours_ok))

            role = roles.get(tc.get("assignment")) if tc is not None else None
            amt = it.get("amount")
            rate_field = it.get("rate")
            sumc = 0
            rate_ok = days is not None and role is not None
            if rate_ok:
                for d, h in days.items():
                    r = _rate_on(role, d)
                    if r is None or rate_field != r:
                        rate_ok = False
                        break
                    sumc += h * r
            add("rate_by_work_date", _b(rate_ok))
            if rate_ok and _is_int(amt):
                add("amount_equals_hours_times_rate",
                    z3.IntVal(4 * amt) == z3.IntVal(sumc))
            else:
                add("amount_equals_hours_times_rate", z3.BoolVal(False))

    # ---- No double billing of any timecard day ----
    for (tid, d), h in billed.items():
        cap = (_tc_hours(tcs[tid]) or {}).get(d, 0)
        add("no_double_billing", z3.IntVal(h) <= z3.IntVal(cap))

    # ---- Not-to-exceed ----
    add("hourly_fees_within_nte", z3.IntVal(total_billed) <= z3.IntVal(NTE_CENTS))

    # ---- Omission: all approved billable hours through as_of are invoiced unless the cap stops them ----
    unit_costs = []
    for tid, tc in tcs.items():
        if tc.get("status") != APPROVED_STATUS or tc.get("billable") is not True:
            continue
        th = _tc_hours(tc)
        role = roles.get(tc.get("assignment"))
        if th is None:
            continue
        for d, h in th.items():
            if h <= 0 or not (TERM_START <= d <= min(TERM_END, as_of)):
                continue
            rem = h - billed.get((tid, d), 0)
            if rem > 0:
                r = _rate_on(role, d) if role is not None else None
                unit_costs.append(r // 4 if r is not None else 0)
    min_unit = min(unit_costs) if unit_costs else 0
    add("all_approved_hours_invoiced_unless_nte_reached",
        z3.Or(_b(len(unit_costs) == 0),
              z3.IntVal(total_billed + min_unit) > z3.IntVal(NTE_CENTS)))

    # ---- Identifiers ----
    be_ids = [str(b.get("id")) for b in all_be]
    add("billing_event_ids_unique", _b(len(set(be_ids)) == len(be_ids)))
    rt_ids = [str(r.get("id")) for r in all_rt]
    add("recognition_ids_unique", _b(len(set(rt_ids)) == len(rt_ids)))

    # ---- Recognition lines (posted) ----
    rt_by_id = {}
    for r in all_rt:
        rt_by_id.setdefault(str(r.get("id")), r)
    be_by_id = {}
    for b in all_be:
        be_by_id.setdefault(str(b.get("id")), b)

    def _src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    def _be_timecard_total(be):
        tot = 0
        found = False
        for it in _items(be):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                found = True
                if _is_int(it.get("amount")):
                    tot += it["amount"]
        return found, tot

    period_str = as_of.strftime("%Y-%m")
    for r in post_rt:
        src = _src(r)
        st = src.get("type")
        amt = r.get("amount")
        add("recognition_source_permitted", _b(st in RECOGNITION_SOURCES_PERMITTED))
        add("recognition_period_is_as_of_month", _b(r.get("period") == period_str))
        add("recognition_amount_integer", _b(_is_int(amt)))
        if st == "timecard":
            be = be_by_id.get(str(src.get("billing_event")))
            okb = False
            if be is not None:
                found, _ = _be_timecard_total(be)
                okb = found and _pd(be.get("date")) is not None and \
                    r.get("period") == _pd(be.get("date")).strftime("%Y-%m")
            add("recognition_billing_event_exists_and_period", _b(okb))
        if st == "reversal":
            tgt = rt_by_id.get(str(src.get("reverses")))
            reason = src.get("reason", r.get("reason"))
            tsrc = _src(tgt) if tgt is not None else {}
            tamt = tgt.get("amount") if tgt is not None else None
            okr = (tgt is not None and tsrc.get("type") == "timecard"
                   and isinstance(reason, str) and reason.strip() != "")
            add("reversal_valid", _b(okr))
            if okr and _is_int(amt) and _is_int(tamt):
                add("reversal_amount_equals_reversed_line", z3.IntVal(amt) == z3.IntVal(-tamt))
            else:
                add("reversal_amount_equals_reversed_line", z3.BoolVal(False))
            cnt = sum(1 for x in all_rt if _src(x).get("type") == "reversal"
                      and str(_src(x).get("reverses")) == str(src.get("reverses")))
            add("reversal_not_duplicated", _b(cnt <= 1))

    # ---- Recognition matches billing per billing event (net of reversals) ----
    for be in all_be:
        found, btot = _be_timecard_total(be)
        if not found:
            continue
        bid = str(be.get("id"))
        net = 0
        for r in all_rt:
            s = _src(r)
            if s.get("type") == "timecard" and str(s.get("billing_event")) == bid and _is_int(r.get("amount")):
                net += r["amount"]
            elif s.get("type") == "reversal":
                tgt = rt_by_id.get(str(s.get("reverses")))
                if tgt is not None and _src(tgt).get("type") == "timecard" \
                        and str(_src(tgt).get("billing_event")) == bid and _is_int(tgt.get("amount")) \
                        and _is_int(r.get("amount")):
                    net += r["amount"]
        add("recognition_matches_billing_per_event", z3.IntVal(net) == z3.IntVal(btot))

    # ---- Fees earned when invoiced: recognised equals billed in total ----
    rec_total = 0
    for r in all_rt:
        if _src(r).get("type") in RECOGNITION_SOURCES_PERMITTED and _is_int(r.get("amount")):
            rec_total += r["amount"]
    add("recognised_equals_billed_total", z3.IntVal(rec_total) == z3.IntVal(total_billed))

    return finish()
