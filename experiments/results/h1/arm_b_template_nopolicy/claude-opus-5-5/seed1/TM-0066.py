import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration (T&M SOW, 19 Dec 2025)
# Halcyon Wharf Partners, LLC  ->  Orchard Valley Health System
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)

NTE_CENTS = 75100000          # $751,000 not-to-exceed on hourly fees (never raised)

BASE = datetime.date(2000, 1, 1)
CO1_EFFECTIVE = datetime.date(2026, 3, 15)   # Change Order No. 1
CO2_EFFECTIVE = datetime.date(2026, 5, 16)   # Change Order No. 2

# Rate (cents/hour) by role, keyed by the date the work is performed
RATES = {
    "Solution Architect": [(BASE, 28500)],
    "Senior Consultant": [(BASE, 24000), (CO1_EFFECTIVE, 25500)],
    "Developer": [(BASE, 17000), (CO1_EFFECTIVE, 19000), (CO2_EFFECTIVE, 21000)],
    "QA Analyst": [(BASE, 14000), (CO1_EFFECTIVE, 15000), (CO2_EFFECTIVE, 15500)],
    "Project Coordinator": [(BASE, 11500)],
}

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}


# ---------------------------------------------------------------------------
# Safe helpers
# ---------------------------------------------------------------------------
def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _s(x):
    return x if isinstance(x, str) else None


def _i(x):
    if isinstance(x, bool):
        return None
    return x if isinstance(x, int) else None


def _d(x):
    if not isinstance(x, str):
        return None
    try:
        return datetime.date.fromisoformat(x)
    except Exception:
        return None


def _conj(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(xs)


def _zsum(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    if len(xs) == 1:
        return xs[0]
    return z3.Sum(xs)


def _rate_for(role, d):
    sched = RATES.get(role)
    if sched is None or d is None:
        return None
    r = None
    for start, rate in sched:
        if d >= start:
            r = rate
    return r


def _tc_days(tc):
    """Map date -> positive quarter-hours worked on a timecard."""
    out = {}
    ws = _d(tc.get("week_start"))
    if ws is None:
        return out
    hrs = _list(tc.get("hours_q"))
    for i in range(min(7, len(hrs))):
        h = _i(hrs[i])
        if h is not None and h > 0:
            out[ws + datetime.timedelta(days=i)] = h
    return out


def _in_term(d):
    return TERM_START <= d <= TERM_END


# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _d(action.get("as_of"))
    inv = []
    unknown = []

    # ---- posting date ----------------------------------------------------
    ok_asof = (as_of is not None and
               as_of.day == calendar.monthrange(as_of.year, as_of.month)[1])
    inv.append(("posting_at_month_end", z3.BoolVal(ok_asof)))
    period = as_of.strftime("%Y-%m") if as_of is not None else None

    # ---- history ---------------------------------------------------------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        aid = _s(a.get("id"))
        if aid is not None and aid not in assignments:
            assignments[aid] = a
    timecards = {}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = _s(tc.get("id"))
        if tid is not None and tid not in timecards:
            timecards[tid] = tc

    def tc_role(tc):
        aid = _s(tc.get("assignment"))
        if aid is None or aid not in assignments:
            return None
        return _s(assignments[aid].get("role"))

    def tc_billable(tc):
        ws = _d(tc.get("week_start"))
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and tc_role(tc) in RATES and ws is not None
                and as_of is not None and ws <= as_of)

    # ---- billing events ----------------------------------------------------
    old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events_raw = _list(post.get("billing_events"))
    new_events = [_dict(e) for e in new_events_raw]

    # event ids unique
    old_ids = set()
    for e in old_events:
        eid = _s(e.get("id"))
        if eid is not None:
            old_ids.add(eid)
    seen = set()
    id_ok = []
    for e in new_events:
        eid = _s(e.get("id"))
        good = eid is not None and eid not in old_ids and eid not in seen
        if eid is not None:
            seen.add(eid)
        id_ok.append(z3.BoolVal(good))
    for e in new_events_raw:
        if not isinstance(e, dict):
            id_ok.append(F)
    inv.append(("billing_event_ids_unique", _conj(id_ok)))

    # event dated on the posting date (last day of month), non-empty
    date_ok = []
    nonempty_ok = []
    for e in new_events:
        date_ok.append(z3.BoolVal(as_of is not None and _d(e.get("date")) == as_of))
        nonempty_ok.append(z3.BoolVal(len(_list(e.get("items"))) > 0))
    inv.append(("invoice_dated_month_end", _conj(date_ok)))
    inv.append(("billing_event_nonempty", _conj(nonempty_ok)))

    # all items
    all_items = []  # (is_new, event_id, item)
    for e in old_events:
        for it in _list(e.get("items")):
            all_items.append((False, _s(e.get("id")), it))
    for e in new_events:
        for it in _list(e.get("items")):
            all_items.append((True, _s(e.get("id")), it))

    # cumulative timecard billing / NTE
    billed_terms = []
    be_amount = defaultdict(int)
    for is_new, eid, it in all_items:
        it = _dict(it)
        if it.get("category") == "Timecard":
            amt = _i(it.get("amount"))
            if amt is not None:
                billed_terms.append(z3.IntVal(amt))
                if eid is not None:
                    be_amount[eid] += amt
    total_billed = _zsum(billed_terms)
    room = z3.IntVal(NTE_CENTS) - total_billed
    inv.append(("not_to_exceed_751000", total_billed <= z3.IntVal(NTE_CENTS)))

    # coverage of worked days by billing items
    covered = defaultdict(int)

    def item_days(it):
        tid = _s(it.get("timecard"))
        if tid is None or tid not in timecards:
            return None
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if wf is None or wt is None:
            return None
        days = {d: h for d, h in _tc_days(timecards[tid]).items() if wf <= d <= wt}
        return tid, wf, wt, days

    for is_new, eid, it in all_items:
        it = _dict(it)
        if it.get("category") != "Timecard":
            continue
        r = item_days(it)
        if r is None:
            continue
        tid, wf, wt, days = r
        for d in days:
            covered[(tid, d)] += 1

    cat_ok, wf_ok, tc_ok, range_ok, term_ok = [], [], [], [], []
    hours_ok, rate_ok, amount_ok, dup_ok = [], [], [], []
    for is_new, eid, it in all_items:
        if not is_new:
            continue
        if not isinstance(it, dict):
            cat_ok.append(F)
            continue
        if it.get("category") not in ALLOWED_ITEM_CATEGORIES:
            cat_ok.append(F)
            continue
        cat_ok.append(T)
        tid = _s(it.get("timecard"))
        tc = timecards.get(tid) if tid is not None else None
        hq = _i(it.get("hours_q"))
        rate = _i(it.get("rate"))
        amt = _i(it.get("amount"))
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if tc is None or hq is None or rate is None or amt is None or wf is None or wt is None:
            wf_ok.append(F)
            continue
        wf_ok.append(T)
        tc_ok.append(z3.BoolVal(tc_billable(tc)))
        role = tc_role(tc)
        ws = _d(tc.get("week_start"))
        rng = (ws is not None and as_of is not None and
               ws <= wf <= wt <= ws + datetime.timedelta(days=6) and wt <= as_of)
        range_ok.append(z3.BoolVal(rng))
        days = {d: h for d, h in _tc_days(tc).items() if wf <= d <= wt}
        term_ok.append(z3.BoolVal(all(_in_term(d) for d in days)))
        rng_sum = sum(days.values())
        hours_ok.append(z3.And(
            z3.IntVal(hq) > 0,
            z3.Or(z3.IntVal(hq) == z3.IntVal(rng_sum),
                  z3.And(z3.IntVal(hq) < z3.IntVal(rng_sum),
                         4 * room < z3.IntVal(rate)))))
        if role not in RATES:
            rate_ok.append(F)
        else:
            for d in sorted(days):
                rate_ok.append(z3.IntVal(rate) == z3.IntVal(_rate_for(role, d)))
        amount_ok.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
        for d in sorted(days):
            dup_ok.append(z3.IntVal(covered[(tid, d)]) <= 1)

    inv.append(("only_timecard_items_allowed", _conj(cat_ok)))
    inv.append(("timecard_item_well_formed", _conj(wf_ok)))
    inv.append(("timecard_approved_billable", _conj(tc_ok)))
    inv.append(("work_range_within_week_and_past", _conj(range_ok)))
    inv.append(("work_within_term", _conj(term_ok)))
    inv.append(("hours_match_timecard", _conj(hours_ok)))
    inv.append(("rate_for_role_on_work_date", _conj(rate_ok)))
    inv.append(("amount_equals_hours_times_rate", _conj(amount_ok)))
    inv.append(("no_duplicate_billing", _conj(dup_ok)))

    # completeness: approved billable hours to date must be invoiced (subject to NTE)
    comp = []
    if as_of is not None:
        for tid in sorted(timecards):
            tc = timecards[tid]
            if not tc_billable(tc):
                continue
            role = tc_role(tc)
            for d, h in sorted(_tc_days(tc).items()):
                if d <= as_of and _in_term(d) and covered[(tid, d)] == 0:
                    comp.append(4 * room < z3.IntVal(_rate_for(role, d)))
    inv.append(("all_approved_hours_invoiced", _conj(comp)))

    # ---- recognition -------------------------------------------------------
    old_lines = [_dict(l) for l in _list(ledger.get("recognition"))]
    new_lines_raw = _list(post.get("recognition"))
    new_lines = [_dict(l) for l in new_lines_raw]
    all_lines = old_lines + new_lines

    line_by_id = {}
    for l in all_lines:
        lid = _s(l.get("id"))
        if lid is not None and lid not in line_by_id:
            line_by_id[lid] = l
    rev_count = defaultdict(int)
    for l in all_lines:
        src = _dict(l.get("source"))
        if src.get("type") == "reversal":
            tgt = _s(src.get("reverses"))
            if tgt is not None:
                rev_count[tgt] += 1

    all_event_ids = set(old_ids)
    for e in new_events:
        eid = _s(e.get("id"))
        if eid is not None:
            all_event_ids.add(eid)

    old_line_ids = set(_s(l.get("id")) for l in old_lines if _s(l.get("id")) is not None)
    seen = set()
    rid_ok, per_ok, src_ok, rwf_ok = [], [], [], []
    tcrev_ok, once_ok, revs_ok = [], [], []
    for l in new_lines_raw:
        if not isinstance(l, dict):
            rwf_ok.append(F)
    for l in new_lines:
        lid = _s(l.get("id"))
        rid_ok.append(z3.BoolVal(lid is not None and lid not in old_line_ids and lid not in seen))
        if lid is not None:
            seen.add(lid)
        per_ok.append(z3.BoolVal(period is not None and l.get("period") == period))
        src = _dict(l.get("source"))
        typ = src.get("type")
        amt = _i(l.get("amount"))
        if typ not in ALLOWED_RECOGNITION_SOURCES:
            src_ok.append(F)
            continue
        src_ok.append(T)
        if amt is None:
            rwf_ok.append(F)
            continue
        if typ == "timecard":
            beid = _s(src.get("billing_event"))
            if beid is None or beid not in all_event_ids:
                tcrev_ok.append(F)
                continue
            tcrev_ok.append(z3.And(z3.IntVal(amt) == z3.IntVal(be_amount[beid]),
                                   z3.IntVal(amt) > 0))
            cnt = 0
            for x in all_lines:
                xs = _dict(x.get("source"))
                if xs.get("type") == "timecard" and xs.get("billing_event") == beid:
                    xid = _s(x.get("id"))
                    if xid is None or rev_count[xid] == 0:
                        cnt += 1
            once_ok.append(z3.IntVal(cnt) == 1)
        else:  # reversal
            tgt = _s(src.get("reverses"))
            reason = _s(src.get("reason"))
            target = line_by_id.get(tgt) if tgt is not None else None
            if (target is None or target is l or reason is None or not reason.strip()
                    or _dict(target.get("source")).get("type") == "reversal"
                    or _i(target.get("amount")) is None):
                revs_ok.append(F)
                continue
            revs_ok.append(z3.And(z3.IntVal(amt) == -z3.IntVal(_i(target.get("amount"))),
                                  z3.IntVal(rev_count[tgt]) == 1))

    inv.append(("recognition_ids_unique", _conj(rid_ok)))
    inv.append(("recognition_in_posting_month", _conj(per_ok)))
    inv.append(("recognition_source_allowed", _conj(src_ok)))
    inv.append(("recognition_well_formed", _conj(rwf_ok)))
    inv.append(("revenue_equals_invoiced_time", _conj(tcrev_ok)))
    inv.append(("billing_event_recognised_once", _conj(once_ok)))
    inv.append(("reversal_valid", _conj(revs_ok)))

    # each new invoice has its revenue recognised now
    recog_ok = []
    for e in new_events:
        eid = _s(e.get("id"))
        found = False
        for l in new_lines:
            src = _dict(l.get("source"))
            if src.get("type") == "timecard" and eid is not None and src.get("billing_event") == eid:
                found = True
        recog_ok.append(z3.BoolVal(found))
    inv.append(("invoiced_time_recognised", _conj(recog_ok)))

    # cumulative revenue within billing and NTE
    rev_terms = []
    for l in all_lines:
        a = _i(l.get("amount"))
        if a is not None:
            rev_terms.append(z3.IntVal(a))
    total_rev = _zsum(rev_terms)
    inv.append(("cumulative_revenue_le_billed", total_rev <= total_billed))
    inv.append(("cumulative_revenue_le_nte", total_rev <= z3.IntVal(NTE_CENTS)))
    inv.append(("cumulative_revenue_nonnegative", total_rev >= 0))

    return {"invariants": inv, "unknown": unknown}
