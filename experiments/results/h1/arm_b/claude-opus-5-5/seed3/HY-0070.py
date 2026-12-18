import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Northlake Consulting Group / Harborview Regional Transit
# Subscription Billing Launch and Run Support (SOW dated 2026-02-24)
# ---------------------------------------------------------------------------
PROVIDER = "Northlake Consulting Group, LLC"
CLIENT = "Harborview Regional Transit Authority"

TERM_START = datetime.date(2026, 3, 9)
TERM_END_ORIGINAL = datetime.date(2026, 10, 23)

FIXED_FEE_ORIGINAL = 10800000  # $108,000

MILESTONES = {
    "M1": 1650000,   # $16,500
    "M2": 2500000,   # $25,000
    "M3": 3300000,   # $33,000
    "M4": 3350000,   # $33,500
}

SUPPORT_START = datetime.date(2026, 7, 27)

RATES = {
    "Engagement Manager": 26000,
    "Developer": 15500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
MAX_QUARTER_HOUR_VALUE = max(RATES.values()) // 4  # 6500 cents

NTE_ORIGINAL = 17400000  # $174,000

# Change Order No. 1
CO1_EFFECTIVE = datetime.date(2026, 6, 22)
CO1_MILESTONE = "M5"
CO1_MILESTONE_AMOUNT = 2600000  # $26,000

# Change Order No. 2
CO2_EFFECTIVE = datetime.date(2026, 9, 10)
CO2_TERM_END = datetime.date(2027, 1, 8)
CO2_NTE = 22100000  # $221,000

ALLOWED_REC_TYPES = ("milestone", "timecard", "reversal")


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _period(s):
    try:
        if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
            return None
        y = int(s[:4])
        m = int(s[5:])
        if m < 1 or m > 12:
            return None
        return y * 100 + m
    except Exception:
        return None


def _I(v):
    return z3.IntVal(int(v))


FALSE = z3.BoolVal(False)
TRUE = z3.BoolVal(True)


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", FALSE)], "unknown": []}


def _check(history, ledger, action):
    inv = []
    unknown = []

    def add(name, conds):
        conds = list(conds)
        if not conds:
            inv.append((name, TRUE))
        else:
            inv.append((name, z3.And(*conds)))

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        return {"invariants": [("well-formed action", FALSE)], "unknown": []}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", FALSE)], "unknown": []}
    as_of_ord = as_of.toordinal()
    as_of_period = as_of.year * 100 + as_of.month

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v] if isinstance(v, list) else []

    old_bes = lst(ledger, "billing_events")
    new_bes = lst(post, "billing_events")
    old_rec = lst(ledger, "recognition")
    new_rec = lst(post, "recognition")
    all_bes = old_bes + new_bes
    all_rec = old_rec + new_rec

    struct_ok = all(isinstance(b, dict) for b in all_bes) and all(isinstance(r, dict) for r in all_rec)
    add("well-formed records", [TRUE if struct_ok else FALSE])
    all_bes = [b for b in all_bes if isinstance(b, dict)]
    new_bes = [b for b in new_bes if isinstance(b, dict)]
    all_rec = [r for r in all_rec if isinstance(r, dict)]
    new_rec = [r for r in new_rec if isinstance(r, dict)]

    # ---- effective terms at as_of ----
    term_end = CO2_TERM_END if as_of >= CO2_EFFECTIVE else TERM_END_ORIGINAL
    nte = CO2_NTE if as_of >= CO2_EFFECTIVE else NTE_ORIGINAL
    active_ms = dict(MILESTONES)
    if as_of >= CO1_EFFECTIVE:
        active_ms[CO1_MILESTONE] = CO1_MILESTONE_AMOUNT

    # ---- history: approvals ----
    approved = set()
    for a in lst(history, "approvals"):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if d is None or d > as_of or m not in active_ms:
            continue
        if m == CO1_MILESTONE and d < CO1_EFFECTIVE:
            continue
        approved.add(m)

    # ---- history: assignments and timecards ----
    assign_role = {}
    for a in lst(history, "assignments"):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assign_role[a["id"]] = a.get("role")

    tcs = {}
    for t in lst(history, "timecards"):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            tcs[t["id"]] = t

    def day_eligible(d):
        return (d >= SUPPORT_START and d >= TERM_START and d <= term_end and d <= as_of)

    def tc_info(tid):
        """Returns (rate, week_start, hours list) if timecard is billable, else None."""
        t = tcs.get(tid) if isinstance(tid, str) else None
        if t is None:
            return None
        if t.get("status") != "Approved" or t.get("billable") is not True:
            return None
        ws = _date(t.get("week_start"))
        if ws is None or ws > as_of or ws.weekday() != 0:
            return None
        role = assign_role.get(t.get("assignment"))
        if not isinstance(role, str) or role not in RATES:
            return None
        hrs = t.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7:
            return None
        hl = []
        for h in hrs:
            hi = _int(h)
            if hi is None or hi < 0:
                return None
            hl.append(hi)
        return (RATES[role], ws, hl)

    def eligible_hours(info, d_from=None, d_to=None):
        rate, ws, hl = info
        tot = 0
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d_from is not None and d < d_from:
                continue
            if d_to is not None and d > d_to:
                continue
            if day_eligible(d):
                tot += hl[i]
        return tot

    # ---- uniqueness of ids ----
    be_ids = [b.get("id") for b in all_bes]
    add("billing event ids unique", [TRUE if (all(isinstance(i, str) for i in be_ids)
                                             and len(set(be_ids)) == len(be_ids)) else FALSE])
    rec_ids = [r.get("id") for r in all_rec]
    add("recognition ids unique", [TRUE if (all(isinstance(i, str) for i in rec_ids)
                                           and len(set(rec_ids)) == len(rec_ids)) else FALSE])

    # ---- timing of new postings ----
    is_month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    if new_bes or new_rec:
        add("posting at month end", [TRUE if is_month_end else FALSE])
    conds = []
    for b in new_bes:
        d = _date(b.get("date"))
        conds.append(_I(d.toordinal()) == _I(as_of_ord) if d else FALSE)
    add("invoice dated on as_of month end", conds)
    conds = []
    for r in new_rec:
        p = _period(r.get("period"))
        conds.append(_I(p) == _I(as_of_period) if p else FALSE)
    add("recognition in current period", conds)

    # ---- new billing item validation ----
    cat_conds, ms_item_conds, tc_item_conds = [], [], []
    for b in new_bes:
        items = b.get("items")
        if not isinstance(items, list):
            cat_conds.append(FALSE)
            continue
        for it in items:
            if not isinstance(it, dict):
                cat_conds.append(FALSE)
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in active_ms or amt is None:
                    ms_item_conds.append(FALSE)
                    continue
                ms_item_conds.append(_I(amt) == _I(active_ms[m]))
                ms_item_conds.append(TRUE if m in approved else FALSE)
            elif cat == "Timecard":
                info = tc_info(it.get("timecard"))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                wf = _date(it.get("work_from"))
                wt = _date(it.get("work_to"))
                if info is None or hq is None or rate is None or amt is None or wf is None or wt is None:
                    tc_item_conds.append(FALSE)
                    continue
                crate, ws, hl = info
                we = ws + datetime.timedelta(days=6)
                tc_item_conds.append(_I(rate) == _I(crate))
                tc_item_conds.append(_I(amt) * 4 == _I(hq) * _I(rate))
                tc_item_conds.append(_I(hq) > 0)
                tc_item_conds.append(_I(wf.toordinal()) <= _I(wt.toordinal()))
                tc_item_conds.append(_I(wf.toordinal()) >= _I(ws.toordinal()))
                tc_item_conds.append(_I(wt.toordinal()) <= _I(we.toordinal()))
                tc_item_conds.append(_I(wt.toordinal()) <= _I(as_of_ord))
                tc_item_conds.append(_I(hq) <= _I(eligible_hours(info, wf, wt)))
            else:
                # Miscellaneous Adjustments (retainer, true-up, holdback, deposit,
                # minimum top-up, descope WIP) and anything else: not in contract
                cat_conds.append(FALSE)
    add("only contract billing categories", cat_conds)
    add("milestone billed at accepted amount", ms_item_conds)
    add("timecard item valid (approved, billable, rate, period, amount)", tc_item_conds)

    # ---- cumulative milestone billing ----
    ms_billed = {}
    tc_billed_hours = {}
    tm_total = 0
    be_time_total = {}
    for b in all_bes:
        bid = b.get("id")
        items = b.get("items") if isinstance(b.get("items"), list) else []
        tt = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            amt = _int(it.get("amount")) or 0
            if it.get("category") == "Milestone":
                m = it.get("milestone")
                ms_billed[m] = ms_billed.get(m, 0) + amt
            elif it.get("category") == "Timecard":
                tid = it.get("timecard")
                hq = _int(it.get("hours_q")) or 0
                key = tid if isinstance(tid, str) else repr(tid)
                tc_billed_hours[key] = tc_billed_hours.get(key, 0) + hq
                tm_total += amt
                tt += amt
        if isinstance(bid, str):
            be_time_total[bid] = be_time_total.get(bid, 0) + tt

    conds = []
    for m, amt in active_ms.items():
        expected = amt if m in approved else 0
        conds.append(_I(ms_billed.get(m, 0)) == _I(expected))
    for m, v in ms_billed.items():
        if m not in active_ms:
            conds.append(_I(v) == _I(0))
    add("each accepted milestone billed exactly once", conds)

    # ---- cumulative time billing ----
    conds = []
    for tid, hq in tc_billed_hours.items():
        info = tc_info(tid)
        cap = eligible_hours(info) if info else 0
        conds.append(_I(hq) <= _I(cap))
    add("no time billed twice or beyond eligible hours", conds)

    add("not-to-exceed amount", [_I(tm_total) <= _I(nte)])

    eligible_value = 0
    complete_conds = []
    for tid in tcs:
        info = tc_info(tid)
        if info is None:
            continue
        eh = eligible_hours(info)
        eligible_value += eh * info[0] // 4
        complete_conds.append(_I(tc_billed_hours.get(tid, 0)) == _I(eh))
    if eligible_value <= nte:
        add("all approved billable hours invoiced", complete_conds)
    else:
        add("invoiced up to not-to-exceed amount",
            [_I(tm_total) > _I(nte - MAX_QUARTER_HOUR_VALUE)])

    # ---- recognition validation ----
    rec_by_id = {r.get("id"): r for r in all_rec if isinstance(r.get("id"), str)}
    be_by_id = {b.get("id"): b for b in all_bes if isinstance(b.get("id"), str)}

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    type_conds, line_conds, rev_conds = [], [], []
    for r in new_rec:
        s = src(r)
        t = s.get("type")
        amt = _int(r.get("amount"))
        if t not in ALLOWED_REC_TYPES or amt is None:
            type_conds.append(FALSE)
            continue
        if t == "milestone":
            m = s.get("milestone")
            if m not in active_ms or m not in approved:
                line_conds.append(FALSE)
            else:
                line_conds.append(_I(amt) == _I(active_ms[m]))
        elif t == "timecard":
            be = be_by_id.get(s.get("billing_event"))
            bd = _date(be.get("date")) if be else None
            if be is None or bd is None:
                line_conds.append(FALSE)
            else:
                line_conds.append(_I(amt) > 0)
                line_conds.append(_I(bd.year * 100 + bd.month) == _I(_period(r.get("period")) or 0))
        elif t == "reversal":
            tgt_id = s.get("reverses")
            tgt = rec_by_id.get(tgt_id)
            reason = s.get("reason")
            if (tgt is None or tgt_id == r.get("id") or src(tgt).get("type") == "reversal"
                    or not isinstance(reason, str) or not reason.strip()
                    or _int(tgt.get("amount")) is None):
                rev_conds.append(FALSE)
            else:
                rev_conds.append(_I(amt) == -_I(tgt["amount"]))
    add("only contract revenue sources", type_conds)
    add("revenue line valid", line_conds)
    add("reversal explicit and supported", rev_conds)

    # each line reversed at most once
    rev_count = {}
    for r in all_rec:
        s = src(r)
        if s.get("type") == "reversal":
            k = s.get("reverses")
            if isinstance(k, str):
                rev_count[k] = rev_count.get(k, 0) + 1
    add("no line reversed twice", [_I(c) <= 1 for c in rev_count.values()])

    # cumulative recognition by source key
    def key_of(r, depth=0):
        s = src(r)
        t = s.get("type")
        if t == "reversal" and depth == 0:
            tgt = rec_by_id.get(s.get("reverses"))
            return key_of(tgt, 1) if tgt else ("other",)
        if t == "milestone":
            return ("milestone", s.get("milestone"))
        if t == "timecard":
            return ("timecard", s.get("billing_event"))
        return ("other",)

    rec_sum = {}
    for r in all_rec:
        k = key_of(r)
        rec_sum[k] = rec_sum.get(k, 0) + (_int(r.get("amount")) or 0)

    conds = []
    for m, amt in active_ms.items():
        expected = amt if m in approved else 0
        conds.append(_I(rec_sum.get(("milestone", m), 0)) == _I(expected))
    for k, v in rec_sum.items():
        if k[0] == "milestone" and k[1] not in active_ms:
            conds.append(_I(v) == _I(0))
    add("milestone revenue equals accepted milestones", conds)

    conds = []
    for bid, tt in be_time_total.items():
        conds.append(_I(rec_sum.get(("timecard", bid), 0)) == _I(tt))
    for k, v in rec_sum.items():
        if k[0] == "timecard" and k[1] not in be_time_total:
            conds.append(_I(v) == _I(0))
    add("time revenue equals time invoiced", conds)

    conds = []
    if ("other",) in rec_sum:
        conds.append(_I(rec_sum[("other",)]) == _I(0))
    add("no revenue from non-contract sources", conds)

    fixed_fee = FIXED_FEE_ORIGINAL + (CO1_MILESTONE_AMOUNT if as_of >= CO1_EFFECTIVE else 0)
    ms_rev = sum(v for k, v in rec_sum.items() if k[0] == "milestone")
    add("milestone revenue within fixed fee", [_I(ms_rev) <= _I(fixed_fee)])

    return {"invariants": inv, "unknown": unknown}
