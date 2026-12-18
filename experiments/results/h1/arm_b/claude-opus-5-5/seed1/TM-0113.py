import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration
# Northlake Consulting Group, LLC -> Pinecrest Mutual Insurance Company
# SOW (Time and Materials) dated 2026-02-02, with Change Orders No. 1 and 2
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 2, 9)
TERM_END = datetime.date(2026, 6, 4)

CO1_EFFECTIVE = datetime.date(2026, 3, 13)
CO2_EFFECTIVE = datetime.date(2026, 5, 20)

NTE_CENTS = 35_600_000            # $356,000 not-to-exceed on hourly fees (never raised)
DISCOUNT_THRESHOLD_Q = 1370 * 4   # 1370 invoiced hours, in quarter-hours
DISCOUNT_PCT = 5                  # rate less 5%, rounded down to a whole dollar
MAX_QUARTER_COST = 31500 // 4     # one quarter-hour at the highest rate

# Rate schedule (cents/hour) by role: list of (effective_from, rate).
# CO1 clause 1 sets Senior Consultant to $225 and prevails over any later CO
# unless that CO expressly overrides it. CO2 does not, so CO2's $240 Senior
# Consultant rate does NOT apply. CO2's Business Analyst rate ($145) applies.
RATE_SCHEDULE = {
    "Engagement Manager": [(None, 31500)],
    "Senior Consultant": [(None, 21000), (CO1_EFFECTIVE, 22500)],
    "Consultant": [(None, 18000), (CO1_EFFECTIVE, 18500)],
    "Business Analyst": [(None, 13000), (CO1_EFFECTIVE, 13500), (CO2_EFFECTIVE, 14500)],
    "Project Coordinator": [(None, 12000)],
}

ALLOWED_REC_SOURCES = ("timecard", "reversal")


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _rate_for(role, d):
    sched = RATE_SCHEDULE.get(role)
    if sched is None or d is None:
        return None
    r = None
    for start, rate in sched:
        if start is None or d >= start:
            r = rate
    return r


def _disc(rate_cents):
    dollars = rate_cents // 100
    return (dollars * (100 - DISCOUNT_PCT)) // 100 * 100


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    inv = []
    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    month_end = calendar.monthrange(as_of.year, as_of.month)[1]
    period_str = "%04d-%02d" % (as_of.year, as_of.month)

    # ---- history ---------------------------------------------------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in _lst(history.get("timecards")):
        if not isinstance(t, dict) or not isinstance(t.get("id"), str):
            continue
        ws = _pdate(t.get("week_start"))
        if ws is None or ws > as_of:
            continue
        hrs = t.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7 or not all(_is_int(h) and h >= 0 for h in hrs):
            continue
        timecards[t["id"]] = t

    def tc_role(t):
        a = assignments.get(t.get("assignment"))
        if a is None:
            return None
        return a.get("role")

    def tc_eligible(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    # ---- billing ---------------------------------------------------------
    prior_events = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    posted_events_raw = _lst(post.get("billing_events"))

    event_ids_prior = [e.get("id") for e in prior_events]
    cond_event_shape = []
    cond_event_date = []
    cond_category = []
    cond_tc_valid = []
    cond_hours = []
    cond_amount = []
    cond_rate = []
    cond_term = []
    cond_partial = []
    partial_flags = []

    cum_q = 0
    total_billed = 0
    posted_billed = 0
    billed = defaultdict(int)          # (tc_id, day_index) -> quarters billed
    touched_days = set()
    event_sum = {}                     # event id -> timecard item total

    cond_event_date.append(z3.BoolVal(as_of.day == month_end))

    def process_item(it, posted):
        nonlocal cum_q, total_billed, posted_billed
        if not isinstance(it, dict):
            if posted:
                cond_category.append(z3.BoolVal(False))
            return 0
        cat = it.get("category")
        if cat != "Timecard":
            if posted:
                cond_category.append(z3.BoolVal(False))
            else:
                amt = it.get("amount")
                if _is_int(amt):
                    total_billed += 0  # non-hourly items not part of hourly fees
            return 0
        tcid = it.get("timecard")
        hq = it.get("hours_q")
        rate = it.get("rate")
        amt = it.get("amount")
        wf = _pdate(it.get("work_from"))
        wt = _pdate(it.get("work_to"))
        t = timecards.get(tcid) if isinstance(tcid, str) else None

        if not posted:
            # Prior items: just update running state from what was posted.
            if t is not None and wf is not None and wt is not None and _is_int(hq):
                ws = _pdate(t.get("week_start"))
                rem = hq
                for i in range(7):
                    d = ws + datetime.timedelta(days=i)
                    if wf <= d <= wt and rem > 0:
                        take = min(t["hours_q"][i], rem)
                        billed[(tcid, i)] += take
                        rem -= take
            if _is_int(hq):
                cum_q += hq
            a = amt if _is_int(amt) else 0
            total_billed += a
            return a

        # ---- posted timecard item ----
        ok_types = (_is_int(hq) and hq > 0 and _is_int(rate) and rate > 0
                    and _is_int(amt) and amt >= 0 and wf is not None and wt is not None)
        if not ok_types:
            cond_tc_valid.append(z3.BoolVal(False))
            if _is_int(amt):
                total_billed += amt
                posted_billed += amt
            if _is_int(hq):
                cum_q += hq
            return amt if _is_int(amt) else 0
        valid = t is not None
        role = tc_role(t) if t is not None else None
        valid = valid and tc_eligible(t) and role in RATE_SCHEDULE
        cond_tc_valid.append(z3.BoolVal(bool(valid)))
        if t is None:
            total_billed += amt
            posted_billed += amt
            cum_q += hq
            return amt
        ws = _pdate(t.get("week_start"))
        we = ws + datetime.timedelta(days=6)
        cond_tc_valid.append(z3.BoolVal(ws <= wf <= wt <= we))

        range_sum = 0
        alloc = []
        rem = hq
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if wf <= d <= wt:
                h = t["hours_q"][i]
                range_sum += h
                take = min(h, rem)
                rem -= take
                if take > 0:
                    alloc.append((i, d, take))
        cond_hours.append(z3.IntVal(hq) <= z3.IntVal(range_sum))
        if hq < range_sum:
            partial_flags.append(True)

        # term and timing for every day actually billed
        for i, d, take in alloc:
            cond_term.append(z3.BoolVal(TERM_START <= d <= TERM_END and d <= as_of))
            billed[(tcid, i)] += take
            touched_days.add((tcid, i))

        # expected amount with rate by day and volume discount
        expected = 0
        rates_used = set()
        P = cum_q
        rate_ok = True
        for i, d, take in alloc:
            r = _rate_for(role, d)
            if r is None:
                rate_ok = False
                break
            dr = _disc(r)
            full = max(0, min(take, DISCOUNT_THRESHOLD_Q - P))
            dq = take - full
            expected += full * r // 4 + dq * dr // 4
            if full > 0:
                rates_used.add(r)
            if dq > 0:
                rates_used.add(dr)
            P += take
        if not rate_ok:
            cond_amount.append(z3.BoolVal(False))
        else:
            cond_amount.append(_eq(amt, expected))
            if len(rates_used) == 1:
                cond_rate.append(_eq(rate, next(iter(rates_used))))
        cum_q += hq
        total_billed += amt
        posted_billed += amt
        return amt

    for e in prior_events:
        s = 0
        for it in _lst(e.get("items")):
            s += process_item(it, False)
        if isinstance(e.get("id"), str):
            event_sum[e["id"]] = event_sum.get(e["id"], 0) + s

    posted_event_ids = []
    for e in posted_events_raw:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not isinstance(e.get("items"), list):
            cond_event_shape.append(z3.BoolVal(False))
            continue
        eid = e["id"]
        cond_event_shape.append(z3.BoolVal(eid not in event_ids_prior and eid not in posted_event_ids))
        posted_event_ids.append(eid)
        ed = _pdate(e.get("date"))
        cond_event_date.append(z3.BoolVal(ed is not None and ed == as_of))
        s = 0
        for it in e["items"]:
            s += process_item(it, True)
        event_sum[eid] = event_sum.get(eid, 0) + s

    # duplicates: no timecard day billed beyond its hours
    cond_dup = []
    for (tcid, i) in sorted(touched_days):
        t = timecards.get(tcid)
        if t is not None:
            cond_dup.append(z3.IntVal(billed[(tcid, i)]) <= z3.IntVal(t["hours_q"][i]))

    remaining_cap = NTE_CENTS - total_billed
    # partial billing of a timecard range allowed only where the NTE is reached
    for _ in partial_flags:
        cond_partial.append(z3.IntVal(remaining_cap) < z3.IntVal(MAX_QUARTER_COST))

    cond_nte = [z3.Or(z3.IntVal(total_billed) <= z3.IntVal(NTE_CENTS),
                      z3.IntVal(posted_billed) == z3.IntVal(0))]

    # completeness: approved billable hours to date must be invoiced (up to NTE)
    cond_complete = []
    for tcid, t in sorted(timecards.items()):
        if not tc_eligible(t):
            continue
        role = tc_role(t)
        if role not in RATE_SCHEDULE:
            continue
        ws = _pdate(t.get("week_start"))
        unbilled_q = 0
        cost = 0
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if not (TERM_START <= d <= TERM_END and d <= as_of):
                continue
            u = t["hours_q"][i] - billed[(tcid, i)]
            if u > 0:
                unbilled_q += u
                cost += u * _rate_for(role, d) // 4
        if unbilled_q > 0:
            cond_complete.append(z3.IntVal(cost) > z3.IntVal(remaining_cap))

    # ---- recognition -----------------------------------------------------
    prior_rec = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    posted_rec_raw = _lst(post.get("recognition"))
    lines = {}
    for r in prior_rec:
        if isinstance(r.get("id"), str):
            lines[r["id"]] = r
    cond_rec_shape = []
    cond_rec_period = []
    cond_rec_source = []
    cond_reversal = []
    posted_lines = []
    for r in posted_rec_raw:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not _is_int(r.get("amount")):
            cond_rec_shape.append(z3.BoolVal(False))
            continue
        cond_rec_shape.append(z3.BoolVal(r["id"] not in lines))
        lines[r["id"]] = r
        posted_lines.append(r)

    def line_event(r, depth=0):
        src = _dct(r.get("source"))
        if src.get("type") == "timecard":
            return src.get("billing_event")
        if src.get("type") == "reversal" and depth < 5:
            o = lines.get(src.get("reverses"))
            if o is not None:
                return line_event(o, depth + 1)
        return None

    reversal_counts = defaultdict(int)
    for r in list(lines.values()):
        src = _dct(r.get("source"))
        if src.get("type") == "reversal":
            reversal_counts[src.get("reverses")] += 1

    events_to_check = set(posted_event_ids)
    for r in posted_lines:
        cond_rec_period.append(z3.BoolVal(r.get("period") == period_str))
        src = _dct(r.get("source"))
        st = src.get("type")
        if st not in ALLOWED_REC_SOURCES:
            cond_rec_source.append(z3.BoolVal(False))
            continue
        if st == "timecard":
            be = src.get("billing_event")
            cond_rec_source.append(z3.BoolVal(isinstance(be, str) and be in event_sum))
            cond_rec_source.append(z3.IntVal(r["amount"]) > z3.IntVal(0))
            if isinstance(be, str):
                events_to_check.add(be)
        else:
            orig = lines.get(src.get("reverses"))
            ok = (orig is not None and orig is not r and _is_int(orig.get("amount"))
                  and _dct(orig.get("source")).get("type") != "reversal"
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
            cond_reversal.append(z3.BoolVal(bool(ok)))
            if ok:
                cond_reversal.append(_eq(r["amount"], -orig["amount"]))
                cond_reversal.append(z3.IntVal(reversal_counts[src.get("reverses")]) <= z3.IntVal(1))
                ev = line_event(orig)
                if isinstance(ev, str):
                    events_to_check.add(ev)

    net = defaultdict(int)
    for r in lines.values():
        ev = line_event(r)
        if isinstance(ev, str) and _is_int(r.get("amount")):
            net[ev] += r["amount"]
    cond_rec_match = []
    for ev in sorted(events_to_check):
        cond_rec_match.append(_eq(net[ev], event_sum.get(ev, 0)))

    inv = [
        ("billing events well-formed and unique", _all(cond_event_shape)),
        ("invoice dated on month-end as_of", _all(cond_event_date)),
        ("only timecard items allowed", _all(cond_category)),
        ("timecard approved, billable, known role, dates in week", _all(cond_tc_valid)),
        ("work dated within term and not after as_of", _all(cond_term)),
        ("hours match timecard", _all(cond_hours)),
        ("partial billing only at NTE", _all(cond_partial)),
        ("amount at role rate by work date with volume discount", _all(cond_amount)),
        ("rate field matches applicable rate", _all(cond_rate)),
        ("no duplicate billing of timecard hours", _all(cond_dup)),
        ("not-to-exceed $356,000", _all(cond_nte)),
        ("all approved billable hours invoiced", _all(cond_complete)),
        ("recognition lines well-formed and unique", _all(cond_rec_shape)),
        ("recognition in as_of period", _all(cond_rec_period)),
        ("recognition source allowed", _all(cond_rec_source)),
        ("reversals explicit and supported", _all(cond_reversal)),
        ("revenue equals invoiced fees per billing event", _all(cond_rec_match)),
    ]
    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
