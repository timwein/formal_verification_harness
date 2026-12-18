import z3
import datetime
import calendar
import collections

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) Service Desk Platform Migration
# Northlake Consulting Group, LLC -> Pinecrest Mutual Insurance Company
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 2, 9)
TERM_END = datetime.date(2026, 6, 4)
NTE_CENTS = 35600000                 # $356,000 not-to-exceed on hourly fees (never raised)
DISCOUNT_THRESHOLD_Q = 1370 * 4      # 1370 hours, in quarter-hours
DISCOUNT_PCT = 5                     # rate less 5%, rounded down to whole dollar
CO1_EFFECTIVE = datetime.date(2026, 3, 13)
CO2_EFFECTIVE = datetime.date(2026, 5, 20)

ROLES = ("Engagement Manager", "Senior Consultant", "Consultant",
         "Business Analyst", "Project Coordinator")


def _rate(role, d):
    """Contract rate in cents/hour for a role on a work date."""
    if role == "Engagement Manager":
        return 31500
    if role == "Senior Consultant":
        # CO1 item 1 ($225) prevails over CO2 item 1 ($240): CO2 does not expressly override it.
        return 22500 if d >= CO1_EFFECTIVE else 21000
    if role == "Consultant":
        return 18500 if d >= CO1_EFFECTIVE else 18000
    if role == "Business Analyst":
        if d >= CO2_EFFECTIVE:
            return 14500
        if d >= CO1_EFFECTIVE:
            return 13500
        return 13000
    if role == "Project Coordinator":
        return 12000
    return None


def _disc(r):
    dollars = r // 100
    return (dollars * (100 - DISCOUNT_PCT) // 100) * 100


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _price(days, n, cum_q, role):
    """Price the first n quarter-hours of the given (date, hours_q) days, in order,
    applying the volume discount hour by hour after the threshold."""
    amt = 0
    used = set()
    q = cum_q
    rem = n
    nxt = 0
    for d, h in days:
        if h <= 0:
            continue
        r = _rate(role, d)
        take = min(h, rem)
        if take > 0:
            full = max(0, min(take, DISCOUNT_THRESHOLD_Q - q))
            dq = take - full
            amt += full * r // 4 + dq * _disc(r) // 4
            if full > 0:
                used.add(r)
            if dq > 0:
                used.add(_disc(r))
            q += take
            rem -= take
        if take < h and nxt == 0:
            nxt = (r if q < DISCOUNT_THRESHOLD_Q else _disc(r)) // 4
            break
    return amt, used, nxt


NAMES = [
    "well_formed",
    "posting_at_month_end",
    "event_id_unique",
    "event_dated_on_as_of",
    "only_hourly_time_billable",
    "timecard_exists",
    "timecard_approved_and_billable",
    "role_has_contract_rate",
    "work_range_within_timecard_week",
    "no_work_billed_after_invoice_date",
    "work_within_term",
    "nonnegative_hours_and_amounts",
    "hours_match_timecard",
    "amount_equals_hours_times_rate",
    "partial_hours_only_at_nte",
    "rate_matches_role_date_and_discount",
    "no_duplicate_billing",
    "within_not_to_exceed",
    "approved_hours_invoiced_or_nte_reached",
    "recognition_id_unique",
    "recognition_in_current_period",
    "recognition_for_existing_invoice",
    "recognition_not_before_invoice",
    "reversal_explicit_and_supported",
    "only_invoice_based_revenue",
    "revenue_equals_amount_invoiced",
    "revenue_not_above_billed",
    "revenue_within_transaction_price",
]


def _body(history, ledger, action, add):
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    I = z3.IntVal

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        add("well_formed", F)
        return
    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("well_formed", F)
        return
    add("posting_at_month_end", z3.BoolVal(_is_month_end(as_of)))
    period_now = as_of.strftime("%Y-%m")

    # --- history (facts dated on or before as_of) ---
    roles_by_asg = {}
    asgs = history.get("assignments")
    for a in (asgs if isinstance(asgs, list) else []):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            roles_by_asg[a["id"]] = a.get("role")
    tcs = {}
    tcl = history.get("timecards")
    for t in (tcl if isinstance(tcl, list) else []):
        if not isinstance(t, dict):
            continue
        ws = _pd(t.get("week_start"))
        hq = t.get("hours_q")
        tid = t.get("id")
        if ws is None or ws > as_of or not isinstance(tid, str):
            continue
        if not (isinstance(hq, list) and len(hq) == 7 and all(_isint(h) and h >= 0 for h in hq)):
            continue
        tcs[tid] = {
            "ws": ws,
            "hours": hq,
            "role": roles_by_asg.get(t.get("assignment")),
            "ok": t.get("status") == "Approved" and t.get("billable") is True,
        }

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    led_events = sorted([e for e in _lst(ledger, "billing_events") if isinstance(e, dict)],
                        key=lambda e: str(e.get("date", "")))
    post_events_raw = _lst(post, "billing_events")
    led_rec = _lst(ledger, "recognition")
    post_rec = _lst(post, "recognition")

    seq = [(e, False) for e in led_events]
    for e in post_events_raw:
        if isinstance(e, dict):
            seq.append((e, True))
        else:
            add("well_formed", F)

    cum_q = 0
    cum_amt = 0
    billed = collections.defaultdict(int)
    event_total = {}
    event_month = {}
    seen_ids = set()
    post_event_ids = set()

    for e, is_new in seq:
        eid = e.get("id")
        edate = _pd(e.get("date"))
        if is_new:
            add("event_id_unique", z3.BoolVal(isinstance(eid, str) and eid not in seen_ids))
            add("event_dated_on_as_of", z3.BoolVal(edate == as_of))
            if isinstance(eid, str):
                post_event_ids.add(eid)
        if isinstance(eid, str):
            seen_ids.add(eid)
        total = 0
        items = e.get("items")
        if not isinstance(items, list):
            if is_new:
                add("well_formed", F)
            items = []
        for it in items:
            if not isinstance(it, dict):
                if is_new:
                    add("well_formed", F)
                continue
            cat = it.get("category")
            amt = it.get("amount")
            if cat != "Timecard":
                if is_new:
                    add("only_hourly_time_billable", F)
                if _isint(amt):
                    total += amt
                continue
            hq = it.get("hours_q")
            if not (_isint(hq) and _isint(amt)):
                if is_new:
                    add("well_formed", F)
                continue
            total += amt
            tid = it.get("timecard")
            tc = tcs.get(tid) if isinstance(tid, str) else None
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            valid_range = (tc is not None and wf is not None and wt is not None and
                           tc["ws"] <= wf <= wt <= tc["ws"] + datetime.timedelta(days=6))
            days = []
            if valid_range:
                for i in range(7):
                    d = tc["ws"] + datetime.timedelta(days=i)
                    if wf <= d <= wt:
                        days.append((d, tc["hours"][i]))
            role = tc["role"] if tc is not None else None
            rng_total = sum(h for _, h in days)

            if is_new:
                add("timecard_exists", z3.BoolVal(tc is not None))
                add("timecard_approved_and_billable", z3.BoolVal(tc is not None and tc["ok"]))
                add("role_has_contract_rate", z3.BoolVal(role in ROLES))
                add("work_range_within_timecard_week", z3.BoolVal(valid_range))
                add("no_work_billed_after_invoice_date",
                    z3.BoolVal(wt is not None and edate is not None and wt <= edate and wt <= as_of))
                add("work_within_term",
                    z3.BoolVal(all(TERM_START <= d <= TERM_END for d, h in days if h > 0)))
                add("nonnegative_hours_and_amounts", z3.And(I(hq) >= 0, I(amt) >= 0))
                add("hours_match_timecard", I(hq) <= I(rng_total))
                if role in ROLES and valid_range and hq >= 0:
                    exp, used, nxt = _price(days, hq, cum_q, role)
                    cum_after = cum_amt + amt
                    add("amount_equals_hours_times_rate",
                        z3.Or(I(amt) == I(exp),
                              z3.And(I(amt) < I(exp), I(cum_after) == I(NTE_CENTS))))
                    if hq < rng_total:
                        add("partial_hours_only_at_nte",
                            z3.Or(I(cum_after) == I(NTE_CENTS),
                                  I(NTE_CENTS) - I(cum_after) < I(nxt)))
                    if len(used) == 1:
                        r_exp = list(used)[0]
                        rate = it.get("rate")
                        if _isint(rate):
                            add("rate_matches_role_date_and_discount", I(rate) == I(r_exp))
                        else:
                            add("rate_matches_role_date_and_discount", F)

            rem = max(hq, 0)
            for d, h in days:
                take = min(h, rem)
                if take > 0:
                    billed[(tid, d)] += take
                    rem -= take
            if is_new:
                for d, h in days:
                    add("no_duplicate_billing", I(billed[(tid, d)]) <= I(h))
            cum_q += max(hq, 0)
            cum_amt += amt
            if is_new:
                add("within_not_to_exceed", I(cum_amt) <= I(NTE_CENTS))
        if isinstance(eid, str):
            event_total[eid] = event_total.get(eid, 0) + total
            event_month[eid] = str(e.get("date", ""))[:7]

    # --- omissions: approved billable hours to date must be invoiced unless the NTE blocks it ---
    conds = []
    for tid, tc in tcs.items():
        if not tc["ok"] or tc["role"] not in ROLES:
            continue
        for i in range(7):
            d = tc["ws"] + datetime.timedelta(days=i)
            h = tc["hours"][i]
            if h <= 0 or d > as_of or d < TERM_START or d > TERM_END:
                continue
            if billed[(tid, d)] < h:
                r = _rate(tc["role"], d)
                if cum_q >= DISCOUNT_THRESHOLD_Q:
                    r = _disc(r)
                conds.append(I(NTE_CENTS) - I(cum_amt) < I(r // 4))
    add("approved_hours_invoiced_or_nte_reached", z3.And(T, T, *conds))

    # --- recognition ---
    rec_map = {}
    all_lines = []
    for r in led_rec:
        if isinstance(r, dict):
            all_lines.append(r)
            if isinstance(r.get("id"), str):
                rec_map[r["id"]] = r
    rev_count = collections.Counter()
    for r in list(led_rec) + list(post_rec):
        if isinstance(r, dict) and isinstance(r.get("source"), dict) \
                and r["source"].get("type") == "reversal":
            rev_count[str(r["source"].get("reverses"))] += 1

    touched = set(post_event_ids)
    for r in post_rec:
        if not isinstance(r, dict):
            add("well_formed", F)
            continue
        rid = r.get("id")
        add("recognition_id_unique", z3.BoolVal(isinstance(rid, str) and rid not in rec_map))
        period = r.get("period")
        add("recognition_in_current_period", z3.BoolVal(period == period_now))
        amt = r.get("amount")
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        if not _isint(amt):
            add("well_formed", F)
        elif st == "timecard":
            be = src.get("billing_event")
            add("recognition_for_existing_invoice",
                z3.BoolVal(isinstance(be, str) and be in event_total))
            add("recognition_not_before_invoice",
                z3.BoolVal(isinstance(be, str) and be in event_month and isinstance(period, str)
                           and event_month[be] <= period))
            if isinstance(be, str):
                touched.add(be)
        elif st == "reversal":
            ref = src.get("reverses")
            orig = rec_map.get(ref) if isinstance(ref, str) else None
            reason = src.get("reason")
            osrc = orig.get("source") if isinstance(orig, dict) and isinstance(orig.get("source"), dict) else {}
            oamt = orig.get("amount") if isinstance(orig, dict) else None
            ok = (orig is not None and osrc.get("type") != "reversal" and _isint(oamt)
                  and rev_count[str(ref)] == 1 and isinstance(reason, str) and reason.strip() != "")
            if ok:
                add("reversal_explicit_and_supported", I(amt) == I(-oamt))
            else:
                add("reversal_explicit_and_supported", F)
            if osrc.get("type") == "timecard" and isinstance(osrc.get("billing_event"), str):
                touched.add(osrc["billing_event"])
        else:
            add("only_invoice_based_revenue", F)
        all_lines.append(r)
        if isinstance(rid, str):
            rec_map[rid] = r

    net = collections.defaultdict(int)
    total_rec = 0
    for r in all_lines:
        amt = r.get("amount")
        if not _isint(amt):
            continue
        total_rec += amt
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        if st == "timecard" and isinstance(src.get("billing_event"), str):
            net[src["billing_event"]] += amt
        elif st == "reversal":
            orig = rec_map.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            if isinstance(orig, dict) and isinstance(orig.get("source"), dict) \
                    and orig["source"].get("type") == "timecard" \
                    and isinstance(orig["source"].get("billing_event"), str):
                net[orig["source"]["billing_event"]] += amt
    for be in sorted(touched):
        add("revenue_equals_amount_invoiced", I(net[be]) == I(event_total.get(be, 0)))
    total_billed = sum(event_total.values())
    add("revenue_not_above_billed", I(total_rec) <= I(total_billed))
    add("revenue_within_transaction_price", I(total_rec) <= I(NTE_CENTS))


def check(history: dict, ledger: dict, action: dict) -> dict:
    T = z3.BoolVal(True)
    inv = collections.OrderedDict((n, []) for n in NAMES)

    def add(name, expr):
        inv.setdefault(name, []).append(expr)

    try:
        _body(history, ledger, action, add)
    except Exception:
        add("well_formed", z3.BoolVal(False))

    out = [(n, z3.And(T, T, *es)) for n, es in inv.items()]
    return {"invariants": out, "unknown": []}
