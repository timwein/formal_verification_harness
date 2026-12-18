import z3
import datetime
import calendar
import collections

# ---- Contract constants (Statement of Work, Case Management Replacement Program) ----
FIXED_FEE = 30900000                      # $309,000 in cents
MILESTONE_AMT = {"M1": 11250000,          # $112,500
                 "M2": 8450000,           # $84,500
                 "M3": 11200000}          # $112,000
SUPPORT_START = "2026-08-31"              # hourly support billable from this date
TERM_END = "2027-01-01"                   # Term ends January 1, 2027
RATE = {"Consultant": 16500,              # $165/hour in cents
        "Project Coordinator": 11000}     # $110/hour in cents
NTE = 31200000                            # $312,000 not-to-exceed for hourly fees
MAX_QTR_VALUE = 16500 // 4                # largest single quarter-hour value (cents)
ALLOWED_CATEGORIES = {"Timecard", "Milestone"}
ALLOWED_REC_TYPES = {"milestone", "timecard", "reversal"}


def _d(s):
    return datetime.date.fromisoformat(s)


def _mo(s):
    return str(s)[:7]


def _month_end(s):
    d = _d(s)
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _hrs(h):
    if isinstance(h, (list, tuple)):
        return sum(int(x) for x in h)
    return int(h)


def _S(xs):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(int(x)) for x in xs])


def _safe(fn, *a):
    try:
        return bool(fn(*a))
    except Exception:
        return False


def _and(xs):
    out = [z3.BoolVal(True)]
    for x in xs:
        out.append(x if isinstance(x, z3.BoolRef) else z3.BoolVal(bool(x)))
    return z3.And(out)


def _tc_hours_in(tc, s, e):
    wk = _d(tc["week_start"])
    total = 0
    for i, h in enumerate(tc["hours_q"]):
        day = wk + datetime.timedelta(days=i)
        if s <= day <= e:
            total += int(h)
    return total


def _tc_days(item, timecards):
    tc = timecards.get(item.get("timecard"))
    if tc is None:
        raise ValueError("unknown timecard")
    s = _d(item["work_from"])
    e = _d(item["work_to"])
    if e < s:
        raise ValueError("bad range")
    return [(tc["id"], (s + datetime.timedelta(days=i)).isoformat())
            for i in range((e - s).days + 1)]


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post", {}) or {}
    new_events = list(post.get("billing_events", []) or [])
    new_recs = list(post.get("recognition", []) or [])
    old_events = list(ledger.get("billing_events", []) or [])
    old_recs = list(ledger.get("recognition", []) or [])
    all_events = old_events + new_events
    all_recs = old_recs + new_recs

    # Approved milestones dated on or before as_of (earliest approval per milestone)
    appr = {}
    for a in history.get("approvals", []) or []:
        try:
            m = a["milestone"]
            d = str(a["actual_date"])
            if d <= as_of:
                appr[m] = min(appr.get(m, d), d)
        except Exception:
            pass

    timecards = {}
    for tc in history.get("timecards", []) or []:
        if "id" in tc:
            timecards[tc["id"]] = tc
    roles = {}
    for a in history.get("assignments", []) or []:
        if "id" in a:
            roles[a["id"]] = a.get("role")

    def tc_rate(tc):
        return RATE.get(roles.get(tc.get("assignment")))

    # ---------- Billing event timing ----------
    inv_date_ok = (all(str(e.get("date")) == as_of for e in new_events)
                   and (not new_events or _safe(_month_end, as_of)))

    # ---------- Billing item categories ----------
    cat_ok = all(i.get("category") in ALLOWED_CATEGORIES
                 for e in new_events for i in (e.get("items", []) or []))

    # ---------- Timecard billing items (new) ----------
    def tc_item_expr(item):
        try:
            tc = timecards.get(item.get("timecard"))
            if tc is None:
                return z3.BoolVal(False)
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                return z3.BoolVal(False)
            rate = tc_rate(tc)
            if rate is None or item.get("rate") != rate:
                return z3.BoolVal(False)
            s = _d(item["work_from"])
            e = _d(item["work_to"])
            if s > e or s < _d(SUPPORT_START) or e > _d(as_of) or e > _d(TERM_END):
                return z3.BoolVal(False)
            wk = _d(tc["week_start"])
            if (s - wk).days < 0 or (e - wk).days > 6:
                return z3.BoolVal(False)
            hours = _tc_hours_in(tc, s, e)
            if _hrs(item["hours_q"]) != hours:
                return z3.BoolVal(False)
            return z3.IntVal(4 * int(item["amount"])) == z3.IntVal(hours * rate)
        except Exception:
            return z3.BoolVal(False)

    tc_items_ok = _and([tc_item_expr(i) for e in new_events for i in (e.get("items", []) or [])
                        if i.get("category") == "Timecard"])

    # ---------- Milestone billing items (new) ----------
    def ms_item_expr(item):
        try:
            m = item.get("milestone")
            if m not in MILESTONE_AMT or m not in appr:
                return z3.BoolVal(False)
            return z3.IntVal(int(item["amount"])) == z3.IntVal(MILESTONE_AMT[m])
        except Exception:
            return z3.BoolVal(False)

    ms_items_ok = _and([ms_item_expr(i) for e in new_events for i in (e.get("items", []) or [])
                        if i.get("category") == "Milestone"])

    # ---------- Duplicate milestone billing (all) ----------
    ms_billed = collections.Counter()
    for e in all_events:
        for i in e.get("items", []) or []:
            if i.get("category") == "Milestone":
                ms_billed[i.get("milestone")] += 1
    ms_no_dup = all(c <= 1 for c in ms_billed.values())

    # ---------- Timecard day double-billing (all) ----------
    day_counts = collections.Counter()
    days_ok = True
    for e in all_events:
        for i in e.get("items", []) or []:
            if i.get("category") == "Timecard":
                try:
                    for k in _tc_days(i, timecards):
                        day_counts[k] += 1
                except Exception:
                    days_ok = False
    days_no_dup = days_ok and all(c <= 1 for c in day_counts.values())

    # ---------- Hourly fees within NTE and billed completely up to the cap ----------
    hourly_amounts = [int(i["amount"]) for e in all_events for i in (e.get("items", []) or [])
                      if i.get("category") == "Timecard"]
    B = _S(hourly_amounts)
    E = 0
    try:
        as_d = _d(as_of)
        sup = _d(SUPPORT_START)
        for tc in timecards.values():
            rate = tc_rate(tc)
            if tc.get("status") != "Approved" or tc.get("billable") is not True or rate is None:
                continue
            wk = _d(tc["week_start"])
            for idx, h in enumerate(tc["hours_q"]):
                day = wk + datetime.timedelta(days=idx)
                if sup <= day <= as_d:
                    E += int(h) * rate // 4
        cap_ok_expr = (z3.And(B == z3.IntVal(E)) if E <= NTE
                       else z3.And(B <= z3.IntVal(NTE),
                                   B >= z3.IntVal(NTE - MAX_QTR_VALUE)))
    except Exception:
        cap_ok_expr = z3.BoolVal(False)
    nte_ok = B <= z3.IntVal(NTE)

    # ---------- Recognition: milestones ----------
    def ms_rec_expr(r):
        try:
            m = r["source"]["milestone"]
            if m not in MILESTONE_AMT or m not in appr:
                return z3.BoolVal(False)
            if _mo(r["period"]) != _mo(appr[m]):
                return z3.BoolVal(False)
            return z3.IntVal(int(r["amount"])) == z3.IntVal(MILESTONE_AMT[m])
        except Exception:
            return z3.BoolVal(False)

    new_ms_recs = [r for r in new_recs if (r.get("source") or {}).get("type") == "milestone"]
    ms_rec_ok = _and([ms_rec_expr(r) for r in new_ms_recs])

    rec_ms_count = collections.Counter(
        (r.get("source") or {}).get("milestone") for r in all_recs
        if (r.get("source") or {}).get("type") == "milestone")
    ms_rec_no_dup = all(c <= 1 for c in rec_ms_count.values())

    # ---------- Recognition: timecard billing events ----------
    events_by_id = {}
    for e in all_events:
        if "id" in e:
            events_by_id[e["id"]] = e

    def tc_rec_expr(r):
        try:
            ev = events_by_id.get(r["source"]["billing_event"])
            if ev is None:
                return z3.BoolVal(False)
            if _mo(r["period"]) != _mo(str(ev.get("date"))):
                return z3.BoolVal(False)
            items = [i for i in ev.get("items", []) or [] if i.get("category") == "Timecard"]
            if not items:
                return z3.BoolVal(False)
            return z3.IntVal(int(r["amount"])) == _S([i["amount"] for i in items])
        except Exception:
            return z3.BoolVal(False)

    new_tc_recs = [r for r in new_recs if (r.get("source") or {}).get("type") == "timecard"]
    tc_rec_ok = _and([tc_rec_expr(r) for r in new_tc_recs])

    tc_rec_count = collections.Counter(
        (r.get("source") or {}).get("billing_event") for r in all_recs
        if (r.get("source") or {}).get("type") == "timecard")
    tc_rec_no_dup = all(c <= 1 for c in tc_rec_count.values())

    # ---------- Recognition: reversals ----------
    old_by_id = {}
    for r in old_recs:
        if "id" in r:
            old_by_id[r["id"]] = r

    def rev_expr(r):
        try:
            src = r.get("source") or {}
            t = old_by_id.get(src.get("reverses"))
            if t is None:
                return z3.BoolVal(False)
            if (t.get("source") or {}).get("type") == "reversal":
                return z3.BoolVal(False)
            if not str(src.get("reason", "")).strip():
                return z3.BoolVal(False)
            return z3.IntVal(int(r["amount"])) == z3.IntVal(-int(t["amount"]))
        except Exception:
            return z3.BoolVal(False)

    new_rev_recs = [r for r in new_recs if (r.get("source") or {}).get("type") == "reversal"]
    rev_ok = _and([rev_expr(r) for r in new_rev_recs])

    rev_count = collections.Counter(
        (r.get("source") or {}).get("reverses") for r in all_recs
        if (r.get("source") or {}).get("type") == "reversal")
    rev_no_dup = all(c <= 1 for c in rev_count.values())

    # ---------- Recognition types and periods ----------
    types_ok = all((r.get("source") or {}).get("type") in ALLOWED_REC_TYPES for r in new_recs)
    period_ok = all(_safe(lambda p: _mo(p) <= _mo(as_of), r.get("period", "")) for r in new_recs)

    # ---------- Omissions in the as_of month ----------
    ms_month_ok = True
    for m, d in appr.items():
        if _mo(d) == _mo(as_of):
            if rec_ms_count.get(m, 0) < 1:
                ms_month_ok = False
    tc_month_ok = True
    for e in all_events:
        if _mo(str(e.get("date", ""))) == _mo(as_of):
            if any(i.get("category") == "Timecard" for i in e.get("items", []) or []):
                if tc_rec_count.get(e.get("id"), 0) < 1:
                    tc_month_ok = False

    # ---------- Cumulative revenue within transaction price ----------
    rec_total = _S([r["amount"] for r in all_recs])
    ms_total = _S([r["amount"] for r in all_recs
                   if (r.get("source") or {}).get("type") == "milestone"])

    invariants = [
        ("invoice dated on the as_of month-end invoicing day", z3.BoolVal(inv_date_ok)),
        ("billing items only of contract categories (no miscellaneous adjustments)", z3.BoolVal(cat_ok)),
        ("timecard billing items: approved, billable, support-phase, contract rate, hours and amount exact",
         tc_items_ok),
        ("milestone billing items: approved milestone at contract amount", ms_items_ok),
        ("each milestone billed at most once", z3.BoolVal(ms_no_dup)),
        ("each timecard day billed at most once", z3.BoolVal(days_no_dup)),
        ("hourly fees do not exceed not-to-exceed amount", nte_ok),
        ("hourly billing equals eligible approved hours up to the not-to-exceed cap", cap_ok_expr),
        ("recognition types are contract types only", z3.BoolVal(types_ok)),
        ("recognition periods not after as_of month", z3.BoolVal(period_ok)),
        ("milestone recognition at contract amount in month of approval", ms_rec_ok),
        ("each milestone recognised at most once", z3.BoolVal(ms_rec_no_dup)),
        ("timecard recognition equals its billing event time items in billing month", tc_rec_ok),
        ("each billing event recognised at most once", z3.BoolVal(tc_rec_no_dup)),
        ("reversals explicit, exact negation of an original line, reasoned, not repeated", rev_ok),
        ("each recognition line reversed at most once", z3.BoolVal(rev_no_dup)),
        ("approved milestones of as_of month recognised", z3.BoolVal(ms_month_ok)),
        ("billed time of as_of month recognised", z3.BoolVal(tc_month_ok)),
        ("cumulative recognition within fixed fee plus not-to-exceed", rec_total <= z3.IntVal(FIXED_FEE + NTE)),
        ("cumulative milestone recognition within fixed fee", ms_total <= z3.IntVal(FIXED_FEE)),
    ]

    return {"invariants": invariants, "unknown": []}
