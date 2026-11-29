import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: CRM Consolidation Program
# Halcyon Wharf Partners, LLC -> Tidewater Plains Credit Union
# Time and Materials SOW dated 2025-11-17, with Change Orders 1 to 3
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Tidewater Plains Credit Union"
AGREEMENT_DATE = datetime.date(2025, 11, 17)
TERM_START = datetime.date(2025, 12, 1)
TERM_END = datetime.date(2026, 5, 4)

# Hourly rates in cents per hour, by role.
RATES = {
    "Solution Architect": 24500,
    "Senior Consultant": 22500,
    "QA Analyst": 12500,
}
MAX_QUARTER_HOUR_AMOUNT = max(RATES.values()) // 4  # 6125 cents

# Not-to-Exceed amount in cents. Each entry is (effective date, amount).
NTE_SCHEDULE = [
    (AGREEMENT_DATE, 26700000),               # original SOW: $267,000
    (datetime.date(2026, 1, 22), 34600000),   # CO1, signed 2026-01-13: $346,000
    (datetime.date(2026, 2, 24), 41300000),   # CO2, signed 2026-02-23: $413,000
    (datetime.date(2026, 3, 16), 47200000),   # CO3, signed 2026-03-16: $472,000
]

MONTHLY_MINIMUM = 4750000  # $47,500 per month during the Term
FIRST_TERM_MONTH = (2025, 12)
LAST_TERM_MONTH = (2026, 5)

ALLOWED_REC_SOURCES = ("timecard", "minimum_topup", "reversal")


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _nte_at(d):
    val = NTE_SCHEDULE[0][1]
    for eff, amt in NTE_SCHEDULE:
        if d is not None and eff <= d:
            val = amt
    return val


def _period_str(d):
    return "%04d-%02d" % (d.year, d.month)


def _check(history, ledger, action):
    I = z3.IntVal
    B = z3.BoolVal
    invs = {}
    order = []

    def add(name, expr):
        if isinstance(expr, bool):
            expr = B(expr)
        if name not in invs:
            invs[name] = []
            order.append(name)
        invs[name].append(expr)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    # ---------------- as_of ----------------
    as_of = _parse_date(action.get("as_of"))
    ok_asof = (as_of is not None and
               as_of.day == calendar.monthrange(as_of.year, as_of.month)[1])
    add("posting is dated at a month end", ok_asof)
    if as_of is None:
        as_of = datetime.date(1900, 1, 31)
    period = _period_str(as_of)
    nte = _nte_at(as_of)

    post = action.get("post")
    add("post is well formed", isinstance(post, dict))
    post = _dict(post)
    post_events_raw = _list(post.get("billing_events"))
    post_recs_raw = _list(post.get("recognition"))
    add("post entries are well formed",
        all(isinstance(e, dict) for e in post_events_raw) and
        all(isinstance(r, dict) for r in post_recs_raw))
    post_events = [e for e in post_events_raw if isinstance(e, dict)]
    post_recs = [r for r in post_recs_raw if isinstance(r, dict)]
    led_events = [e for e in _list(ledger.get("billing_events")) if isinstance(e, dict)]
    led_recs = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]

    # ---------------- history: timecards ----------------
    assign_role = {}
    for a in _list(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assign_role[a["id"]] = a.get("role")

    tcs = {}
    for t in _list(history.get("timecards")):
        if not isinstance(t, dict) or not isinstance(t.get("id"), str):
            continue
        ws = _parse_date(t.get("week_start"))
        hrs = t.get("hours_q")
        hrs = [(_int(h) or 0) for h in hrs][:7] if isinstance(hrs, list) else []
        while len(hrs) < 7:
            hrs.append(0)
        role = assign_role.get(t.get("assignment"))
        tcs[t["id"]] = {
            "ws": ws,
            "hours": hrs,
            "role": role,
            "eligible": (ws is not None and ws <= as_of and
                         t.get("status") == "Approved" and
                         t.get("billable") is True and
                         isinstance(role, str) and role in RATES),
        }

    def elig_days(tc):
        out = []
        if tc["ws"] is None or not tc["eligible"]:
            return out
        for i in range(7):
            d = tc["ws"] + datetime.timedelta(days=i)
            h = tc["hours"][i]
            if d <= as_of and TERM_START <= d <= TERM_END and h > 0:
                out.append((d, h))
        return out

    def hours_in_range(tc, a, b):
        return sum(h for d, h in elig_days(tc) if a <= d <= b)

    # ---------------- ledger billing summary ----------------
    led_event_ids = set()
    prior_total = 0
    prior_tc_hours = {}
    led_items_by_tc = {}
    ledger_has_month_event = False
    event_sums = {}  # id -> [timecard_sum, topup_sum, total]

    def item_amount(it):
        a = _int(it.get("amount"))
        return a if a is not None else 0

    for e in led_events:
        eid = e.get("id")
        if isinstance(eid, str):
            led_event_ids.add(eid)
        ed = _parse_date(e.get("date"))
        if ed is not None and ed.year == as_of.year and ed.month == as_of.month:
            ledger_has_month_event = True
        tcs_sum = 0
        top_sum = 0
        tot = 0
        for it in _list(e.get("items")):
            if not isinstance(it, dict):
                continue
            amt = item_amount(it)
            prior_total += amt
            tot += amt
            if it.get("category") == "Timecard":
                tcs_sum += amt
                tid = it.get("timecard")
                h = _int(it.get("hours_q")) or 0
                prior_tc_hours[tid] = prior_tc_hours.get(tid, 0) + h
                wf = _parse_date(it.get("work_from"))
                wt = _parse_date(it.get("work_to"))
                if wf is not None and wt is not None:
                    led_items_by_tc.setdefault(tid, []).append((wf, wt, h))
            elif (it.get("category") == "Miscellaneous Adjustment" and
                  it.get("component") == "minimum_topup"):
                top_sum += amt
        if isinstance(eid, str):
            event_sums[eid] = [tcs_sum, top_sum, tot]

    # ---------------- post billing events ----------------
    post_ids = []
    new_hourly = 0
    new_topup = 0
    new_total = 0
    post_items_by_tc = {}

    for e in post_events:
        eid = e.get("id")
        add("invoice id is new and unique",
            isinstance(eid, str) and eid not in led_event_ids and eid not in post_ids)
        if isinstance(eid, str):
            post_ids.append(eid)
        ed = _parse_date(e.get("date"))
        add("invoice is dated on the posting month end", ed is not None and ed == as_of)
        items_raw = e.get("items")
        add("invoice has items",
            isinstance(items_raw, list) and len(items_raw) > 0 and
            all(isinstance(it, dict) for it in items_raw))
        tcs_sum = 0
        top_sum = 0
        tot = 0
        for it in _list(items_raw):
            if not isinstance(it, dict):
                continue
            amt_raw = _int(it.get("amount"))
            amt = amt_raw if amt_raw is not None else 0
            tot += amt
            cat = it.get("category")
            if cat == "Timecard":
                tcs_sum += amt
                tid = it.get("timecard")
                tc = tcs.get(tid) if isinstance(tid, str) else None
                add("timecard item is for an approved billable timecard",
                    tc is not None and tc["eligible"])
                rate = _int(it.get("rate"))
                hrs = _int(it.get("hours_q"))
                if tc is not None and tc["role"] in RATES and rate is not None:
                    add("timecard item rate is the role rate",
                        I(rate) == I(RATES[tc["role"]]))
                else:
                    add("timecard item rate is the role rate", False)
                if rate is not None and hrs is not None and amt_raw is not None:
                    add("timecard item amount equals hours times rate",
                        z3.And(I(hrs) > I(0), I(amt_raw) * I(4) == I(hrs) * I(rate)))
                else:
                    add("timecard item amount equals hours times rate", False)
                wf = _parse_date(it.get("work_from"))
                wt = _parse_date(it.get("work_to"))
                ok_dates = (tc is not None and tc["ws"] is not None and
                            wf is not None and wt is not None and
                            tc["ws"] <= wf <= wt <= tc["ws"] + datetime.timedelta(days=6) and
                            wt <= as_of and wf >= TERM_START and wt <= TERM_END)
                add("timecard item work dates are within the week, the Term and the invoice date",
                    ok_dates)
                if ok_dates and hrs is not None:
                    add("timecard item hours do not exceed hours worked",
                        I(hrs) <= I(hours_in_range(tc, wf, wt)))
                    post_items_by_tc.setdefault(tid, []).append((wf, wt, hrs))
                else:
                    add("timecard item hours do not exceed hours worked", False)
                new_hourly += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                add("minimum top-up amount is positive",
                    amt_raw is not None and amt_raw > 0)
                top_sum += amt
                new_topup += amt
            else:
                add("only timecard and minimum top-up items are allowed", False)
        new_total += tot
        if isinstance(eid, str):
            event_sums[eid] = [tcs_sum, top_sum, tot]

    add("at most one invoice per month", not (ledger_has_month_event and len(post_events) > 0))

    # ---------------- no time billed twice ----------------
    for tid, pitems in post_items_by_tc.items():
        tc = tcs.get(tid)
        allitems = led_items_by_tc.get(tid, []) + pitems
        starts = sorted(set(x[0] for x in allitems))
        ends = sorted(set(x[1] for x in allitems))
        for s in starts:
            for en in ends:
                if s > en:
                    continue
                inside = sum(h for (a, b, h) in allitems if a >= s and b <= en)
                cap = hours_in_range(tc, s, en) if tc is not None else 0
                add("no time billed twice", I(inside) <= I(cap))

    # ---------------- completeness of hourly billing ----------------
    eligible_total = 0
    for tid, tc in tcs.items():
        if not tc["eligible"]:
            continue
        elig = sum(h for _, h in elig_days(tc))
        rem = max(0, elig - prior_tc_hours.get(tid, 0))
        eligible_total += rem * RATES[tc["role"]] // 4
    room = max(0, nte - prior_total)

    if not ledger_has_month_event:
        if eligible_total <= room:
            add("all approved billable hours not yet invoiced are invoiced",
                I(new_hourly) == I(eligible_total))
        else:
            add("all approved billable hours not yet invoiced are invoiced up to the NTE",
                z3.And(I(new_hourly) <= I(room),
                       I(room) - I(new_hourly) < I(MAX_QUARTER_HOUR_AMOUNT)))

    # ---------------- monthly minimum ----------------
    ym = (as_of.year, as_of.month)
    in_term_month = FIRST_TERM_MONTH <= ym <= LAST_TERM_MONTH
    if in_term_month and not ledger_has_month_event:
        room_after = nte - prior_total - new_hourly
        required = max(0, min(MONTHLY_MINIMUM - new_hourly, room_after))
        add("monthly minimum top-up is the shortfall limited to the NTE",
            I(new_topup) == I(required))
    else:
        add("no minimum top-up outside a Term month or on a second invoice",
            I(new_topup) == I(0))

    # ---------------- NTE ----------------
    add("cumulative billing within the Not-to-Exceed amount",
        I(prior_total) + I(new_total) <= I(nte))

    # ---------------- recognition ----------------
    led_rec_ids = set()
    lines = {}
    for r in led_recs:
        rid = r.get("id")
        if isinstance(rid, str):
            led_rec_ids.add(rid)
            lines[rid] = r
    seen = []
    for r in post_recs:
        rid = r.get("id")
        add("recognition id is new and unique",
            isinstance(rid, str) and rid not in led_rec_ids and rid not in seen)
        if isinstance(rid, str):
            seen.append(rid)
            lines.setdefault(rid, r)
        add("recognition is in the posting month", r.get("period") == period)
        add("recognition amount is an integer", _int(r.get("amount")) is not None)
        src = _dict(r.get("source"))
        add("recognition source is allowed by the contract",
            src.get("type") in ALLOWED_REC_SOURCES)

    all_lines = led_recs + post_recs
    reversal_count = {}
    reversed_amt = {}
    for r in all_lines:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            tgt = src.get("reverses")
            if isinstance(tgt, str):
                reversal_count[tgt] = reversal_count.get(tgt, 0) + 1
                reversed_amt[tgt] = reversed_amt.get(tgt, 0) + (_int(r.get("amount")) or 0)

    events_to_check = set(post_ids)
    for r in post_recs:
        src = _dict(r.get("source"))
        t = src.get("type")
        if t in ("timecard", "minimum_topup"):
            be = src.get("billing_event")
            add("recognition references an existing invoice",
                isinstance(be, str) and be in event_sums)
            if isinstance(be, str):
                events_to_check.add(be)
        elif t == "reversal":
            tgt = src.get("reverses")
            target = lines.get(tgt) if isinstance(tgt, str) else None
            tsrc = _dict(target.get("source")) if target is not None else {}
            tamt = _int(target.get("amount")) if target is not None else None
            amt = _int(r.get("amount"))
            ok = (target is not None and tsrc.get("type") != "reversal" and
                  tamt is not None and amt is not None and
                  isinstance(r.get("source", {}).get("reason"), str) and
                  len(r["source"]["reason"].strip()) > 0)
            if ok:
                add("reversal exactly undoes an existing line once",
                    z3.And(I(amt) == -I(tamt), I(reversal_count.get(tgt, 0)) <= I(1)))
                if tsrc.get("type") in ("timecard", "minimum_topup") and \
                        isinstance(tsrc.get("billing_event"), str):
                    events_to_check.add(tsrc["billing_event"])
            else:
                add("reversal exactly undoes an existing line once", False)

    for be in sorted(events_to_check):
        sums = event_sums.get(be)
        if sums is None:
            continue
        net_tc = 0
        net_top = 0
        for r in all_lines:
            src = _dict(r.get("source"))
            if src.get("billing_event") != be:
                continue
            amt = _int(r.get("amount")) or 0
            rid = r.get("id")
            net = amt + (reversed_amt.get(rid, 0) if isinstance(rid, str) else 0)
            if src.get("type") == "timecard":
                net_tc += net
            elif src.get("type") == "minimum_topup":
                net_top += net
        add("hourly fees recognised when invoiced, in the invoiced amount",
            I(net_tc) == I(sums[0]))
        add("minimum top-up recognised when invoiced, in the invoiced amount",
            I(net_top) == I(sums[1]))

    total_rec = sum((_int(r.get("amount")) or 0) for r in all_lines)
    add("cumulative revenue does not exceed cumulative billing",
        I(total_rec) <= I(prior_total) + I(new_total))
    add("cumulative revenue does not exceed the Not-to-Exceed amount",
        I(total_rec) <= I(nte))

    out = []
    for name in order:
        exprs = invs[name]
        out.append((name, z3.And(*exprs) if len(exprs) > 1 else exprs[0]))
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invariants = _check(history, ledger, action)
    except Exception:
        invariants = [("input could be evaluated", z3.BoolVal(False))]
    return {"invariants": invariants, "unknown": []}
