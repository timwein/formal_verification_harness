import z3
import datetime
import calendar

# ---- Contract constants (Statement of Work, Time and Materials) ----
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
RATE_DOLLARS = {
    "Senior Consultant": 240,
    "Developer": 145,
    "QA Analyst": 135,
    "Project Coordinator": 105,
}
RATE_CENTS = {k: v * 100 for k, v in RATE_DOLLARS.items()}
NTE_CENTS = 89900000  # $899,000 not-to-exceed on hourly fees
ALLOWED_BE_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}
ALLOWED_TC_STATUS = {"Approved"}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _zsum(vals):
    s = z3.IntVal(0)
    for v in vals:
        s = s + v
    return s


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _hours_total(hq):
    if isinstance(hq, list):
        tot = 0
        for x in hq:
            v = _i(x)
            if v is None:
                return None
            tot += v
        return tot
    return _i(hq)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _d(action.get("as_of"))

    old_bes = [b for b in (ledger.get("billing_events") or []) if isinstance(b, dict)]
    old_recs = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]
    new_bes = [b for b in (post.get("billing_events") or []) if isinstance(b, dict)]
    new_recs = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]

    tcs = {}
    for t in history.get("timecards") or []:
        if isinstance(t, dict):
            tcs[t.get("id")] = t
    asgs = {}
    for a in history.get("assignments") or []:
        if isinstance(a, dict):
            asgs[a.get("id")] = a

    def day_hours(tc, d):
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list) or d is None:
            return None
        idx = (d - ws).days
        if 0 <= idx < 7 and idx < len(hq):
            v = _i(hq[idx])
            return v
        return 0

    def days_between(f, t):
        if f is None or t is None or f > t:
            return None
        n = (t - f).days
        return [f + datetime.timedelta(days=k) for k in range(n + 1)]

    # Coverage of already-invoiced timecard days from the ledger.
    invoiced = set()
    old_tc_amounts = []
    for be in old_bes:
        for it in be.get("items") or []:
            if isinstance(it, dict) and it.get("category") == "Timecard":
                amt = _i(it.get("amount"))
                if amt is not None:
                    old_tc_amounts.append(amt)
                ds = days_between(_d(it.get("work_from")), _d(it.get("work_to")))
                if ds:
                    for d in ds:
                        invoiced.add((it.get("timecard"), d))

    invariants = []

    def add(name, cond):
        invariants.append((name, cond))

    # ---- Well-formedness of the new posting ----
    well_formed = True
    new_items = []  # (be, item)
    for be in new_bes:
        if _d(be.get("date")) is None:
            well_formed = False
        if not isinstance(be.get("items", []), list):
            well_formed = False
        for it in be.get("items") or []:
            if not isinstance(it, dict):
                well_formed = False
                continue
            new_items.append((be, it))
    add("well_formed_posting", z3.BoolVal(well_formed))

    # ---- Billing: categories allowed ----
    cat_ok = all(it.get("category") in ALLOWED_BE_CATEGORIES for _, it in new_items)
    add("only_timecard_billing_under_T&M", z3.BoolVal(cat_ok))

    # ---- Billing event dated at as_of month end ----
    date_ok = True
    for be in new_bes:
        bd = _d(be.get("date"))
        if as_of is None or bd is None or bd != as_of or not _is_month_end(as_of):
            date_ok = False
    add("invoice_dated_on_month_end_as_of", z3.BoolVal(date_ok))

    # ---- Per-item checks ----
    tc_valid = True
    term_ok = True
    hours_ok = True
    rate_ok = True
    amount_exact = True
    no_double = True
    amt_terms = []
    covered = set(invoiced)
    expected_amounts_new = {}

    for be, it in new_items:
        if it.get("category") != "Timecard":
            continue
        tcid = it.get("timecard")
        tc = tcs.get(tcid)
        f = _d(it.get("work_from"))
        t = _d(it.get("work_to"))
        if tc is None:
            tc_valid = False
            no_double = False
            hours_ok = False
            rate_ok = False
            amount_exact = False
            continue
        asg = asgs.get(tc.get("assignment"))
        role = asg.get("role") if asg else None
        if (tc.get("status") not in ALLOWED_TC_STATUS or tc.get("billable") is not True
                or role not in RATE_CENTS):
            tc_valid = False
        ds = days_between(f, t)
        if ds is None or as_of is None:
            term_ok = False
            hours_ok = False
            continue
        if f < TERM_START or t > TERM_END or t > as_of:
            term_ok = False
        # hours must equal timecard hours on covered days
        exp_hours = 0
        for d in ds:
            h = day_hours(tc, d)
            if h is None:
                hours_ok = False
                h = 0
            exp_hours += h
            if (tcid, d) in covered:
                no_double = False
            covered.add((tcid, d))
        got_hours = _hours_total(it.get("hours_q"))
        if got_hours is None or got_hours != exp_hours:
            hours_ok = False
        rate_cents = _i(it.get("rate"))
        if role in RATE_CENTS:
            if rate_cents != RATE_CENTS[role]:
                rate_ok = False
        else:
            rate_ok = False
        amt = _i(it.get("amount"))
        if amt is None or rate_cents is None or got_hours is None:
            amount_exact = False
        else:
            amount_exact = amount_exact and (4 * amt == got_hours * rate_cents)
            amt_terms.append(z3.IntVal(amt))
            expected_amounts_new[id(it)] = amt

    add("timecard_approved_billable_on_roster", z3.BoolVal(tc_valid))
    add("work_within_term_and_up_to_as_of", z3.BoolVal(term_ok))
    add("hours_equal_timecard_hours_in_range", z3.BoolVal(hours_ok))
    add("rate_is_role_rate", z3.BoolVal(rate_ok))
    add("amount_equals_hours_times_rate_over_4", z3.BoolVal(amount_exact))
    add("hours_not_previously_invoiced", z3.BoolVal(no_double))

    # ---- Not-to-exceed cap (cumulative hourly fees) ----
    all_tc_amounts = [z3.IntVal(a) for a in old_tc_amounts] + amt_terms
    billed_total = _zsum(all_tc_amounts)
    add("cumulative_billing_within_NTE", billed_total <= z3.IntVal(NTE_CENTS))

    # ---- Recognition checks ----
    all_bes = old_bes + new_bes
    be_by_id = {}
    for be in all_bes:
        if be.get("id") is not None:
            be_by_id[be.get("id")] = be

    def be_tc_amount(be):
        s = 0
        for it in be.get("items") or []:
            if isinstance(it, dict) and it.get("category") == "Timecard":
                a = _i(it.get("amount"))
                s += a if a is not None else 0
        return s

    def be_has_tc(be):
        return any(isinstance(it, dict) and it.get("category") == "Timecard"
                   for it in (be.get("items") or []))

    rec_src_ok = True
    rec_tc_ok = True
    rec_period_ok = True
    rec_once_ok = True
    rev_ok = True

    old_rec_by_id = {r.get("id"): r for r in old_recs}
    new_rec_by_id = {r.get("id"): r for r in new_recs if r.get("id") is not None}
    all_rec_by_id = dict(old_rec_by_id)
    all_rec_by_id.update(new_rec_by_id)

    old_tc_rec_count = {}
    for r in old_recs:
        src = r.get("source") or {}
        if isinstance(src, dict) and src.get("type") == "timecard":
            k = src.get("billing_event")
            old_tc_rec_count[k] = old_tc_rec_count.get(k, 0) + 1

    reversed_ids = set()
    for r in old_recs:
        src = r.get("source") or {}
        if isinstance(src, dict) and src.get("type") == "reversal":
            reversed_ids.add(src.get("reverses"))

    new_tc_rec_count = {}
    month_str = f"{as_of.year:04d}-{as_of.month:02d}" if as_of else None
    rec_amounts_all = [z3.IntVal(_i(r.get("amount")) or 0) for r in old_recs]

    for r in new_recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        typ = src.get("type")
        amt = _i(r.get("amount"))
        if typ not in ALLOWED_REC_SOURCES:
            rec_src_ok = False
            continue
        if r.get("period") != month_str:
            rec_period_ok = False
        if amt is None:
            rec_tc_ok = False
            continue
        rec_amounts_all.append(z3.IntVal(amt))
        if typ == "timecard":
            k = src.get("billing_event")
            be = be_by_id.get(k)
            if be is None or not be_has_tc(be):
                rec_tc_ok = False
            else:
                if amt != be_tc_amount(be):
                    rec_tc_ok = False
                if r.get("period") != f"{_d(be.get('date')).year:04d}-{_d(be.get('date')).month:02d}" if _d(be.get('date')) else True:
                    rec_period_ok = False
            new_tc_rec_count[k] = new_tc_rec_count.get(k, 0) + 1
        elif typ == "reversal":
            orig = all_rec_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if orig is None or not isinstance(reason, str) or not reason.strip():
                rev_ok = False
            else:
                oa = _i(orig.get("amount"))
                if oa is None or amt != -oa:
                    rev_ok = False
                if src.get("reverses") in reversed_ids:
                    rev_ok = False
                reversed_ids.add(src.get("reverses"))

    # Each newly invoiced timecard billing event recognised exactly once in this posting.
    for be in new_bes:
        if be_has_tc(be):
            k = be.get("id")
            total = old_tc_rec_count.get(k, 0) + new_tc_rec_count.get(k, 0)
            if total != 1:
                rec_once_ok = False

    add("recognition_source_allowed_under_T&M", z3.BoolVal(rec_src_ok))
    add("timecard_recognition_matches_invoice", z3.BoolVal(rec_tc_ok))
    add("recognition_period_is_as_of_month", z3.BoolVal(rec_period_ok))
    add("each_invoice_recognised_exactly_once", z3.BoolVal(rec_once_ok))
    add("reversal_explicit_and_exact", z3.BoolVal(rev_ok))

    # Fees are earned when invoiced: recognised cannot exceed billed.
    add("recognised_not_exceed_billed", _zsum(rec_amounts_all) <= billed_total)

    return {"invariants": invariants, "unknown": []}
