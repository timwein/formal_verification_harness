import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration (T&M SOW, 2025-12-19)
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Orchard Valley Health System"
TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)
NTE_CENTS = 75_100_000  # $751,000 cap on hourly fees, never raised

CO1_EFFECTIVE = datetime.date(2026, 3, 15)
CO2_EFFECTIVE = datetime.date(2026, 5, 16)
BASE = datetime.date(1900, 1, 1)

# Rate schedule in cents per hour, keyed by role. Each entry applies to work
# performed on or after its start date until the next entry's start date.
RATES = {
    "Solution Architect": [(BASE, 28500)],
    "Senior Consultant": [(BASE, 24000), (CO1_EFFECTIVE, 25500)],
    "Developer": [(BASE, 17000), (CO1_EFFECTIVE, 19000), (CO2_EFFECTIVE, 21000)],
    "QA Analyst": [(BASE, 14000), (CO1_EFFECTIVE, 15000), (CO2_EFFECTIVE, 15500)],
    "Project Coordinator": [(BASE, 11500)],
}
MAX_QUARTER_VALUE = max(r for sched in RATES.values() for _, r in sched) // 4

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _rate_for(role, d):
    sched = RATES.get(role)
    if sched is None or d is None:
        return None
    r = None
    for start, rate in sched:
        if d >= start:
            r = rate
    return r


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    conds = defaultdict(list)

    def add(name, c):
        if isinstance(c, bool):
            c = z3.BoolVal(c)
        conds[name].append(c)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    # ---------------- as_of ----------------
    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("as_of_valid_month_end", False)
        as_of = datetime.date(1900, 1, 1)
    else:
        last = calendar.monthrange(as_of.year, as_of.month)[1]
        add("as_of_valid_month_end", as_of.day == last)
    period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---------------- history ----------------
    assign_role = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str):
            assign_role[a["id"]] = a.get("role")

    timecards = {}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = tc.get("id")
        ws = _pd(tc.get("week_start"))
        if not isinstance(tid, str) or ws is None or ws > as_of:
            continue
        hrs = tc.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7 or any(_int(h) is None or h < 0 for h in hrs):
            hrs = None
        timecards[tid] = {
            "ws": ws,
            "hours": hrs,
            "status": tc.get("status"),
            "billable": tc.get("billable") is True,
            "role": assign_role.get(tc.get("assignment")),
        }

    def tc_billable(t):
        return (t is not None and t["status"] == "Approved" and t["billable"]
                and t["hours"] is not None and t["role"] in RATES)

    def day_eligible(d):
        return TERM_START <= d <= TERM_END and d <= as_of

    # ---------------- billing events ----------------
    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    led_ev_ids = [e.get("id") for e in led_events]
    new_ev_ids = [e.get("id") for e in new_events]

    for e in new_events:
        eid = e.get("id")
        add("billing_event_id_unique",
            isinstance(eid, str) and eid not in led_ev_ids and new_ev_ids.count(eid) == 1)
        add("billing_event_dated_as_of", _pd(e.get("date")) == as_of)
        add("billing_event_items_list", isinstance(e.get("items"), list))

    # Parsed timecard items: (event_id, is_new, timecard, from, to, hours, rate, amount)
    parsed = []
    ev_tc_total = defaultdict(int)

    def parse_item(it):
        it = _dict(it)
        return (it.get("timecard"), _pd(it.get("work_from")), _pd(it.get("work_to")),
                _int(it.get("hours_q")), _int(it.get("rate")), _int(it.get("amount")))

    for e in led_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            if it.get("category") != "Timecard":
                continue
            tid, wf, wt, h, r, a = parse_item(it)
            if a is not None:
                ev_tc_total[e.get("id")] += a
                parsed.append((e.get("id"), False, tid, wf, wt, h, r, a))

    total_new_amount = 0
    new_items = []
    for e in new_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            cat = it.get("category")
            add("only_timecard_items_allowed", cat in ALLOWED_ITEM_CATEGORIES)
            if cat != "Timecard":
                continue
            tid, wf, wt, h, r, a = parse_item(it)
            ok_fields = (isinstance(tid, str) and wf is not None and wt is not None
                         and h is not None and r is not None and a is not None)
            add("timecard_item_well_formed", ok_fields)
            if not ok_fields:
                continue
            ev_tc_total[e.get("id")] += a
            total_new_amount += a
            parsed.append((e.get("id"), True, tid, wf, wt, h, r, a))
            new_items.append((tid, wf, wt, h, r, a))

    # Cumulative billed hourly fees after posting
    B = sum(p[7] for p in parsed)
    add("not_to_exceed_cap", z3.IntVal(B) <= z3.IntVal(NTE_CENTS))
    at_cap = (NTE_CENTS - B) < MAX_QUARTER_VALUE

    for (tid, wf, wt, h, r, a) in new_items:
        t = timecards.get(tid)
        add("timecard_exists_approved_billable", tc_billable(t))
        add("amount_equals_hours_times_rate",
            z3.And(z3.IntVal(a) >= 0, z3.IntVal(h) >= 0,
                   z3.IntVal(a * 4) == z3.IntVal(h * r)))
        if not tc_billable(t):
            continue
        ws = t["ws"]
        we = ws + datetime.timedelta(days=6)
        add("work_range_within_timecard_week", ws <= wf <= wt <= we)
        add("work_not_after_as_of", wt <= as_of)
        if not (ws <= wf <= wt <= we):
            continue
        range_hours = 0
        d = wf
        while d <= wt:
            hq = t["hours"][(d - ws).days]
            if hq > 0:
                add("work_within_term_and_as_of", day_eligible(d))
                exp = _rate_for(t["role"], d)
                add("rate_matches_role_and_date",
                    z3.IntVal(r) == z3.IntVal(exp if exp is not None else -1))
                range_hours += hq
            d += datetime.timedelta(days=1)
        add("hours_not_above_worked", z3.IntVal(h) <= z3.IntVal(range_hours))
        add("hours_equal_worked_unless_at_cap",
            z3.Or(z3.IntVal(h) == z3.IntVal(range_hours), z3.BoolVal(at_cap)))

    # Duplicate / overlapping billing of the same timecard days
    for i in range(len(parsed)):
        for j in range(i + 1, len(parsed)):
            pi, pj = parsed[i], parsed[j]
            if not (pi[1] or pj[1]):
                continue
            if pi[2] != pj[2] or None in (pi[3], pi[4], pj[3], pj[4]):
                continue
            overlap = pi[3] <= pj[4] and pj[3] <= pi[4]
            add("no_duplicate_billing_of_timecard_days", not overlap)

    # Completeness: approved billable hours to date must be invoiced (unless at cap)
    billed_by_tc = defaultdict(int)
    for p in parsed:
        billed_by_tc[p[2]] += p[7]
    U = 0
    min_q = None
    for tid, t in timecards.items():
        if not tc_billable(t):
            continue
        e_tc = 0
        qvals = []
        for i in range(7):
            d = t["ws"] + datetime.timedelta(days=i)
            hq = t["hours"][i]
            if hq > 0 and day_eligible(d):
                rate = _rate_for(t["role"], d)
                e_tc += hq * rate // 4
                qvals.append(rate // 4)
        gap = e_tc - billed_by_tc.get(tid, 0)
        if gap > 0:
            U += gap
            if qvals:
                m = min(qvals)
                min_q = m if min_q is None else min(min_q, m)
    if min_q is None:
        min_q = MAX_QUARTER_VALUE
    add("approved_hours_invoiced_through_month_end",
        z3.Or(z3.IntVal(U) == z3.IntVal(0),
              z3.IntVal(NTE_CENTS) - z3.IntVal(B) < z3.IntVal(min_q)))

    # ---------------- recognition ----------------
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    led_rec_ids = [r.get("id") for r in led_rec]
    new_rec_ids = [r.get("id") for r in new_rec]
    all_rec = led_rec + new_rec
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r
    all_ev_ids = set(x for x in led_ev_ids + new_ev_ids if isinstance(x, str))

    def eff_event(r, depth=0):
        src = _dict(r.get("source"))
        if src.get("type") == "timecard":
            return src.get("billing_event")
        if src.get("type") == "reversal" and depth < 5:
            orig = rec_by_id.get(src.get("reverses"))
            if orig is not None:
                return eff_event(orig, depth + 1)
        return None

    touched = set(x for x in new_ev_ids if isinstance(x, str))
    for r in new_rec:
        rid = r.get("id")
        add("recognition_id_unique",
            isinstance(rid, str) and rid not in led_rec_ids and new_rec_ids.count(rid) == 1)
        add("recognition_in_as_of_period", r.get("period") == period)
        amt = _int(r.get("amount"))
        add("recognition_amount_integer", amt is not None)
        src = _dict(r.get("source"))
        st = src.get("type")
        add("recognition_source_allowed", st in ALLOWED_REC_TYPES)
        if st == "timecard":
            be = src.get("billing_event")
            add("recognition_references_billing_event", be in all_ev_ids)
            if be in all_ev_ids:
                touched.add(be)
        elif st == "reversal":
            orig_id = src.get("reverses")
            orig = rec_by_id.get(orig_id) if orig_id in led_rec_ids or orig_id in new_rec_ids else None
            reason = src.get("reason")
            ok = (orig is not None and orig is not r
                  and _dict(orig.get("source")).get("type") != "reversal"
                  and isinstance(reason, str) and reason.strip() != "")
            add("reversal_explicit_and_supported", ok)
            if ok:
                oamt = _int(orig.get("amount"))
                add("reversal_amount_negates_original",
                    amt is not None and oamt is not None and amt == -oamt and amt <= 0)
                cnt = sum(1 for x in all_rec
                          if _dict(x.get("source")).get("type") == "reversal"
                          and _dict(x.get("source")).get("reverses") == orig_id)
                add("reversal_not_duplicated", cnt == 1)
                be = eff_event(orig)
                if be in all_ev_ids:
                    touched.add(be)

    # Fees earned when invoiced: net revenue for each touched invoice == its hourly fees
    for be in sorted(touched):
        net = 0
        for r in all_rec:
            if eff_event(r) == be:
                a = _int(r.get("amount"))
                net += a if a is not None else 0
        add("revenue_equals_invoiced_fees",
            z3.IntVal(net) == z3.IntVal(ev_tc_total.get(be, 0)))

    total_rev = 0
    for r in all_rec:
        a = _int(r.get("amount"))
        total_rev += a if a is not None else 0
    add("cumulative_revenue_within_cap", z3.IntVal(total_rev) <= z3.IntVal(NTE_CENTS))

    names = [
        "as_of_valid_month_end", "billing_event_id_unique", "billing_event_dated_as_of",
        "billing_event_items_list", "only_timecard_items_allowed", "timecard_item_well_formed",
        "not_to_exceed_cap", "timecard_exists_approved_billable", "amount_equals_hours_times_rate",
        "work_range_within_timecard_week", "work_not_after_as_of", "work_within_term_and_as_of",
        "rate_matches_role_and_date", "hours_not_above_worked", "hours_equal_worked_unless_at_cap",
        "no_duplicate_billing_of_timecard_days", "approved_hours_invoiced_through_month_end",
        "recognition_id_unique", "recognition_in_as_of_period", "recognition_amount_integer",
        "recognition_source_allowed", "recognition_references_billing_event",
        "reversal_explicit_and_supported", "reversal_amount_negates_original",
        "reversal_not_duplicated", "revenue_equals_invoiced_fees", "cumulative_revenue_within_cap",
    ]
    invariants = []
    for n in names:
        cs = conds.get(n, [])
        invariants.append((n, z3.And(*cs) if cs else z3.BoolVal(True)))
    for n, cs in conds.items():
        if n not in names:
            invariants.append((n, z3.And(*cs) if cs else z3.BoolVal(True)))

    return {"invariants": invariants, "unknown": []}
