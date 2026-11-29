import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract constants (Statement of Work, Time and Materials) ----
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)
NTE_CENTS = 1102000 * 100
RATE_CENTS = {
    "Senior Consultant": 205 * 100,
    "Developer": 195 * 100,
    "Business Analyst": 150 * 100,
    "QA Analyst": 130 * 100,
    "Project Coordinator": 130 * 100,
}
ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}
BILLABLE_STATUS = "Approved"
# No change orders are recorded in the material provided; none are applied.


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _dicts(xs):
    if not isinstance(xs, list):
        return []
    return [x for x in xs if isinstance(x, dict)]


def _zsum(vals):
    vs = [z3.IntVal(int(v)) for v in vals]
    if not vs:
        return z3.IntVal(0)
    return z3.Sum(vs)


def _days(tc):
    ws = _date(tc.get("week_start"))
    hrs = tc.get("hours_q")
    if ws is None or not isinstance(hrs, list) or not all(_is_int(h) for h in hrs):
        return None
    return [(ws + datetime.timedelta(days=i), h) for i, h in enumerate(hrs)]


def check(history: dict, ledger: dict, action: dict) -> dict:
    unknown = []
    invs = []

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        as_of_is_month_end = False
        as_of = TERM_START
    else:
        as_of_is_month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    as_of_month = as_of.strftime("%Y-%m")

    lo = TERM_START
    hi = min(TERM_END, as_of)

    assignments = {}
    for a in _dicts(history.get("assignments")):
        assignments.setdefault(a.get("id"), a)
    timecards = {}
    for t in _dicts(history.get("timecards")):
        timecards.setdefault(t.get("id"), t)

    def _role(tc):
        a = assignments.get(tc.get("assignment"))
        if not isinstance(a, dict):
            return None
        r = a.get("role")
        return r if isinstance(r, str) else None

    def _rate(tc):
        r = _role(tc)
        if r is None:
            return None
        return RATE_CENTS.get(r)

    def _eligible(tc):
        return tc.get("status") == BILLABLE_STATUS and tc.get("billable") is True

    # ---- Earned value of billable timecard hours up to as_of ----
    E = 0
    role_unknown = False
    data_ok = True
    for tc in timecards.values():
        if not _eligible(tc):
            continue
        days = _days(tc)
        if days is None:
            data_ok = False
            continue
        rate = _rate(tc)
        if rate is None:
            role_unknown = True
            continue
        for d, h in days:
            if lo <= d <= hi:
                E += h * rate // 4
    if role_unknown:
        unknown.append("A billable timecard has a role with no rate in the SOW rate table; it cannot be priced")

    # ---- Billing events ----
    ledger_events = _dicts(ledger.get("billing_events"))
    post_events = _dicts(post.get("billing_events"))
    all_events = ledger_events + post_events
    event_by_id = {}
    for ev in all_events:
        event_by_id.setdefault(ev.get("id"), ev)

    billing_items = []
    for is_post, evs in ((False, ledger_events), (True, post_events)):
        for ev in evs:
            for it in _dicts(ev.get("items")):
                billing_items.append((ev, it, is_post))

    cat_ok = True
    item_ok = []
    intervals = collections.defaultdict(list)
    billed_amounts = []
    event_tc_total = collections.defaultdict(int)
    for ev, it, is_post in billing_items:
        cat = it.get("category")
        if cat not in ALLOWED_ITEM_CATEGORIES:
            cat_ok = False
            continue
        amt = it.get("amount") if _is_int(it.get("amount")) else 0
        billed_amounts.append(amt)
        event_tc_total[ev.get("id")] += amt

        ok = True
        tcid = it.get("timecard")
        tc = timecards.get(tcid)
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        hrs = it.get("hours_q")
        rate = it.get("rate")
        raw_amt = it.get("amount")
        if (tc is None or not _eligible(tc) or wf is None or wt is None
                or not isinstance(hrs, list) or not all(_is_int(h) for h in hrs)
                or not _is_int(rate) or not _is_int(raw_amt)):
            ok = False
        else:
            days = _days(tc)
            role_rate = _rate(tc)
            if days is None or role_rate is None:
                ok = False
            else:
                in_range = sum(h for d, h in days if wf <= d <= wt)
                ok = (ok and wf <= wt and wf >= lo and wt <= hi
                      and rate == role_rate
                      and sum(hrs) * rate == raw_amt * 4
                      and sum(hrs) == in_range)
                if ok:
                    intervals[tcid].append((wf, wt))
        item_ok.append(ok)

    overlap = False
    for tcid, lst in intervals.items():
        for (a1, b1), (a2, b2) in itertools.combinations(lst, 2):
            if not (b1 < a2 or b2 < a1):
                overlap = True
    # overlaps involving invalid items are also counted
    raw_intervals = collections.defaultdict(list)
    for ev, it, is_post in billing_items:
        if it.get("category") in ALLOWED_ITEM_CATEGORIES:
            wf = _date(it.get("work_from"))
            wt = _date(it.get("work_to"))
            if wf is not None and wt is not None:
                raw_intervals[it.get("timecard")].append((wf, wt))
    for tcid, lst in raw_intervals.items():
        for (a1, b1), (a2, b2) in itertools.combinations(lst, 2):
            if not (b1 < a2 or b2 < a1):
                overlap = True

    billed_z = _zsum(billed_amounts)

    # ---- Recognition ----
    ledger_rec = _dicts(ledger.get("recognition"))
    post_rec = _dicts(post.get("recognition"))
    all_rec = [(r, False) for r in ledger_rec] + [(r, True) for r in post_rec]
    rec_ids = [r.get("id") for r, _ in all_rec]
    ids_unique = len(set(rec_ids)) == len(rec_ids)
    ev_ids = [ev.get("id") for ev in all_events]
    ev_ids_unique = len(set(ev_ids)) == len(ev_ids)

    line_by_id = {}
    for r, _ in all_rec:
        line_by_id.setdefault(r.get("id"), r)
    reversed_count = collections.Counter()
    tc_line_count = collections.Counter()
    for r, _ in all_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal":
            reversed_count[src.get("reverses")] += 1
        if src.get("type") == "timecard":
            tc_line_count[src.get("billing_event")] += 1

    sources_ok = True
    lines_ok = True
    reversals_ok = True
    rec_sources_amt = []
    for r, is_post in all_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        stype = src.get("type")
        amt = r.get("amount")
        if stype not in ALLOWED_REC_SOURCES:
            sources_ok = False
            continue
        if not _is_int(amt):
            lines_ok = False
            continue
        rec_sources_amt.append(amt)
        if is_post and r.get("period") != as_of_month:
            lines_ok = False
        if stype == "timecard":
            evid = src.get("billing_event")
            ev = event_by_id.get(evid)
            evd = _date(ev.get("date")) if ev is not None else None
            if ev is None or evd is None:
                lines_ok = False
            else:
                if amt != event_tc_total.get(evid, 0):
                    lines_ok = False
                if r.get("period") != evd.strftime("%Y-%m"):
                    lines_ok = False
                if tc_line_count[evid] != 1:
                    lines_ok = False
        elif stype == "reversal":
            target = line_by_id.get(src.get("reverses"))
            tsrc = target.get("source") if target is not None and isinstance(target.get("source"), dict) else {}
            if (target is None or target is r or not _is_int(target.get("amount"))
                    or target.get("amount") != -amt
                    or tsrc.get("type") == "reversal"
                    or reversed_count[src.get("reverses")] != 1
                    or not isinstance(src.get("reason"), str)
                    or not src.get("reason").strip()
                    or r.get("period") != as_of_month):
                reversals_ok = False

    each_invoice_once = all(tc_line_count[ev.get("id")] == 1 for ev in all_events)
    rec_z = _zsum(rec_sources_amt)

    # ---- Invariants ----
    invs.append(("data well-formed", z3.BoolVal(data_ok)))
    invs.append(("as_of is a month-end date", z3.BoolVal(as_of_is_month_end)))
    invs.append(("billing events dated on as_of",
                 z3.BoolVal(all(_date(ev.get("date")) == as_of for ev in post_events))))
    invs.append(("new recognition posted in as_of month",
                 z3.BoolVal(all(r.get("period") == as_of_month for r, p in all_rec if p))))
    invs.append(("billing item categories allowed by SOW", z3.BoolVal(cat_ok)))
    invs.append(("timecard items match timecard, role rate, hours and amount",
                 z3.BoolVal(all(item_ok))))
    invs.append(("no timecard day billed twice", z3.BoolVal(not overlap)))
    invs.append(("hourly fees within not-to-exceed amount",
                 billed_z <= z3.IntVal(NTE_CENTS)))
    if role_unknown:
        invs.append(("all earned billable hours invoiced up to the cap", z3.BoolVal(True)))
    else:
        invs.append(("all earned billable hours invoiced up to the cap",
                     billed_z == z3.IntVal(min(NTE_CENTS, E))))
    invs.append(("billing event ids unique", z3.BoolVal(ev_ids_unique)))
    invs.append(("recognition line ids unique", z3.BoolVal(ids_unique)))
    invs.append(("recognition sources allowed by SOW", z3.BoolVal(sources_ok)))
    invs.append(("each invoice recognised once, in its month, at its amount",
                 z3.BoolVal(lines_ok and each_invoice_once)))
    invs.append(("reversals undo an existing unreversed line with reason",
                 z3.BoolVal(reversals_ok)))
    invs.append(("recognised fees equal invoiced fees", rec_z == billed_z))

    return {"invariants": invs, "unknown": unknown}
