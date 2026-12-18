import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract constants (Statement of Work, as amended by Change Order No. 1) ----
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)
RATE_CENTS = {
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}
EM_ROLE = "Engagement Manager"
EM_RATE_CENTS = 31500                      # Change Order No. 1
CO1_EFFECTIVE = datetime.date(2026, 5, 13)  # Change Order No. 1 effective date
NTE_CENTS = 45400000                       # $454,000 not-to-exceed for hourly Services
ALLOWED_BILLING_CATEGORIES = ("Timecard",)
ALLOWED_RECOG_TYPES = ("timecard", "reversal")
BILLABLE_STATUS = "Approved"
DAYS = 7


def _date(v):
    if not isinstance(v, str):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _ints(v, n=DAYS):
    if not isinstance(v, list) or len(v) != n:
        return None
    out = []
    for x in v:
        xi = _int(x)
        if xi is None or xi < 0:
            return None
        out.append(xi)
    return out


def _rate_on(role, d):
    # Rate for a role on a work date; None if not billable at any rate.
    if d is None or d < TERM_START or d > TERM_END:
        return None
    if not isinstance(role, str):
        return None
    if role in RATE_CENTS:
        return RATE_CENTS[role]
    if role == EM_ROLE and d >= CO1_EFFECTIVE:
        return EM_RATE_CENTS
    return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _zsum(xs):
    return functools.reduce(lambda a, b: a + b, xs, z3.IntVal(0))


def _and(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    return z3.And(*xs)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = _date(action.get("as_of"))
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    def dict_list(v):
        return v if isinstance(v, list) else []

    led_events_raw = dict_list(ledger.get("billing_events"))
    led_recog_raw = dict_list(ledger.get("recognition"))
    new_events_raw = dict_list(post.get("billing_events"))
    new_recog_raw = dict_list(post.get("recognition"))

    shape_ok = all(isinstance(x, dict) for x in
                   led_events_raw + led_recog_raw + new_events_raw + new_recog_raw)
    led_events = [e for e in led_events_raw if isinstance(e, dict)]
    led_recog = [r for r in led_recog_raw if isinstance(r, dict)]
    new_events = [e for e in new_events_raw if isinstance(e, dict)]
    new_recog = [r for r in new_recog_raw if isinstance(r, dict)]

    timecards = {}
    for t in dict_list(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            timecards.setdefault(t["id"], t)
    assignments = {}
    for a in dict_list(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assignments.setdefault(a["id"], a)

    def tc_info(tid):
        if not isinstance(tid, str):
            return None
        tc = timecards.get(tid)
        if tc is None:
            return None
        hrs = _ints(tc.get("hours_q"))
        wk = _date(tc.get("week_start"))
        aid = tc.get("assignment")
        asg = assignments.get(aid) if isinstance(aid, str) else None
        role = asg.get("role") if asg else None
        if hrs is None or wk is None or not isinstance(role, str):
            return None
        return {"hrs": hrs, "wk": wk, "role": role,
                "status": tc.get("status"), "billable": tc.get("billable")}

    # ---- Prior billed hours and amounts from the ledger ----
    prior = collections.defaultdict(int)
    prior_amount = 0
    for ev in led_events:
        for it in dict_list(ev.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            amt = _int(it.get("amount"))
            if amt is not None:
                prior_amount += amt
            tid = it.get("timecard")
            info = tc_info(tid)
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            hq = _ints(it.get("hours_q"))
            if info is None or wf is None or wt is None or hq is None:
                continue
            for i in range(DAYS):
                d = info["wk"] + datetime.timedelta(days=i)
                if wf <= d <= wt:
                    prior[(tid, i)] += hq[i]

    # ---- New billing items ----
    cat_flags = []
    event_date_flags = []
    tc_flags = []
    hours_flags = []
    rate_flags = []
    amount_terms = []
    new_tc_amounts = []
    new_tc_count = collections.Counter()

    for ev in new_events:
        d = _date(ev.get("date"))
        event_date_flags.append(as_of is not None and d is not None and d == as_of)
        for it in dict_list(ev.get("items")):
            if not isinstance(it, dict):
                cat_flags.append(False)
                continue
            is_tc = it.get("category") == "Timecard"
            cat_flags.append(is_tc)
            if not is_tc:
                continue
            amt = _int(it.get("amount"))
            new_tc_amounts.append(z3.IntVal(amt) if amt is not None else z3.IntVal(0))
            tid = it.get("timecard")
            info = tc_info(tid)
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            ihq = _ints(it.get("hours_q"))
            rate = _int(it.get("rate"))
            tc_ok = (info is not None and info["status"] == BILLABLE_STATUS
                     and info["billable"] is True and as_of is not None
                     and wf is not None and wt is not None and wf <= wt
                     and wt <= as_of and ihq is not None)
            tc_flags.append(tc_ok)
            if info is None or wf is None or wt is None or ihq is None or as_of is None:
                hours_flags.append(False)
                rate_flags.append(False)
                amount_terms.append(z3.BoolVal(False))
                continue
            hrs_ok = True
            rate_ok = True
            for i in range(DAYS):
                d = info["wk"] + datetime.timedelta(days=i)
                inr = wf <= d <= wt
                if inr and d <= as_of:
                    exp = max(0, info["hrs"][i] - prior[(tid, i)])
                else:
                    exp = 0
                if ihq[i] != exp:
                    hrs_ok = False
                if ihq[i] > 0:
                    new_tc_count[(tid, i)] += 1
                    r = _rate_on(info["role"], d)
                    if r is None or rate is None or r != rate:
                        rate_ok = False
            hours_flags.append(hrs_ok)
            rate_flags.append(rate_ok)
            if amt is None or rate is None:
                amount_terms.append(z3.BoolVal(False))
            else:
                amount_terms.append(z3.IntVal(4 * amt) == z3.IntVal(sum(ihq) * rate))

    dup_hours = all(c <= 1 for c in new_tc_count.values())

    # ---- Omission check: eligible unbilled hours through as_of ----
    E4 = 0
    min_units = []
    if as_of is not None:
        for tid in timecards:
            info = tc_info(tid)
            if info is None or info["status"] != BILLABLE_STATUS or info["billable"] is not True:
                continue
            for i in range(DAYS):
                d = info["wk"] + datetime.timedelta(days=i)
                if d > as_of:
                    continue
                r = _rate_on(info["role"], d)
                if r is None:
                    continue
                rem = max(0, info["hrs"][i] - prior[(tid, i)])
                if rem > 0:
                    E4 += rem * r
                    min_units.append(r // 4)
    E = E4 // 4
    room = NTE_CENTS - prior_amount
    N_expr = _zsum(new_tc_amounts)
    if as_of is None:
        omit_expr = z3.BoolVal(False)
    elif min_units:
        mu = min(min_units)
        omit_expr = z3.Or(N_expr == z3.IntVal(E),
                          z3.IntVal(room) - N_expr < z3.IntVal(mu))
    else:
        omit_expr = N_expr == z3.IntVal(E)

    # ---- Event identifiers ----
    ev_ids = [e.get("id") for e in led_events + new_events]
    ev_ids_ok = all(isinstance(x, str) for x in ev_ids) and len(set(ev_ids)) == len(ev_ids)

    # ---- Recognition ----
    events_all = {}
    for ev in led_events + new_events:
        eid = ev.get("id")
        if isinstance(eid, str):
            events_all.setdefault(eid, ev)

    def ev_tc(ev):
        total = 0
        has = False
        for it in dict_list(ev.get("items")):
            if isinstance(it, dict) and it.get("category") == "Timecard":
                has = True
                a = _int(it.get("amount"))
                if a is None:
                    return None, True
                total += a
        return total, has

    led_line_by_id = {}
    for ln in led_recog:
        if isinstance(ln.get("id"), str):
            led_line_by_id.setdefault(ln["id"], ln)

    tc_line_count = collections.Counter()
    rev_count = collections.Counter()
    for ln in led_recog + new_recog:
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        typ = src.get("type")
        if typ == "timecard":
            be = src.get("billing_event")
            if isinstance(be, str):
                tc_line_count[be] += 1
        elif typ == "reversal":
            rv = src.get("reverses")
            if isinstance(rv, str):
                rev_count[rv] += 1

    kind_flags = []
    line_flags = []
    period_flags = []
    rev_flags = []
    for ln in new_recog:
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        typ = src.get("type")
        amt = _int(ln.get("amount"))
        kind_flags.append(typ in ALLOWED_RECOG_TYPES)
        if typ == "timecard":
            be = events_all.get(src.get("billing_event")) if isinstance(src.get("billing_event"), str) else None
            if be is None:
                line_flags.append(False)
                period_flags.append(False)
                continue
            total, has = ev_tc(be)
            d = _date(be.get("date"))
            line_flags.append(has and total is not None and amt is not None and amt == total)
            period_flags.append(d is not None and ln.get("period") == _month(d))
        elif typ == "reversal":
            rv = src.get("reverses")
            orig = led_line_by_id.get(rv) if isinstance(rv, str) else None
            osrc = orig.get("source") if orig and isinstance(orig.get("source"), dict) else {}
            oamt = _int(orig.get("amount")) if orig else None
            reason = src.get("reason")
            ok = (orig is not None and osrc.get("type") == "timecard"
                  and amt is not None and oamt is not None and amt == -oamt
                  and isinstance(reason, str) and reason.strip() != ""
                  and isinstance(rv, str) and rev_count[rv] == 1)
            rev_flags.append(ok)
            period_flags.append(as_of is not None and ln.get("period") == _month(as_of))
            line_flags.append(True)
        else:
            line_flags.append(False)
            period_flags.append(False)

    event_count_ok = True
    for eid, ev in events_all.items():
        _, has = ev_tc(ev)
        if tc_line_count.get(eid, 0) != (1 if has else 0):
            event_count_ok = False

    rec_ids = [r.get("id") for r in led_recog + new_recog]
    rec_ids_ok = all(isinstance(x, str) for x in rec_ids) and len(set(rec_ids)) == len(rec_ids)

    rec_amounts = []
    for ln in led_recog + new_recog:
        a = _int(ln.get("amount"))
        rec_amounts.append(z3.IntVal(a if a is not None else 0))
    rec_total = _zsum(rec_amounts)

    as_of_ok = as_of is not None and _is_month_end(as_of)

    invariants = [
        ("well_formed_entries", z3.BoolVal(shape_ok)),
        ("billing_items_are_timecard_only",
         z3.BoolVal(all(cat_flags))),
        ("billing_event_dated_at_as_of_month_end",
         z3.BoolVal(as_of_ok and all(event_date_flags))),
        ("timecard_approved_billable_in_scope",
         z3.BoolVal(all(tc_flags))),
        ("timecard_hours_are_unbilled_work_to_date",
         z3.BoolVal(all(hours_flags) and dup_hours)),
        ("item_rate_is_role_rate_on_work_date",
         z3.BoolVal(all(rate_flags))),
        ("item_amount_is_hours_times_rate",
         _and(amount_terms)),
        ("hourly_fees_within_not_to_exceed",
         z3.IntVal(prior_amount) + N_expr <= z3.IntVal(NTE_CENTS)),
        ("approved_billable_hours_not_omitted",
         omit_expr),
        ("billing_event_ids_unique",
         z3.BoolVal(ev_ids_ok)),
        ("recognition_kinds_allowed",
         z3.BoolVal(all(kind_flags))),
        ("recognition_matches_invoice_amount",
         z3.BoolVal(all(line_flags))),
        ("timecard_event_recognised_exactly_once",
         z3.BoolVal(event_count_ok)),
        ("recognition_period_matches_month",
         z3.BoolVal(all(period_flags))),
        ("reversals_explicit_and_supported",
         z3.BoolVal(all(rev_flags))),
        ("recognition_ids_unique",
         z3.BoolVal(rec_ids_ok)),
        ("cumulative_recognition_within_not_to_exceed",
         rec_total <= z3.IntVal(NTE_CENTS)),
    ]

    return {"invariants": invariants, "unknown": []}
