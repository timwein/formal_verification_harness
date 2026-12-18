import datetime
import calendar
import functools
import z3

# ---- Contract constants (SOW dated 2025-07-23 with Change Orders No. 1 and No. 2) ----
TERM_START = datetime.date(2025, 8, 11)
TERM_END = datetime.date(2025, 12, 16)
NOT_TO_EXCEED = 28100000  # $281,000 in cents (s.5.3)
BASE_RATES = {"Solution Architect": 25500, "Developer": 18500}  # Exhibit A, cents/hour
CO1_EFFECTIVE = datetime.date(2025, 10, 12)
CO1_DEVELOPER = 19500
CO2_EFFECTIVE = datetime.date(2025, 11, 2)
CO2_SOLUTION_ARCHITECT = 28500
CO2_DEVELOPER = 22000  # expressly overrides CO1 s.2 (CO2 s.3)
ALLOWED_CATEGORIES = {"Timecard"}          # only time items are billable (s.6.1, s.5.1)
ALLOWED_SOURCES = {"timecard", "reversal"}  # only time-based revenue; no milestone/retainer/etc.


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _dicts(x):
    return [v for v in x if isinstance(v, dict)] if isinstance(x, list) else []


def _malformed(x):
    if x is None:
        return 0
    if isinstance(x, list):
        return len([v for v in x if not isinstance(v, dict)])
    return 1


def _rate(role, d):
    if role == "Solution Architect":
        return CO2_SOLUTION_ARCHITECT if d >= CO2_EFFECTIVE else BASE_RATES[role]
    if role == "Developer":
        if d >= CO2_EFFECTIVE:
            return CO2_DEVELOPER
        if d >= CO1_EFFECTIVE:
            return CO1_DEVELOPER
        return BASE_RATES[role]
    return None


def _hours7(h):
    if isinstance(h, list) and len(h) == 7:
        vals = [_int(v) for v in h]
        if all(v is not None and v >= 0 for v in vals):
            return vals
    return None


def _hours_total(h):
    if isinstance(h, list):
        vals = [_int(v) for v in h]
        if all(v is not None for v in vals):
            return sum(vals)
        return None
    return _int(h)


def _days(a, b):
    n = (b - a).days
    return [a + datetime.timedelta(i) for i in range(n + 1)]


def _sum(terms):
    return functools.reduce(lambda a, b: a + b, terms, z3.IntVal(0))


def _and(terms):
    if not terms:
        return z3.BoolVal(True)
    if len(terms) == 1:
        return terms[0]
    return z3.And(*terms)


def _b(v):
    if isinstance(v, bool):
        return z3.BoolVal(v)
    return v


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = _date(action.get("as_of"))
    cutoff = as_of if as_of is not None else TERM_START
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    conds = {}

    def add(name, cond):
        conds.setdefault(name, []).append(_b(cond))

    # Make sure every named invariant is always present.
    names = [
        "entries_well_formed", "as_of_is_month_end", "billing_event_dated_as_of",
        "billing_event_ids_unique", "billing_items_allowed_category",
        "timecard_item_billable_timecard", "timecard_item_work_in_week_term_and_by_as_of",
        "timecard_item_hours_match_timecard", "timecard_item_amount_at_rate_card",
        "timecard_item_rate_matches_rate_card", "timecard_days_billed_once",
        "billed_within_not_to_exceed", "eligible_hours_billed_up_to_cap",
        "recognition_sources_allowed", "recognition_ids_unique",
        "recognition_timecard_references_billing_event",
        "recognition_timecard_period_is_billing_month",
        "billing_event_recognised_in_full", "reversal_explicit_and_supported",
        "new_recognition_in_action_month", "recognised_within_not_to_exceed",
    ]
    for n in names:
        conds.setdefault(n, [])

    # ---- entries well-formed ----
    malformed = 0
    for c in (ledger.get("billing_events"), ledger.get("recognition"),
              post.get("billing_events"), post.get("recognition")):
        malformed += _malformed(c)
    for be in _dicts(ledger.get("billing_events")) + _dicts(post.get("billing_events")):
        malformed += _malformed(be.get("items"))
    add("entries_well_formed", malformed == 0 and as_of is not None)

    if as_of is not None:
        add("as_of_is_month_end",
            as_of.day == calendar.monthrange(as_of.year, as_of.month)[1])
    else:
        add("as_of_is_month_end", False)

    # ---- history lookups ----
    timecards = {}
    for t in _dicts(history.get("timecards")):
        if isinstance(t.get("id"), str):
            timecards.setdefault(t["id"], t)
    assignments = {}
    for a in _dicts(history.get("assignments")):
        if isinstance(a.get("id"), str):
            assignments.setdefault(a["id"], a)

    def role_of(tc):
        if not isinstance(tc, dict):
            return None
        aid = tc.get("assignment")
        a = assignments.get(aid) if isinstance(aid, str) else None
        return a.get("role") if isinstance(a, dict) else None

    # ---- ledger + post ----
    old_be = _dicts(ledger.get("billing_events"))
    new_be = _dicts(post.get("billing_events"))
    old_rt = _dicts(ledger.get("recognition"))
    new_rt = _dicts(post.get("recognition"))
    all_be = [(b, False) for b in old_be] + [(b, True) for b in new_be]
    all_rt = [(r, False) for r in old_rt] + [(r, True) for r in new_rt]

    be_id_count = {}
    for be, _ in all_be:
        be_id_count[be.get("id")] = be_id_count.get(be.get("id"), 0) + 1
    rt_id_count = {}
    for rt, _ in all_rt:
        rt_id_count[rt.get("id")] = rt_id_count.get(rt.get("id"), 0) + 1

    billed_terms = []
    billed_py = 0
    covered = set()
    valid_ranges = []  # (tc_id, wf, wt)
    be_info = {}       # be id -> dict(has_tc, billed, date)

    for be, new in all_be:
        bid = be.get("id")
        bdate = _date(be.get("date"))
        add("billing_event_ids_unique", be_id_count.get(bid, 0) == 1)
        if new:
            add("billing_event_dated_as_of",
                bdate is not None and as_of is not None and bdate == as_of)
        has_tc = False
        billed_be = 0
        for it in _dicts(be.get("items")):
            if it.get("category") not in ALLOWED_CATEGORIES:
                add("billing_items_allowed_category", False)
                continue
            has_tc = True
            tc_id = it.get("timecard")
            tc = timecards.get(tc_id) if isinstance(tc_id, str) else None
            role = role_of(tc)
            status_ok = (tc is not None and tc.get("status") == "Approved"
                         and tc.get("billable") is True and role in BASE_RATES)
            add("timecard_item_billable_timecard", status_ok)

            ws = _date(tc.get("week_start")) if tc is not None else None
            tc_hours = _hours7(tc.get("hours_q")) if tc is not None else None
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))

            range_ok = (wf is not None and wt is not None and ws is not None
                        and tc_hours is not None and wf <= wt and ws <= wf
                        and wt <= ws + datetime.timedelta(days=6)
                        and TERM_START <= wf and wt <= TERM_END and wt <= cutoff)
            add("timecard_item_work_in_week_term_and_by_as_of", range_ok)

            exp_hours = None
            value_q = None
            rates = set()
            if (wf is not None and wt is not None and ws is not None
                    and tc_hours is not None and wf <= wt and role in BASE_RATES):
                exp_hours = 0
                value_q = 0
                ok = True
                for d in _days(wf, wt):
                    idx = (d - ws).days
                    if not (0 <= idx <= 6):
                        ok = False
                        break
                    h = tc_hours[idx]
                    r = _rate(role, d)
                    exp_hours += h
                    value_q += h * r
                    rates.add(r)
                if not ok:
                    exp_hours = None
                    value_q = None
                    rates = set()

            item_hours = _hours_total(it.get("hours_q"))
            add("timecard_item_hours_match_timecard",
                item_hours is not None and exp_hours is not None and item_hours == exp_hours)

            amount = _int(it.get("amount"))
            if amount is not None and value_q is not None:
                add("timecard_item_amount_at_rate_card",
                    z3.IntVal(4) * z3.IntVal(amount) == z3.IntVal(value_q))
            else:
                add("timecard_item_amount_at_rate_card", False)

            rate_field = _int(it.get("rate"))
            if len(rates) == 1:
                add("timecard_item_rate_matches_rate_card",
                    rate_field is not None and rate_field == next(iter(rates)))
            elif len(rates) > 1:
                # Item spans the Nov 2 change; per-day amounts are checked above.
                add("timecard_item_rate_matches_rate_card", True)
            else:
                add("timecard_item_rate_matches_rate_card", False)

            if amount is not None:
                billed_terms.append(z3.IntVal(amount))
                billed_py += amount
                billed_be += amount

            if wf is not None and wt is not None and wf <= wt and isinstance(tc_id, str):
                valid_ranges.append((tc_id, wf, wt))
                for d in _days(wf, wt):
                    covered.add((tc_id, d))

        be_info[bid] = {"has_tc": has_tc, "billed": billed_be, "date": bdate}

    # pairwise: a timecard day is billed at most once across all items
    for i in range(len(valid_ranges)):
        for j in range(i + 1, len(valid_ranges)):
            t1, f1, e1 = valid_ranges[i]
            t2, f2, e2 = valid_ranges[j]
            if t1 == t2:
                add("timecard_days_billed_once", e1 < f2 or e2 < f1)

    add("billed_within_not_to_exceed", _sum(billed_terms) <= z3.IntVal(NOT_TO_EXCEED))

    # every eligible approved hour not yet invoiced must be invoiced unless the cap stops it
    billed_expr = _sum(billed_terms)
    for tc_id, tc in timecards.items():
        role = role_of(tc)
        if not (tc.get("status") == "Approved" and tc.get("billable") is True
                and role in BASE_RATES):
            continue
        ws = _date(tc.get("week_start"))
        hrs = _hours7(tc.get("hours_q"))
        if ws is None or hrs is None:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            h = hrs[i]
            if h <= 0 or d < TERM_START or d > TERM_END or d > cutoff:
                continue
            if (tc_id, d) in covered:
                continue
            amt = (h * _rate(role, d)) // 4
            add("eligible_hours_billed_up_to_cap",
                (billed_expr + z3.IntVal(amt)) > z3.IntVal(NOT_TO_EXCEED))

    # ---- recognition ----
    rt_by_id = {}
    for rt, _ in all_rt:
        if rt.get("id") not in rt_by_id:
            rt_by_id[rt.get("id")] = rt

    rev_count = {}
    for rt, _ in all_rt:
        src = rt.get("source") if isinstance(rt.get("source"), dict) else {}
        if src.get("type") == "reversal":
            tgt = src.get("reverses")
            rev_count[tgt] = rev_count.get(tgt, 0) + 1

    all_rt_amounts = []
    net_terms = {}  # be id -> list of z3 terms

    for rt, new in all_rt:
        rid = rt.get("id")
        src = rt.get("source") if isinstance(rt.get("source"), dict) else {}
        stype = src.get("type")
        amount = _int(rt.get("amount"))
        add("recognition_sources_allowed", stype in ALLOWED_SOURCES and amount is not None)
        add("recognition_ids_unique", rt_id_count.get(rid, 0) == 1)
        if new:
            add("new_recognition_in_action_month",
                as_of is not None and rt.get("period") == as_of.strftime("%Y-%m"))
        if amount is not None:
            all_rt_amounts.append(z3.IntVal(amount))

        if stype == "timecard":
            bid = src.get("billing_event")
            info = be_info.get(bid)
            exists = info is not None and info["has_tc"]
            add("recognition_timecard_references_billing_event", exists)
            month_ok = (exists and info["date"] is not None
                        and rt.get("period") == info["date"].strftime("%Y-%m"))
            add("recognition_timecard_period_is_billing_month", month_ok)
            if amount is not None and exists:
                net_terms.setdefault(bid, []).append(z3.IntVal(amount))
        elif stype == "reversal":
            tgt_id = src.get("reverses")
            tgt = rt_by_id.get(tgt_id) if tgt_id != rid else None
            tsrc = tgt.get("source") if tgt is not None and isinstance(tgt.get("source"), dict) else {}
            t_amt = _int(tgt.get("amount")) if tgt is not None else None
            ok = (tgt is not None and tsrc.get("type") == "timecard"
                  and tgt_id != rid and t_amt is not None and amount is not None
                  and amount == -t_amt
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != ""
                  and rev_count.get(tgt_id, 0) == 1
                  and (not new or (as_of is not None and rt.get("period") == as_of.strftime("%Y-%m"))))
            add("reversal_explicit_and_supported", ok)
            if amount is not None and tgt is not None and tsrc.get("type") == "timecard":
                bid = tsrc.get("billing_event")
                if be_info.get(bid) is not None and be_info[bid]["has_tc"]:
                    net_terms.setdefault(bid, []).append(z3.IntVal(amount))
        else:
            add("reversal_explicit_and_supported", True) if stype != "reversal" else None

    add("recognised_within_not_to_exceed", _sum(all_rt_amounts) <= z3.IntVal(NOT_TO_EXCEED))

    for bid, info in be_info.items():
        if not info["has_tc"]:
            continue
        add("billing_event_recognised_in_full",
            _sum(net_terms.get(bid, [])) == z3.IntVal(info["billed"]))

    out = []
    for n in names:
        out.append((n, _and(conds[n])))
    return {"invariants": out, "unknown": []}
