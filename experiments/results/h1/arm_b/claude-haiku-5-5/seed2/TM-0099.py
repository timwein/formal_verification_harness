import z3
import datetime
import calendar
import collections

# ---- Contract constants (Statement of Work, Change Order No. 1) ----
RATE_CENTS = {
    "Engagement Manager": 29000,   # $290/hour
    "Consultant": 19000,           # $190/hour
    "Senior Consultant": 19000,    # $190/hour
}
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)
NTE_BASE = 47700000               # $477,000 in cents
NTE_CO1 = 64900000                # $649,000 in cents, from Change Order No. 1
CO1_EFFECTIVE = datetime.date(2025, 9, 29)
ALLOWED_ITEM_CATEGORY = "Timecard"
ALLOWED_REC_SOURCES = ("timecard", "reversal")


def _nte(d):
    return NTE_CO1 if d >= CO1_EFFECTIVE else NTE_BASE


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _s(x):
    return x if isinstance(x, str) else None


def _lst(x):
    if not isinstance(x, list):
        return []
    return [v if isinstance(v, dict) else {} for v in x]


def _valid_hours(h):
    return isinstance(h, list) and len(h) == 7 and all(_int(v) is not None and v >= 0 for v in h)


def _hours_total(h):
    if isinstance(h, list):
        vals = [_int(v) for v in h]
        if any(v is None for v in vals):
            return None
        return sum(vals)
    return _int(h)


def _month_of(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _b(x):
    return z3.BoolVal(bool(x))


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _le(a, b):
    return z3.IntVal(int(a)) <= z3.IntVal(int(b))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of is a valid date", _b(False))], "unknown": []}

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    led_be = _lst(ledger.get("billing_events"))
    post_be = _lst(post.get("billing_events"))
    led_rec = _lst(ledger.get("recognition"))
    post_rec = _lst(post.get("recognition"))
    all_be = led_be + post_be
    all_rec = led_rec + post_rec
    n_led_rec = len(led_rec)

    timecards = {}
    for t in _lst(history.get("timecards")):
        k = _s(t.get("id"))
        if k is not None:
            timecards[k] = t
    assignments = {}
    for a in _lst(history.get("assignments")):
        k = _s(a.get("id"))
        if k is not None:
            assignments[k] = a

    def role_rate(tc):
        asg = assignments.get(_s(tc.get("assignment")))
        role = asg.get("role") if isinstance(asg, dict) else None
        return RATE_CENTS.get(role)

    # ---- Billing items ----
    disallowed_items = 0
    item_flags = []           # per timecard item validity
    billed_days = collections.Counter()
    tc_billed_total = 0
    ev_tc_total = []          # per billing event, sum of timecard item amounts
    ev_dates = []

    def check_tc_item(it):
        tid = _s(it.get("timecard"))
        tc = timecards.get(tid)
        amt = _int(it.get("amount"))
        if tc is None:
            return False, amt, []
        rate = role_rate(tc)
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if rate is None or ws is None or not _valid_hours(hrs):
            return False, amt, []
        ok = True
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            ok = False
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if wf is None or wt is None or wf > wt:
            return False, amt, []
        if wf < ws or wt > ws + datetime.timedelta(days=6):
            ok = False
        if wf < TERM_START or wt > TERM_END or wt > as_of:
            ok = False
        expected = 0
        days = []
        for k in range((wt - wf).days + 1):
            d = wf + datetime.timedelta(days=k)
            idx = (d - ws).days
            if 0 <= idx < 7:
                expected += hrs[idx]
                if hrs[idx] > 0:
                    days.append((tid, d.toordinal()))
            else:
                ok = False
        if _hours_total(it.get("hours_q")) != expected:
            ok = False
        if _int(it.get("rate")) != rate:
            ok = False
        if amt is None or amt * 4 != expected * rate:
            ok = False
        return ok, amt, days

    for ev in all_be:
        total = 0
        d = _d(ev.get("date"))
        ev_dates.append(d)
        for it in _lst(ev.get("items")):
            if it.get("category") != ALLOWED_ITEM_CATEGORY:
                disallowed_items += 1
                item_flags.append(False)
                continue
            ok, amt, days = check_tc_item(it)
            item_flags.append(ok)
            if amt is not None:
                total += amt
                tc_billed_total += amt
            for key in days:
                billed_days[key] += 1
        ev_tc_total.append(total)

    # ---- Amount due: approved, billable, in-term days up to as_of ----
    due_total = 0
    last_due_day = min(as_of, TERM_END)
    for tid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        rate = role_rate(tc)
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if rate is None or ws is None or not _valid_hours(hrs):
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= last_due_day:
                due_total += hrs[i] * rate // 4

    cap = _nte(as_of)

    # ---- Billing events: dates and ids ----
    event_date_ok = []
    for idx, ev in enumerate(all_be):
        d = ev_dates[idx]
        proposed = idx >= len(led_be)
        ok = (d is not None and _is_month_end(d) and d <= as_of
              and len(_lst(ev.get("items"))) > 0)
        if proposed and d is not None and d != as_of:
            ok = False
        event_date_ok.append(ok)
    be_ids = [repr(ev.get("id")) for ev in all_be]
    be_ids_unique = len(set(be_ids)) == len(be_ids)

    # Cumulative NTE at each invoice date
    nte_per_event = []
    for idx, ev in enumerate(all_be):
        d = ev_dates[idx]
        if d is None:
            nte_per_event.append((0, 0))
            continue
        cum = 0
        for j in range(len(all_be)):
            dj = ev_dates[j]
            if dj is not None and dj <= d:
                cum += ev_tc_total[j]
        nte_per_event.append((cum, _nte(d)))

    # ---- Recognition ----
    be_by_id = {}
    be_index_by_id = {}
    for idx, ev in enumerate(all_be):
        k = repr(ev.get("id"))
        if k not in be_by_id:
            be_by_id[k] = ev
            be_index_by_id[k] = idx
    rec_by_id = {}
    for rl in all_rec:
        k = repr(rl.get("id"))
        if k not in rec_by_id:
            rec_by_id[k] = rl
    rec_ids = [repr(rl.get("id")) for rl in all_rec]
    rec_ids_unique = len(set(rec_ids)) == len(rec_ids)

    source_ok = []
    line_ok = []
    tc_lines_per_event = collections.Counter()
    reversal_count = collections.Counter()
    net_recognized = 0
    as_of_period = _month_of(as_of)

    for idx, rl in enumerate(all_rec):
        proposed = idx >= n_led_rec
        src = rl.get("source") if isinstance(rl.get("source"), dict) else {}
        typ = src.get("type")
        amt = _int(rl.get("amount"))
        period = rl.get("period")
        if amt is not None:
            net_recognized += amt
        source_ok.append(typ in ALLOWED_REC_SOURCES)
        ok = amt is not None
        if typ == "timecard":
            bkey = repr(src.get("billing_event"))
            ev = be_by_id.get(bkey)
            if ev is None:
                ok = False
            else:
                ei = be_index_by_id[bkey]
                evd = ev_dates[ei]
                if evd is None or period != _month_of(evd):
                    ok = False
                if amt is None or amt != ev_tc_total[ei]:
                    ok = False
                tc_lines_per_event[bkey] += 1
        elif typ == "reversal":
            tkey = repr(src.get("reverses"))
            target = rec_by_id.get(tkey)
            if target is None or target is rl:
                ok = False
            else:
                tsrc = target.get("source") if isinstance(target.get("source"), dict) else {}
                tamt = _int(target.get("amount"))
                if tsrc.get("type") != "timecard" or tamt is None or amt is None or amt != -tamt:
                    ok = False
                reversal_count[tkey] += 1
            reason = src.get("reason")
            if not isinstance(reason, str) or reason.strip() == "":
                ok = False
        else:
            ok = False
        if proposed and period != as_of_period:
            ok = False
        line_ok.append(ok)

    # Each billing event recognised exactly once (timecard line)
    event_recognised_once = True
    for ev in all_be:
        k = repr(ev.get("id"))
        if tc_lines_per_event[k] != 1:
            event_recognised_once = False
    reversals_ok = all(reversal_count[k] <= 1 for k in reversal_count)

    # Reversed lines must be unique reversals: every reversal target checked above

    invariants = []

    invariants.append((
        "only contract billing categories and components (Timecard items only)",
        _eq(disallowed_items, 0)
    ))
    invariants.append((
        "billing event ids unique and events carry items",
        _b(be_ids_unique and all(event_date_ok) or (be_ids_unique and False) if False else (be_ids_unique and all(event_date_ok)))
    ))
    invariants.append((
        "billing events dated at month end, not after as_of, proposed on as_of",
        _b(all(event_date_ok))
    ))
    invariants.append((
        "timecard items match approved billable time in term, rate, hours and amount",
        _b(all(item_flags))
    ))
    invariants.append((
        "no approved hour billed twice",
        _eq(sum(1 for k, v in billed_days.items() if v > 1), 0)
    ))
    invariants.append((
        "billed fees equal approved billable time due through as_of, capped at not-to-exceed",
        _eq(tc_billed_total, min(due_total, cap))
    ))
    invariants.append((
        "cumulative billed fees within not-to-exceed at each invoice date",
        z3.And([_le(c, lim) for c, lim in nte_per_event]) if nte_per_event else _b(True)
    ))
    invariants.append((
        "recognition sources are contract sources",
        _b(all(source_ok))
    ))
    invariants.append((
        "recognition ids unique",
        _b(rec_ids_unique)
    ))
    invariants.append((
        "each billing event recognised once, in its month, at its billed amount",
        _b(event_recognised_once and all(line_ok))
    ))
    invariants.append((
        "reversals explicit, supported and not repeated",
        _b(reversals_ok)
    ))
    invariants.append((
        "cumulative recognition not above billed fees",
        _le(net_recognized, tc_billed_total)
    ))

    return {"invariants": invariants, "unknown": []}
