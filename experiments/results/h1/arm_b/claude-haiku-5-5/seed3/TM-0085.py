import calendar
import datetime
from collections import Counter

import z3

TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)
CO1_EFFECTIVE = datetime.date(2025, 11, 25)

# Hourly rates in integer cents per hour. Base rates apply before CO1; CO1 rates apply
# to work performed on or after its effective date.
RATES_BASE_CENTS = {
    "Solution Architect": 29000,
    "Senior Consultant": 24500,
    "Project Coordinator": 12000,
}
RATES_CO1_CENTS = {
    "Solution Architect": 30500,
    "Senior Consultant": 27000,
    "Project Coordinator": 13000,
}
NTE_CENTS = 56700000  # $567,000 cap on hourly fees

ALLOWED_ITEM_CATEGORIES = ("Timecard",)
ALLOWED_RECOG_SOURCES = ("timecard", "reversal")


def _date(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    try:
        return int(x)
    except Exception:
        return None


def _hours7(seq):
    if not isinstance(seq, list) or len(seq) != 7:
        return None
    out = []
    for x in seq:
        v = _int(x)
        if v is None:
            return None
        out.append(v)
    return out


def _list(x):
    if not isinstance(x, list):
        return []
    return [e for e in x if isinstance(e, dict)]


def _src(line):
    s = line.get("source")
    return s if isinstance(s, dict) else {}


def _rate(role, day):
    if day is None or role not in RATES_BASE_CENTS:
        return None
    return RATES_CO1_CENTS[role] if day >= CO1_EFFECTIVE else RATES_BASE_CENTS[role]


def _zsum(xs):
    return z3.Sum(xs) if xs else z3.IntVal(0)


def _and(xs):
    return z3.And(xs) if xs else z3.BoolVal(True)


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    unknown = []
    invariants = []

    asof = _date(action.get("as_of"))
    cutoff = min(asof, TERM_END) if asof else TERM_START
    asof_month = f"{asof.year:04d}-{asof.month:02d}" if asof else None

    assignments = {}
    for a in _list(history.get("assignments")):
        assignments[a.get("id")] = a
    timecards = {}
    for t in _list(history.get("timecards")):
        timecards[t.get("id")] = t

    def role_of(tc):
        a = assignments.get(tc.get("assignment"))
        return a.get("role") if a else None

    l_events = _list(ledger.get("billing_events"))
    p_events = _list(post.get("billing_events"))
    l_recog = _list(ledger.get("recognition"))
    p_recog = _list(post.get("recognition"))
    all_events = l_events + p_events
    all_recog = l_recog + p_recog
    event_by_id = {}
    for ev in all_events:
        event_by_id[ev.get("id")] = ev
    line_map = {}
    for ln in all_recog:
        line_map[ln.get("id")] = ln

    # ---- Earned value of approved, billable, in-term hours up to as_of ----
    earned = 0
    for tid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = _hours7(tc.get("hours_q"))
        if ws is None or hrs is None:
            unknown.append(f"timecard {tid}: malformed dates or hours; earned value unverified")
            continue
        role = role_of(tc)
        flagged = False
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if TERM_START <= day <= cutoff and hrs[i] > 0:
                r = _rate(role, day)
                if r is None:
                    if not flagged:
                        unknown.append(
                            f"timecard {tid}: role {role!r} has no contract rate; "
                            "earned value and billing unresolved")
                        flagged = True
                    continue
                earned += hrs[i] * r // 4

    # ---- Billed quantities across ledger and posting ----
    billed_hours = {}
    billed_by_event = Counter()
    billed_amt_z = []
    billed_total_py = 0
    for ev in all_events:
        eid = ev.get("id")
        for it in _list(ev.get("items")):
            if it.get("category") != "Timecard":
                continue
            amt = _int(it.get("amount"))
            amt = amt if amt is not None else 0
            tid = it.get("timecard")
            ih = _hours7(it.get("hours_q"))
            if ih is not None:
                for i, h in enumerate(ih):
                    billed_hours[(tid, i)] = billed_hours.get((tid, i), 0) + h
            billed_by_event[eid] += amt
            billed_total_py += amt
            billed_amt_z.append(z3.IntVal(amt))

    # ---- Billing event checks on the posting ----
    date_ok = []
    cat_ok = []
    for ev in p_events:
        d = _date(ev.get("date"))
        date_ok.append(z3.BoolVal(asof is not None and d == asof and _is_month_end(asof)))
        for it in _list(ev.get("items")):
            cat_ok.append(z3.BoolVal(it.get("category") in ALLOWED_ITEM_CATEGORIES))
    invariants.append(("post_billing_dated_on_as_of_month_end", _and(date_ok)))
    invariants.append(("post_item_category_is_contracted", _and(cat_ok)))

    ev_ids = [e.get("id") for e in all_events]
    invariants.append(("billing_event_ids_unique",
                       z3.BoolVal(len(set(map(str, ev_ids))) == len(ev_ids))))
    rl_ids = [l.get("id") for l in all_recog]
    invariants.append(("recognition_line_ids_unique",
                       z3.BoolVal(len(set(map(str, rl_ids))) == len(rl_ids))))

    # ---- Per-item checks on posted timecard items ----
    ok_tc_list, window_list, hours_list, rate_list, amount_list = [], [], [], [], []
    for ev in p_events:
        for it in _list(ev.get("items")):
            if it.get("category") != "Timecard":
                continue
            tid = it.get("timecard")
            tc = timecards.get(tid)
            ok_tc = (tc is not None and tc.get("status") == "Approved"
                     and tc.get("billable") is True)
            ws = _date(tc.get("week_start")) if tc else None
            thrs = _hours7(tc.get("hours_q")) if tc else None
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            ih = _hours7(it.get("hours_q"))
            amt = _int(it.get("amount"))
            rate = _int(it.get("rate"))
            role = role_of(tc) if tc else None
            window = (wf is not None and wt is not None and wf <= wt
                      and TERM_START <= wf and wt <= cutoff and asof is not None)
            good = ok_tc and ws is not None and thrs is not None and ih is not None
            exp = 0
            hours_ok = True
            rates_ok = True
            if good:
                for i in range(7):
                    h = ih[i]
                    if h == 0:
                        continue
                    day = ws + datetime.timedelta(days=i)
                    if h < 0 or h > thrs[i] or wf is None or wt is None \
                            or not (wf <= day <= wt):
                        hours_ok = False
                        continue
                    r = _rate(role, day)
                    if r is None:
                        rates_ok = False
                        hours_ok = False
                        continue
                    if rate != r:
                        rates_ok = False
                    exp += h * r // 4
            ok_tc_list.append(z3.BoolVal(bool(ok_tc)))
            window_list.append(z3.BoolVal(bool(window)))
            hours_list.append(z3.BoolVal(bool(good and hours_ok)))
            rate_list.append(z3.BoolVal(bool(good and rates_ok)))
            amount_list.append(z3.And(
                z3.BoolVal(bool(good and hours_ok and amt is not None)),
                z3.IntVal(amt if amt is not None else 0) == z3.IntVal(exp)))

    invariants.append(("post_items_reference_approved_billable_timecards", _and(ok_tc_list)))
    invariants.append(("post_item_work_dates_in_term_and_by_as_of", _and(window_list)))
    invariants.append(("post_item_hours_within_timecard_and_work_dates", _and(hours_list)))
    invariants.append(("post_item_rate_is_role_rate_on_work_day", _and(rate_list)))
    invariants.append(("post_item_amount_is_hours_times_rate", _and(amount_list)))

    # ---- No timecard hour billed more than once ----
    cap_list = []
    for (tid, i), h in billed_hours.items():
        tc = timecards.get(tid)
        thrs = _hours7(tc.get("hours_q")) if tc else None
        if thrs is None:
            cap_list.append(z3.BoolVal(False))
            continue
        cap_list.append(z3.IntVal(h) <= z3.IntVal(thrs[i]))
    invariants.append(("timecard_hours_not_billed_more_than_once", _and(cap_list)))

    # ---- Not-to-exceed and completeness of hourly billing ----
    invariants.append(("hourly_fees_within_not_to_exceed",
                       _zsum(billed_amt_z) <= z3.IntVal(NTE_CENTS)))
    target = min(earned, NTE_CENTS)
    invariants.append(("billed_fees_equal_earned_up_to_not_to_exceed",
                       _zsum(billed_amt_z) == z3.IntVal(target)))

    # ---- Recognition checks ----
    kind_ok, period_ok, tc_month_ok, amt_int_ok = [], [], [], []
    for ln in p_recog:
        s = _src(ln)
        kind_ok.append(z3.BoolVal(s.get("type") in ALLOWED_RECOG_SOURCES))
        period_ok.append(z3.BoolVal(asof_month is not None and ln.get("period") == asof_month))
        amt_int_ok.append(z3.BoolVal(_int(ln.get("amount")) is not None))
        if s.get("type") == "timecard":
            ev = event_by_id.get(s.get("billing_event"))
            ed = _date(ev.get("date")) if ev else None
            em = f"{ed.year:04d}-{ed.month:02d}" if ed else None
            tc_month_ok.append(z3.BoolVal(em is not None and em == ln.get("period")))
    invariants.append(("post_recognition_source_is_contracted", _and(kind_ok)))
    invariants.append(("post_recognition_in_as_of_period", _and(period_ok)))
    invariants.append(("post_timecard_recognition_in_invoice_month", _and(tc_month_ok)))
    invariants.append(("post_recognition_amounts_are_integer_cents", _and(amt_int_ok)))

    refs = Counter()
    for ln in all_recog:
        s = _src(ln)
        if s.get("type") == "reversal":
            refs[s.get("reverses")] += 1
    rev_list = []
    for ln in p_recog:
        s = _src(ln)
        if s.get("type") != "reversal":
            continue
        tgt = line_map.get(s.get("reverses"))
        amt = _int(ln.get("amount"))
        tamt = _int(tgt.get("amount")) if tgt else None
        reason = s.get("reason")
        ok = (tgt is not None and _src(tgt).get("type") != "reversal"
              and amt is not None and tamt is not None
              and ln.get("id") != s.get("reverses")
              and refs[s.get("reverses")] == 1
              and isinstance(reason, str) and reason.strip() != "")
        rev_list.append(z3.And(
            z3.BoolVal(bool(ok)),
            z3.IntVal(amt if amt is not None else 0)
            == z3.IntVal(-(tamt if tamt is not None else 0))))
    invariants.append(("post_reversal_is_explicit_supported_and_exact", _and(rev_list)))

    # Recognition equals invoiced time, per billing event.
    contrib = Counter()
    for ln in all_recog:
        s = _src(ln)
        amt = _int(ln.get("amount"))
        amt = amt if amt is not None else 0
        if s.get("type") == "timecard":
            contrib[s.get("billing_event")] += amt
        elif s.get("type") == "reversal":
            tgt = line_map.get(s.get("reverses"))
            if tgt and _src(tgt).get("type") == "timecard":
                contrib[_src(tgt).get("billing_event")] += amt
    per_event = []
    for eid in set(billed_by_event.keys()) | set(contrib.keys()):
        per_event.append(z3.IntVal(contrib.get(eid, 0)) == z3.IntVal(billed_by_event.get(eid, 0)))
    invariants.append(("recognition_equals_invoiced_time_per_event", _and(per_event)))

    # Cumulative recognition within the transaction price and non-negative.
    rec_amts = []
    for ln in all_recog:
        a = _int(ln.get("amount"))
        rec_amts.append(z3.IntVal(a if a is not None else 0))
    total_rec = _zsum(rec_amts)
    invariants.append(("recognized_within_transaction_price",
                       total_rec <= z3.IntVal(NTE_CENTS)))
    invariants.append(("cumulative_recognition_not_negative",
                       total_rec >= z3.IntVal(0)))

    return {"invariants": invariants, "unknown": unknown}
