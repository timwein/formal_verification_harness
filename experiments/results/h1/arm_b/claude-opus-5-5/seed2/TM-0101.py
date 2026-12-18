import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration
# Sablewood Analytics, Inc. -> Orchard Valley Health System (T&M SOW)
# Agreement date 2026-04-27.  No change orders recorded in this module.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 4, 27)
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)
NTE_CAP = 110_200_000  # $1,102,000.00 in cents, hourly fees

RATES = {  # cents per hour, by role, on the day the work is performed
    "Senior Consultant": 20500,
    "Developer": 19500,
    "Business Analyst": 15000,
    "QA Analyst": 13000,
    "Project Coordinator": 13000,
}

APPROVED = "Approved"


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _g(d, k, default=None):
    if isinstance(d, dict):
        return d.get(k, default)
    return default


def _lst(v):
    return v if isinstance(v, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    as_of_s = _g(action, "as_of")
    as_of = _pd(as_of_s)
    if as_of is None:
        add("action has a valid as_of date", False)
        return {"invariants": inv, "unknown": unknown}
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    add("posting is made on the last day of a month", as_of.day == last_day)
    period = as_of_s[:7]

    # ---------------- history (facts dated on or before as_of) -------------
    assignments = {}
    for a in _lst(_g(history, "assignments")):
        aid = _g(a, "id")
        if isinstance(aid, str):
            assignments[aid] = a

    timecards = {}
    for t in _lst(_g(history, "timecards")):
        tid = _g(t, "id")
        ws = _pd(_g(t, "week_start"))
        if not isinstance(tid, str) or ws is None or ws > as_of:
            continue
        timecards[tid] = t

    def tc_info(tid):
        """Return (week_start, hours list, role rate or None, eligible bool) or None."""
        t = timecards.get(tid)
        if t is None:
            return None
        ws = _pd(_g(t, "week_start"))
        hrs = _g(t, "hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7 or any(_int(h) is None or h < 0 for h in hrs):
            return None
        a = assignments.get(_g(t, "assignment"))
        role = _g(a, "role")
        rate = RATES.get(role) if isinstance(role, str) else None
        eligible = (_g(t, "status") == APPROVED and _g(t, "billable") is True and rate is not None)
        return ws, hrs, rate, eligible

    # ---------------- ledger + post ----------------------------------------
    old_bes = [b for b in _lst(_g(ledger, "billing_events")) if isinstance(b, dict)]
    old_rts = [r for r in _lst(_g(ledger, "recognition")) if isinstance(r, dict)]
    post = _g(action, "post", {})
    new_bes_raw = _lst(_g(post, "billing_events"))
    new_rts_raw = _lst(_g(post, "recognition"))

    for i, b in enumerate(new_bes_raw):
        if not isinstance(b, dict):
            add(f"billing event #{i} is well formed", False)
    for i, r in enumerate(new_rts_raw):
        if not isinstance(r, dict):
            add(f"recognition line #{i} is well formed", False)
    new_bes = [b for b in new_bes_raw if isinstance(b, dict)]
    new_rts = [r for r in new_rts_raw if isinstance(r, dict)]

    old_be_ids = {_g(b, "id") for b in old_bes}
    old_rt_ids = {_g(r, "id") for r in old_rts}

    # billing event identity / dating
    seen = set()
    for b in new_bes:
        bid = _g(b, "id")
        add(f"billing event {bid} has a new unique id",
            isinstance(bid, str) and bid not in old_be_ids and bid not in seen)
        seen.add(bid)
        add(f"billing event {bid} is dated the posting date {as_of_s}", _g(b, "date") == as_of_s)
        add(f"billing event {bid} has a list of items", isinstance(_g(b, "items"), list))

    # collect all timecard items
    def be_items(b):
        return [it for it in _lst(_g(b, "items"))]

    def item_amount(it):
        a = _int(_g(it, "amount"))
        return a if a is not None else 0

    all_tc_items = []  # (be_id, item, is_new)
    for b in old_bes:
        for it in be_items(b):
            if _g(it, "category") == "Timecard":
                all_tc_items.append((_g(b, "id"), it, False))
    for b in new_bes:
        for it in be_items(b):
            if isinstance(it, dict) and _g(it, "category") == "Timecard":
                all_tc_items.append((_g(b, "id"), it, True))

    total_billed = sum(item_amount(it) for _, it, _n in all_tc_items)
    total_billed_z = z3.IntVal(total_billed)

    add("cumulative hourly fees invoiced do not exceed the not-to-exceed amount $1,102,000",
        total_billed_z <= z3.IntVal(NTE_CAP))

    # validate new items
    for b in new_bes:
        bid = _g(b, "id")
        for k, it in enumerate(be_items(b)):
            tag = f"{bid} item {k}"
            if not isinstance(it, dict):
                add(f"{tag} is well formed", False)
                continue
            cat = _g(it, "category")
            if cat != "Timecard":
                add(f"{tag}: only hourly timecard charges are billable under this T&M SOW (got {cat})", False)
                continue
            tid = _g(it, "timecard")
            info = tc_info(tid)
            if info is None:
                add(f"{tag}: timecard {tid} exists and is dated on or before {as_of_s}", False)
                continue
            ws, hrs, rate, eligible = info
            t = timecards[tid]
            add(f"{tag}: timecard {tid} is Approved", _g(t, "status") == APPROVED)
            add(f"{tag}: timecard {tid} is billable", _g(t, "billable") is True)
            add(f"{tag}: timecard {tid} has a role with a contract rate", rate is not None)
            wf = _pd(_g(it, "work_from"))
            wt = _pd(_g(it, "work_to"))
            hq = _int(_g(it, "hours_q"))
            ir = _int(_g(it, "rate"))
            amt = _int(_g(it, "amount"))
            ok_fields = wf is not None and wt is not None and hq is not None and ir is not None and amt is not None
            add(f"{tag}: has valid dates, hours, rate and amount", ok_fields)
            if not ok_fields:
                continue
            week_end = ws + datetime.timedelta(days=6)
            add(f"{tag}: work range is ordered and within the timecard week",
                wf <= wt and ws <= wf and wt <= week_end)
            add(f"{tag}: work is within the Term 2026-05-18 to 2027-02-09",
                TERM_START <= wf and wt <= TERM_END)
            add(f"{tag}: work is performed on or before the invoice date", wt <= as_of)
            if rate is not None:
                add(f"{tag}: rate equals the contract rate for the role",
                    z3.IntVal(ir) == z3.IntVal(rate))
            add(f"{tag}: amount equals hours times rate",
                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(ir))
            add(f"{tag}: billed hours are positive", z3.IntVal(hq) > 0)
            if wf <= wt and ws <= wf and wt <= week_end:
                range_h = sum(hrs[(wf - ws).days + j] for j in range((wt - wf).days + 1))
                add(f"{tag}: billed hours do not exceed hours worked in the range",
                    z3.IntVal(hq) <= z3.IntVal(range_h))
                q = (rate if rate is not None else ir) // 4
                add(f"{tag}: all hours in the range are billed unless the NTE cap prevents it",
                    z3.Or(z3.IntVal(hq) == z3.IntVal(range_h),
                          total_billed_z + z3.IntVal(q) > z3.IntVal(NTE_CAP)))

    # no double billing: per timecard, ranges must not overlap
    ranges_by_tc = {}
    for bid, it, is_new in all_tc_items:
        wf = _pd(_g(it, "work_from"))
        wt = _pd(_g(it, "work_to"))
        tid = _g(it, "timecard")
        if wf is None or wt is None or not isinstance(tid, str):
            continue
        ranges_by_tc.setdefault(tid, []).append((wf, wt, is_new, bid))
    for tid, rs in ranges_by_tc.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b2 = rs[i], rs[j]
                if not (a[2] or b2[2]):
                    continue
                overlap = a[0] <= b2[1] and b2[0] <= a[1]
                add(f"timecard {tid} work {a[0]}..{a[1]} ({a[3]}) and {b2[0]}..{b2[1]} ({b2[3]}) not billed twice",
                    not overlap)

    # completeness: approved billable hours to date must be invoiced (unless NTE cap binds)
    for tid in sorted(timecards):
        info = tc_info(tid)
        if info is None:
            continue
        ws, hrs, rate, eligible = info
        if not eligible:
            continue
        rs = ranges_by_tc.get(tid, [])
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if hrs[i] <= 0 or d < TERM_START or d > TERM_END or d > as_of:
                continue
            covered = any(r[0] <= d <= r[1] for r in rs)
            if not covered:
                add(f"approved billable hours on timecard {tid} for {d.isoformat()} are invoiced by month end",
                    total_billed_z + z3.IntVal(rate // 4) > z3.IntVal(NTE_CAP))

    # ---------------- revenue recognition ----------------------------------
    all_rts = old_rts + new_rts
    rt_by_id = {}
    for r in all_rts:
        rid = _g(r, "id")
        if isinstance(rid, str) and rid not in rt_by_id:
            rt_by_id[rid] = r

    new_be_ids = {_g(b, "id") for b in new_bes}
    seen_rt = set()
    touched_bes = set(x for x in new_be_ids if isinstance(x, str))
    reversed_targets = {}
    for r in old_rts:
        src = _g(r, "source")
        if _g(src, "type") == "reversal":
            reversed_targets[_g(src, "reverses")] = reversed_targets.get(_g(src, "reverses"), 0) + 1

    for r in new_rts:
        rid = _g(r, "id")
        add(f"recognition {rid} has a new unique id",
            isinstance(rid, str) and rid not in old_rt_ids and rid not in seen_rt)
        seen_rt.add(rid)
        add(f"recognition {rid} is in the posting month {period}", _g(r, "period") == period)
        amt = _int(_g(r, "amount"))
        add(f"recognition {rid} has an integer amount", amt is not None)
        if amt is None:
            amt = 0
        src = _g(r, "source")
        st = _g(src, "type")
        if st == "timecard":
            be = _g(src, "billing_event")
            add(f"recognition {rid}: revenue is recognised when invoiced, for an invoice in this posting",
                isinstance(be, str) and be in new_be_ids)
            add(f"recognition {rid}: amount is positive", z3.IntVal(amt) > 0)
            if isinstance(be, str):
                touched_bes.add(be)
        elif st == "reversal":
            tgt = _g(src, "reverses")
            target = rt_by_id.get(tgt) if isinstance(tgt, str) else None
            add(f"recognition {rid}: reverses an existing line", target is not None and target is not r)
            reason = _g(src, "reason")
            add(f"recognition {rid}: reversal has a stated reason", isinstance(reason, str) and reason.strip() != "")
            if target is not None:
                tsrc = _g(target, "source")
                add(f"recognition {rid}: does not reverse a reversal", _g(tsrc, "type") != "reversal")
                tamt = _int(_g(target, "amount")) or 0
                add(f"recognition {rid}: reversal amount exactly negates line {tgt}",
                    z3.IntVal(amt) == z3.IntVal(-tamt))
                cnt = reversed_targets.get(tgt, 0)
                add(f"recognition {rid}: line {tgt} is reversed at most once", cnt == 0)
                reversed_targets[tgt] = cnt + 1
                if _g(tsrc, "type") == "timecard" and isinstance(_g(tsrc, "billing_event"), str):
                    touched_bes.add(_g(tsrc, "billing_event"))
        else:
            add(f"recognition {rid}: source type {st} is not allowed under this T&M SOW", False)

    # revenue per invoice equals the hourly fees invoiced
    be_amount = {}
    for b in old_bes + new_bes:
        bid = _g(b, "id")
        if not isinstance(bid, str):
            continue
        be_amount[bid] = be_amount.get(bid, 0) + sum(
            item_amount(it) for it in be_items(b) if _g(it, "category") == "Timecard")

    def line_be(r):
        src = _g(r, "source")
        st = _g(src, "type")
        if st == "timecard":
            return _g(src, "billing_event")
        if st == "reversal":
            t = rt_by_id.get(_g(src, "reverses"))
            if t is not None and _g(_g(t, "source"), "type") == "timecard":
                return _g(_g(t, "source"), "billing_event")
        return None

    for be in sorted(touched_bes):
        rec = [z3.IntVal(_int(_g(r, "amount")) or 0) for r in all_rts if line_be(r) == be]
        rec_sum = z3.Sum(rec) if rec else z3.IntVal(0)
        add(f"revenue recognised for invoice {be} equals its hourly fees invoiced",
            rec_sum == z3.IntVal(be_amount.get(be, 0)))

    all_rev = [z3.IntVal(_int(_g(r, "amount")) or 0) for r in all_rts]
    total_rev = z3.Sum(all_rev) if all_rev else z3.IntVal(0)
    add("cumulative revenue does not exceed the not-to-exceed amount", total_rev <= z3.IntVal(NTE_CAP))
    add("cumulative revenue does not exceed cumulative hourly fees invoiced", total_rev <= total_billed_z)

    return {"invariants": inv, "unknown": unknown}
