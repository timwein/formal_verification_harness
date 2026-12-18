import datetime
import calendar
import z3

# ---- Contract constants (SOW Time and Materials + Change Order No. 1) ----
NTE_CENTS = 54300000                      # $543,000 Not-to-Exceed
TERM_START = datetime.date(2025, 11, 24)
TERM_END = datetime.date(2026, 6, 29)
CO1_EFFECTIVE = datetime.date(2026, 1, 7)
RATES_BASE = {                            # dollars per hour
    "Engagement Manager": 280,
    "Senior Consultant": 240,
    "Project Coordinator": 100,
}
RATES_CO1 = {                             # from CO1 effective date
    "Engagement Manager": 295,
    "Senior Consultant": 240,
    "Project Coordinator": 110,
}
ALLOWED_BILLING_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}
BILLABLE_STATUS = "Approved"
ONE_DAY = datetime.timedelta(days=1)
# amount (cents) = hours_q * rate_dollars * 100 / 4 = hours_q * rate * 25
CENTS_PER_QUARTER_HOUR_PER_DOLLAR = 25

INVARIANT_NAMES = [
    "billing_categories_allowed",
    "timecard_approved_billable",
    "work_dates_valid",
    "assignment_window_and_rated_role",
    "item_hours_match_timecard",
    "item_rate_matches_contract",
    "item_amount_matches_hours_and_rate",
    "hours_not_billed_twice",
    "billing_event_dated_month_end_as_of",
    "billing_event_ids_unique",
    "billed_total_within_not_to_exceed",
    "recognition_sources_allowed",
    "recognition_ids_unique",
    "recognition_amounts_well_formed",
    "timecard_recognition_matches_billing",
    "timecard_recognition_period_matches_invoice",
    "reversal_valid",
    "recognized_total_within_not_to_exceed",
]


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _valid_period(p):
    if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
        return False
    if not (p[:4].isdigit() and p[5:].isdigit()):
        return False
    return 1 <= int(p[5:]) <= 12


def _month(d):
    if d is None:
        return None
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _rate_for(role, day):
    if not isinstance(role, str):
        return None
    table = RATES_CO1 if day >= CO1_EFFECTIVE else RATES_BASE
    return table.get(role)


def _items(ev):
    raw = ev.get("items") if isinstance(ev.get("items"), list) else []
    return [x if isinstance(x, dict) else {} for x in raw]


def _dicts(seq):
    return [x if isinstance(x, dict) else {} for x in (seq if isinstance(seq, list) else [])]


def _index(seq):
    out = {}
    for x in _dicts(seq):
        k = x.get("id")
        if isinstance(k, str) and k not in out:
            out[k] = x
    return out


def _in(x, s):
    return isinstance(x, str) and x in s


def _eqz(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(*lst)


def _item_hours(it, timecards):
    """Return [(date, hours)] for the item's range, or None if it cannot be matched."""
    tid = it.get("timecard")
    tc = timecards.get(tid) if isinstance(tid, str) else None
    wf = _date(it.get("work_from"))
    wt = _date(it.get("work_to"))
    if tc is None or wf is None or wt is None or wf > wt:
        return None
    ws = _date(tc.get("week_start"))
    hq = tc.get("hours_q")
    if ws is None or not isinstance(hq, list) or len(hq) != 7:
        return None
    if (wf - ws).days < 0 or (wt - ws).days > 6:
        return None
    out = []
    d = wf
    while d <= wt:
        h = _int(hq[(d - ws).days])
        if h is None or h < 0:
            return None
        out.append((d, h))
        d += ONE_DAY
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = _date(action.get("as_of"))
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    conds = {n: [] for n in INVARIANT_NAMES}

    def req(name, ok):
        conds[name].append(z3.BoolVal(bool(ok)))

    def req_z(name, expr):
        conds[name].append(expr)

    timecards = _index(history.get("timecards"))
    assignments = _index(history.get("assignments"))
    l_events = _dicts(ledger.get("billing_events"))
    p_events = _dicts(post.get("billing_events"))
    l_lines = _dicts(ledger.get("recognition"))
    p_lines = _dicts(post.get("recognition"))
    all_events = l_events + p_events
    all_lines = l_lines + p_lines

    # ---- Billing event identity and timing ----
    ev_ids = [e.get("id") for e in all_events]
    for e in all_events:
        req("billing_event_ids_unique", ev_ids.count(e.get("id")) == 1)

    for e in p_events:
        d = _date(e.get("date"))
        req("billing_event_dated_month_end_as_of",
            as_of is not None and d is not None and d == as_of and _is_month_end(as_of))

    # ---- Hours already billed (ledger first, then proposed) ----
    billed = set()
    for e in l_events:
        for it in _items(e):
            if it.get("category") == "Timecard":
                days = _item_hours(it, timecards)
                if days is not None:
                    for d, h in days:
                        if h > 0:
                            billed.add((it.get("timecard"), d))

    # ---- Proposed billing items ----
    for e in p_events:
        for it in _items(e):
            cat = it.get("category")
            if not _in(cat, ALLOWED_BILLING_CATEGORIES):
                req("billing_categories_allowed", False)
                continue
            req("billing_categories_allowed", True)

            tid = it.get("timecard")
            tc = timecards.get(tid) if isinstance(tid, str) else None
            req("timecard_approved_billable",
                tc is not None and tc.get("status") == BILLABLE_STATUS and tc.get("billable") is True)

            days = _item_hours(it, timecards)
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            req("work_dates_valid",
                wf is not None and wt is not None and wf <= wt
                and wf >= TERM_START and wt <= TERM_END
                and as_of is not None and wt <= as_of
                and days is not None)

            asg = None
            if tc is not None and isinstance(tc.get("assignment"), str):
                asg = assignments.get(tc.get("assignment"))
            role = asg.get("role") if asg is not None else None

            rates = []
            window_ok = days is not None and asg is not None
            if window_ok:
                start = _date(asg.get("start_date"))
                end = _date(asg.get("end_date"))
                for d, h in days:
                    if h > 0:
                        if (start is not None and d < start) or (end is not None and d > end):
                            window_ok = False
                        r = _rate_for(role, d)
                        if r is None:
                            window_ok = False
                        rates.append((h, r))
            req("assignment_window_and_rated_role", window_ok)

            # hours on the item match the timecard
            hsum = sum(h for _, h in days) if days is not None else None
            ih = it.get("hours_q")
            hours_ok = (days is not None and isinstance(ih, list)
                        and all(_int(x) is not None for x in ih)
                        and sum(ih) == hsum)
            req("item_hours_match_timecard", hours_ok)

            # rate: one contract rate across the item's worked days
            ir = _int(it.get("rate"))
            if not rates:
                rate_ok = days is not None
            else:
                common = {r for _, r in rates if r is not None}
                rate_ok = window_ok and len(common) == 1 and ir == next(iter(common))
            req("item_rate_matches_contract", rate_ok)

            # amount: exact hours times day rate
            amt = _int(it.get("amount"))
            expected = None
            if days is not None and window_ok:
                expected = sum(h * r * CENTS_PER_QUARTER_HOUR_PER_DOLLAR for h, r in rates)
            req_z("item_amount_matches_hours_and_rate", _eqz(amt, expected))

            # no hour billed twice
            if days is not None:
                dup = any((tid, d) in billed for d, h in days if h > 0)
                req("hours_not_billed_twice", not dup)
                for d, h in days:
                    if h > 0:
                        billed.add((tid, d))

    # ---- Not-to-exceed on billed fees (all events) ----
    total_billed = z3.IntVal(0)
    for e in all_events:
        for it in _items(e):
            a = _int(it.get("amount"))
            total_billed = total_billed + z3.IntVal(a if a is not None else 0)
    req_z("billed_total_within_not_to_exceed", total_billed <= z3.IntVal(NTE_CENTS))

    # ---- Recognition lines ----
    line_ids = [l.get("id") for l in all_lines]
    for l in p_lines:
        req("recognition_ids_unique", line_ids.count(l.get("id")) == 1)

    by_id = {}
    for l in all_lines:
        k = l.get("id")
        if isinstance(k, str):
            by_id.setdefault(k, l)

    ev_by_id = {}
    for e in all_events:
        k = e.get("id")
        if isinstance(k, str):
            ev_by_id.setdefault(k, e)

    rev_count = {}
    for l in all_lines:
        s = l.get("source") if isinstance(l.get("source"), dict) else {}
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            rev_count[s.get("reverses")] = rev_count.get(s.get("reverses"), 0) + 1

    for l in p_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        typ = src.get("type")
        amt = _int(l.get("amount"))
        period = l.get("period")
        if not _in(typ, ALLOWED_RECOGNITION_SOURCES):
            req("recognition_sources_allowed", False)
            req("recognition_amounts_well_formed", False)
            continue
        req("recognition_sources_allowed", True)

        if typ == "timecard":
            req("recognition_amounts_well_formed",
                amt is not None and amt > 0 and _valid_period(period))
            bid = src.get("billing_event")
            ev = ev_by_id.get(bid) if isinstance(bid, str) else None
            ed = _date(ev.get("date")) if ev is not None else None
            req("timecard_recognition_period_matches_invoice",
                ev is not None and ed is not None and period == _month(ed))
        else:  # reversal
            req("recognition_amounts_well_formed",
                amt is not None and amt < 0 and _valid_period(period))
            rv = src.get("reverses")
            tgt = by_id.get(rv) if isinstance(rv, str) else None
            tsrc = tgt.get("source") if tgt is not None and isinstance(tgt.get("source"), dict) else {}
            tamt = _int(tgt.get("amount")) if tgt is not None else None
            reason = src.get("reason")
            ok = (tgt is not None
                  and tsrc.get("type") != "reversal"
                  and tamt is not None and amt is not None and amt == -tamt
                  and isinstance(reason, str) and reason.strip() != ""
                  and as_of is not None and period == _month(as_of)
                  and rev_count.get(rv, 0) == 1)
            req("reversal_valid", ok)

    # ---- Timecard recognition equals billing per event ----
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        if src.get("type") == "timecard":
            bid = src.get("billing_event")
            if not (isinstance(bid, str) and bid in ev_by_id):
                req("timecard_recognition_matches_billing", False)

    billed_by_event = {}
    for k, e in ev_by_id.items():
        tot = 0
        for it in _items(e):
            if it.get("category") == "Timecard":
                a = _int(it.get("amount"))
                tot += a if a is not None else 0
        billed_by_event[k] = tot

    rec_by_event = {k: 0 for k in ev_by_id}
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        amt = _int(l.get("amount")) or 0
        if src.get("type") == "timecard":
            bid = src.get("billing_event")
            if isinstance(bid, str) and bid in rec_by_event:
                rec_by_event[bid] += amt
        elif src.get("type") == "reversal":
            rv = src.get("reverses")
            tgt = by_id.get(rv) if isinstance(rv, str) else None
            if tgt is not None:
                tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
                tb = tsrc.get("billing_event")
                if tsrc.get("type") == "timecard" and isinstance(tb, str) and tb in rec_by_event:
                    rec_by_event[tb] += amt

    for k in ev_by_id:
        req_z("timecard_recognition_matches_billing",
              _eqz(rec_by_event[k], billed_by_event[k]))

    # ---- Recognized total within not-to-exceed ----
    total_rec = z3.IntVal(0)
    for l in all_lines:
        a = _int(l.get("amount"))
        total_rec = total_rec + z3.IntVal(a if a is not None else 0)
    req_z("recognized_total_within_not_to_exceed", total_rec <= z3.IntVal(NTE_CENTS))

    invariants = [(n, _conj(conds[n])) for n in INVARIANT_NAMES]
    return {"invariants": invariants, "unknown": []}
