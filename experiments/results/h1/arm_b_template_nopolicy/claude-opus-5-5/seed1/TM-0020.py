import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (Time and Materials), Legacy Data Remediation.
# Alder & Finch Consulting, LLP for the City of Easton Falls.
# No change orders have been provided, so these terms apply throughout.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATES = {"Engagement Manager": 31500, "Consultant": 19000}  # cents per hour
NTE = 26600000                                              # $266,000 in cents
MAX_QUARTER_VALUE = max(RATES.values()) // 4                # value of 1/4 hour at the top rate
ALLOWED_BILL_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    invs = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, conds):
        if not conds:
            invs.append((name, T))
        else:
            invs.append((name, z3.And(*conds)))

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    as_of = _d(action.get("as_of"))
    as_of_ok = as_of is not None
    add("valid as_of date", [z3.BoolVal(as_of_ok)])
    if not as_of_ok:
        return {"invariants": invs, "unknown": unknown}
    period = "%04d-%02d" % (as_of.year, as_of.month)
    month_end = calendar.monthrange(as_of.year, as_of.month)[1] == as_of.day
    add("posting at month end", [z3.BoolVal(month_end)])

    # ---------------- history ----------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        if a.get("id") is not None and a.get("id") not in assignments:
            assignments[a.get("id")] = a
    timecards = {}
    for tc in _lst(history.get("timecards")):
        tc = _dct(tc)
        ws = _d(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        if tc.get("id") is not None and tc.get("id") not in timecards:
            timecards[tc.get("id")] = tc

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        return _dct(a).get("role") if a is not None else None

    def tc_eligible(tc):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and tc_role(tc) in RATES)

    def tc_days(tc):
        ws = _d(tc.get("week_start"))
        res = {}
        hq = _lst(tc.get("hours_q"))
        if ws is None:
            return res
        for i in range(min(7, len(hq))):
            h = _i(hq[i])
            if h is None:
                h = 0
            res[ws + datetime.timedelta(days=i)] = h
        return res

    # Value of all approved, billable, in-term work dated on or before as_of
    eligible_value = 0
    for tid, tc in timecards.items():
        if not tc_eligible(tc):
            continue
        rate = RATES[tc_role(tc)]
        for day, h in tc_days(tc).items():
            if TERM_START <= day <= TERM_END and day <= as_of and h > 0:
                eligible_value += h * rate // 4
    cap_binding = eligible_value > NTE

    # ---------------- ledger + post ----------------
    old_bes = [_dct(b) for b in _lst(ledger.get("billing_events"))]
    new_bes = [_dct(b) for b in _lst(post.get("billing_events"))]
    old_rec = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_rec = [_dct(r) for r in _lst(post.get("recognition"))]

    def item_days(it):
        wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
        if wf is None or wt is None or wt < wf or (wt - wf).days > 31:
            return set()
        return {wf + datetime.timedelta(days=k) for k in range((wt - wf).days + 1)}

    # Billing event structure
    old_be_ids = [b.get("id") for b in old_bes]
    be_struct = []
    seen = set(old_be_ids)
    for b in new_bes:
        bid = b.get("id")
        be_struct.append(z3.BoolVal(isinstance(bid, str) and bid not in seen))
        seen.add(bid)
        be_struct.append(z3.BoolVal(_d(b.get("date")) == as_of))
        be_struct.append(z3.BoolVal(isinstance(b.get("items"), list) and len(b.get("items")) > 0))
    add("billing events unique, dated as_of, non-empty", be_struct)

    # Allowed categories
    cat_conds = []
    for b in new_bes:
        for it in _lst(b.get("items")):
            it = _dct(it)
            cat_conds.append(z3.BoolVal(it.get("category") in ALLOWED_BILL_CATEGORIES))
    add("only timecard items allowed under T&M SOW", cat_conds)

    # Per-item checks for new timecard items
    src_conds, date_conds, rate_conds, amt_conds, hrs_conds = [], [], [], [], []
    for b in new_bes:
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") != "Timecard":
                continue
            tc = timecards.get(it.get("timecard"))
            if tc is None:
                src_conds.append(F)
                continue
            src_conds.append(z3.BoolVal(tc_eligible(tc)))
            ws = _d(tc.get("week_start"))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            ok = (ws is not None and wf is not None and wt is not None and wf <= wt
                  and wf >= ws and wt <= ws + datetime.timedelta(days=6)
                  and wf >= TERM_START and wt <= TERM_END and wt <= as_of)
            date_conds.append(z3.BoolVal(ok))
            role = tc_role(tc)
            rate = _i(it.get("rate"))
            hq = _i(it.get("hours_q"))
            amt = _i(it.get("amount"))
            if role not in RATES or rate is None:
                rate_conds.append(F)
            else:
                rate_conds.append(z3.IntVal(rate) == z3.IntVal(RATES[role]))
            if rate is None or hq is None or amt is None:
                amt_conds.append(F)
            else:
                amt_conds.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
            if hq is None or not ok:
                hrs_conds.append(F)
            else:
                dh = tc_days(tc)
                rng = sum(dh.get(d, 0) for d in item_days(it))
                if cap_binding:
                    hrs_conds.append(z3.And(z3.IntVal(hq) > 0, z3.IntVal(hq) <= z3.IntVal(rng)))
                else:
                    hrs_conds.append(z3.And(z3.IntVal(hq) > 0, z3.IntVal(hq) == z3.IntVal(rng)))
    add("timecard exists, approved, billable, known role", src_conds)
    add("work dates within week, term and as_of", date_conds)
    add("rate matches role rate", rate_conds)
    add("amount equals hours times rate", amt_conds)
    add("hours match timecard hours for the dates billed", hrs_conds)

    # Duplicate billing of the same timecard days
    all_items = []
    for b in old_bes:
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                all_items.append((False, it))
    for b in new_bes:
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                all_items.append((True, it))
    dup_conds = []
    for i, (is_new, it) in enumerate(all_items):
        if not is_new:
            continue
        di = item_days(it)
        for j, (_, ot) in enumerate(all_items):
            if j == i or ot.get("timecard") != it.get("timecard"):
                continue
            if di & item_days(ot):
                dup_conds.append(F)
    add("no timecard day billed twice", dup_conds)

    # Not-to-exceed and completeness
    billed_amts = []
    for _, it in all_items:
        a = _i(it.get("amount"))
        billed_amts.append(z3.IntVal(a if a is not None else 0))
    billed = z3.Sum(*billed_amts) if billed_amts else z3.IntVal(0)
    add("cumulative fees within not-to-exceed", [billed <= z3.IntVal(NTE)])
    if cap_binding:
        add("all billable hours invoiced up to the cap",
            [z3.IntVal(NTE) - billed < z3.IntVal(MAX_QUARTER_VALUE)])
    else:
        add("all approved billable hours invoiced",
            [billed == z3.IntVal(eligible_value)])

    # ---------------- recognition ----------------
    be_by_id = {}
    for b in old_bes + new_bes:
        if b.get("id") not in be_by_id:
            be_by_id[b.get("id")] = b

    def be_time_total(b):
        s = 0
        for it in _lst(b.get("items")):
            it = _dct(it)
            if it.get("category") == "Timecard":
                a = _i(it.get("amount"))
                s += a if a is not None else 0
        return s

    rec_ids_old = {r.get("id"): r for r in old_rec}
    rec_src, rec_per, rec_amt, rec_rev, rec_id = [], [], [], [], []
    seen_rid = set(rec_ids_old.keys())
    all_rec = old_rec + new_rec
    reversed_ids = {}
    for r in all_rec:
        s = _dct(r.get("source"))
        if s.get("type") == "reversal":
            reversed_ids[s.get("reverses")] = reversed_ids.get(s.get("reverses"), 0) + 1
    for r in new_rec:
        rid = r.get("id")
        rec_id.append(z3.BoolVal(rid is not None and rid not in seen_rid))
        seen_rid.add(rid)
        rec_per.append(z3.BoolVal(r.get("period") == period))
        s = _dct(r.get("source"))
        st = s.get("type")
        rec_src.append(z3.BoolVal(st in ALLOWED_REC_SOURCES))
        amt = _i(r.get("amount"))
        if st == "timecard":
            b = be_by_id.get(s.get("billing_event"))
            if b is None or amt is None:
                rec_amt.append(F)
            else:
                rec_amt.append(z3.IntVal(amt) == z3.IntVal(be_time_total(b)))
                bd = _d(b.get("date"))
                rec_amt.append(z3.BoolVal(bd is not None and bd <= as_of))
                # Net count of active recognition lines for this event must be 1
                cnt = 0
                for x in all_rec:
                    xs = _dct(x.get("source"))
                    if xs.get("type") == "timecard" and xs.get("billing_event") == s.get("billing_event"):
                        cnt += 1 - min(1, reversed_ids.get(x.get("id"), 0))
                rec_amt.append(z3.BoolVal(cnt == 1))
        elif st == "reversal":
            orig = rec_ids_old.get(s.get("reverses"))
            if orig is None:
                for x in new_rec:
                    if x is not r and x.get("id") == s.get("reverses"):
                        orig = x
                        break
            oa = _i(orig.get("amount")) if orig is not None else None
            if orig is None or oa is None or amt is None:
                rec_rev.append(F)
            else:
                rec_rev.append(z3.IntVal(amt) == z3.IntVal(-oa))
                rec_rev.append(z3.BoolVal(bool(s.get("reason"))))
                rec_rev.append(z3.BoolVal(reversed_ids.get(s.get("reverses"), 0) == 1))
                rec_rev.append(z3.BoolVal(_dct(orig.get("source")).get("type") != "reversal"))
    add("recognition line ids unique", rec_id)
    add("recognition in posting month", rec_per)
    add("only time-based revenue sources allowed", rec_src)
    add("revenue equals amount invoiced for time, once per invoice", rec_amt)
    add("reversals explicit and matching", rec_rev)

    # Every new invoice with time items has revenue recognised now
    comp = []
    for b in new_bes:
        if be_time_total(b) == 0 and not any(
                _dct(it).get("category") == "Timecard" for it in _lst(b.get("items"))):
            continue
        found = any(_dct(r.get("source")).get("type") == "timecard"
                    and _dct(r.get("source")).get("billing_event") == b.get("id")
                    for r in new_rec)
        comp.append(z3.BoolVal(found))
    add("revenue recognised for each new invoice", comp)

    # Cumulative revenue within transaction price (NTE)
    ramts = []
    for r in all_rec:
        a = _i(r.get("amount"))
        ramts.append(z3.IntVal(a if a is not None else 0))
    total_rev = z3.Sum(*ramts) if ramts else z3.IntVal(0)
    add("cumulative revenue within not-to-exceed",
        [total_rev <= z3.IntVal(NTE), total_rev >= z3.IntVal(0)])

    return {"invariants": invs, "unknown": unknown}
