import z3
import datetime
from collections import defaultdict, Counter

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics, Inc. / Wexford Hollow University
# Order Management Implementation and Stabilization
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 3, 16)
TERM_START = datetime.date(2026, 4, 6)
TERM_END = datetime.date(2026, 11, 26)
SUPPORT_START = datetime.date(2026, 8, 31)   # Hourly Services start (s.5.1)
CO1_EFFECTIVE = datetime.date(2026, 7, 13)   # Change Order No. 1

BASE_FIXED_FEE = 27000000                    # $270,000
CO1_FIXED_FEE_INCREASE = 5400000             # +$54,000 (M4)

# milestone -> (amount in cents, date from which it exists in the contract)
MILESTONES = {
    "M1": (8300000, AGREEMENT_DATE),
    "M2": (6250000, AGREEMENT_DATE),
    "M3": (12450000, AGREEMENT_DATE),
    "M4": (5400000, CO1_EFFECTIVE),
}

RATES = {  # cents per hour, Exhibit B Part 1
    "Engagement Manager": 27000,
    "Senior Consultant": 22500,
    "Developer": 19500,
    "Consultant": 18000,
    "QA Analyst": 11500,
}

NTE_AMOUNT = 39800000  # $398,000

INV_NAMES = [
    "well_formed_input",
    "posting_dates",
    "unique_ids",
    "allowed_categories",
    "milestone_known_and_effective",
    "milestone_billing_amount",
    "milestone_billed_only_after_acceptance",
    "milestone_billed_on_acceptance",
    "timecard_status_approved_billable",
    "timecard_work_dates",
    "timecard_rate",
    "timecard_amount",
    "timecard_hours",
    "timecard_no_double_billing",
    "hourly_nte",
    "hourly_billing_complete",
    "recognition_well_formed",
    "recognition_positive",
    "reversal_valid",
    "milestone_recognition_amount",
    "milestone_recognition_timing",
    "timecard_recognition_amount",
    "timecard_recognition_timing",
    "fixed_fee_cap",
    "total_recognition_within_price",
]


def _I(v):
    return z3.IntVal(int(v))


def _zsum(vals):
    vals = [z3.IntVal(int(v)) for v in vals]
    if not vals:
        return z3.IntVal(0)
    if len(vals) == 1:
        return vals[0]
    return z3.Sum(vals)


def _to_int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str):
        return None
    try:
        parts = s.split("-")
        if len(parts) != 2:
            return None
        y, m = int(parts[0]), int(parts[1])
        if not (1 <= m <= 12):
            return None
        return y * 12 + m
    except Exception:
        return None


def _mon(d):
    return d.year * 12 + d.month


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _key(x):
    return x if isinstance(x, str) else None


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    conds = defaultdict(list)

    def req(name, expr):
        if isinstance(expr, bool):
            expr = z3.BoolVal(expr)
        conds[name].append(expr)

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    post = _dct(action.get("post"))

    asof = _pdate(action.get("as_of"))
    if asof is None:
        req("posting_dates", False)
        asof = datetime.date(1900, 1, 1)
    asof_o = asof.toordinal()
    asof_m = _mon(asof)

    fixed_fee = BASE_FIXED_FEE + (CO1_FIXED_FEE_INCREASE if asof >= CO1_EFFECTIVE else 0)
    active_ms = {m for m, (_, eff) in MILESTONES.items() if asof >= eff}

    # ---------------- history ----------------
    appr = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = _key(a.get("milestone"))
        d = _pdate(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= asof \
                and d >= MILESTONES[m][1] and d <= TERM_END:
            if m not in appr or d < appr[m]:
                appr[m] = d

    assignments = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        k = _key(a.get("id"))
        if k is not None and k not in assignments:
            assignments[k] = a

    timecards = {}
    for t in _lst(history.get("timecards")):
        t = _dct(t)
        k = _key(t.get("id"))
        if k is not None and k not in timecards:
            timecards[k] = t

    def tc_role(tc):
        a = assignments.get(_key(tc.get("assignment")))
        if a is None:
            return None
        r = a.get("role")
        return r if isinstance(r, str) else None

    def tc_hours(tc):
        h = tc.get("hours_q")
        out = []
        for i in range(7):
            v = None
            if isinstance(h, list) and i < len(h):
                v = _to_int(h[i])
            out.append(v if (v is not None and v >= 0) else 0)
        return out

    # ---------------- billing events ----------------
    bes = []
    for be in _lst(ledger.get("billing_events")):
        bes.append((be, False))
    for be in _lst(post.get("billing_events")):
        bes.append((be, True))

    old_be_ids = set()
    new_be_ids = []
    for be, is_new in bes:
        if not isinstance(be, dict):
            req("well_formed_input", False)
            continue
        bid = _key(be.get("id"))
        if is_new:
            new_be_ids.append(bid)
        elif bid is not None:
            old_be_ids.add(bid)
    for bid in new_be_ids:
        req("unique_ids", z3.BoolVal(bid is not None and bid not in old_be_ids))
    nb = [b for b in new_be_ids if b is not None]
    req("unique_ids", _I(len(nb)) == _I(len(set(nb))))

    ms_items = defaultdict(list)          # m -> [(amount, be_date_ord)]
    tc_day_counts = defaultdict(Counter)  # tcid -> Counter of day ordinals
    tc_billed = defaultdict(int)          # tcid -> billed amount
    be_tc_amounts = defaultdict(list)     # be id -> list of tc item amounts
    be_dates = {}
    all_tc_amounts = []
    all_ms_amounts = []

    for be, is_new in bes:
        if not isinstance(be, dict):
            continue
        bid = _key(be.get("id"))
        bdate = _pdate(be.get("date"))
        if bdate is None:
            req("posting_dates", False)
        elif is_new:
            req("posting_dates", _I(bdate.toordinal()) == _I(asof_o))
        if bid is not None and bid not in be_dates:
            be_dates[bid] = bdate
        bdo = bdate.toordinal() if bdate is not None else None

        items = be.get("items")
        if not isinstance(items, list):
            req("well_formed_input", False)
            items = []
        for it in items:
            if not isinstance(it, dict):
                req("allowed_categories", False)
                continue
            cat = it.get("category")
            if cat == "Milestone":
                m = _key(it.get("milestone"))
                amt = _to_int(it.get("amount"))
                if amt is None:
                    req("milestone_billing_amount", False)
                    amt = 0
                all_ms_amounts.append(amt)
                if m not in active_ms:
                    req("milestone_known_and_effective", False)
                    continue
                ms_items[m].append((amt, bdo))
            elif cat == "Timecard":
                tcid = _key(it.get("timecard"))
                tc = timecards.get(tcid)
                amt = _to_int(it.get("amount"))
                hq = _to_int(it.get("hours_q"))
                rate = _to_int(it.get("rate"))
                wf = _pdate(it.get("work_from"))
                wt = _pdate(it.get("work_to"))
                amt_v = amt if amt is not None else 0
                all_tc_amounts.append(amt_v)
                if bid is not None:
                    be_tc_amounts[bid].append(amt_v)
                if tcid is not None:
                    tc_billed[tcid] += amt_v

                if tc is None:
                    req("timecard_status_approved_billable", False)
                    req("timecard_rate", False)
                    req("timecard_work_dates", False)
                    req("timecard_hours", False)
                    continue
                req("timecard_status_approved_billable",
                    z3.BoolVal(tc.get("status") == "Approved" and tc.get("billable") is True))

                role = tc_role(tc)
                if role not in RATES or rate is None:
                    req("timecard_rate", False)
                else:
                    req("timecard_rate", _I(rate) == _I(RATES[role]))

                if amt is None or hq is None or rate is None:
                    req("timecard_amount", False)
                else:
                    req("timecard_amount",
                        z3.And(_I(hq) * _I(rate) == _I(4) * _I(amt), _I(amt) >= _I(0)))

                ws = _pdate(tc.get("week_start"))
                if ws is None or wf is None or wt is None or bdo is None:
                    req("timecard_work_dates", False)
                    req("timecard_hours", False)
                    continue
                wso, wfo, wto = ws.toordinal(), wf.toordinal(), wt.toordinal()
                req("timecard_work_dates", z3.And(
                    _I(wfo) >= _I(wso),
                    _I(wfo) <= _I(wto),
                    _I(wto) <= _I(wso + 6),
                    _I(wfo) >= _I(SUPPORT_START.toordinal()),
                    _I(wto) <= _I(TERM_END.toordinal()),
                    _I(wto) <= _I(asof_o),
                    _I(wto) <= _I(bdo)))
                hrs = tc_hours(tc)
                rng = 0
                if wso <= wfo <= wto <= wso + 6:
                    for o in range(wfo, wto + 1):
                        rng += hrs[o - wso]
                        tc_day_counts[tcid][o] += 1
                if hq is None:
                    req("timecard_hours", False)
                else:
                    req("timecard_hours", z3.And(_I(hq) > _I(0), _I(hq) <= _I(rng)))
            else:
                # Miscellaneous Adjustments (retainer, true-up, holdback, deposit,
                # minimum top-up, descope WIP) and anything else are not provided
                # for by this contract.
                req("allowed_categories", False)

    # milestone billing
    for m in MILESTONES:
        items = ms_items.get(m, [])
        exp = MILESTONES[m][0]
        for amt, bdo in items:
            req("milestone_billing_amount", _I(amt) == _I(exp))
            if m in appr and bdo is not None:
                req("milestone_billed_only_after_acceptance",
                    _I(bdo) >= _I(appr[m].toordinal()))
        if m in appr:
            req("milestone_billed_on_acceptance", _I(len(items)) == _I(1))
        else:
            req("milestone_billed_only_after_acceptance", _I(len(items)) == _I(0))
    req("fixed_fee_cap", _zsum(all_ms_amounts) <= _I(fixed_fee))

    # double billing of timecard days
    overlaps = 0
    for tcid, cnt in tc_day_counts.items():
        for _, c in cnt.items():
            if c > 1:
                overlaps += c - 1
    req("timecard_no_double_billing", _I(overlaps) == _I(0))

    # NTE and completeness of hourly billing
    total_billed = sum(all_tc_amounts)
    req("hourly_nte", _zsum(all_tc_amounts) <= _I(NTE_AMOUNT))

    eligible_total = 0
    short_rates = []
    for tcid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = tc_role(tc)
        ws = _pdate(tc.get("week_start"))
        if role not in RATES or ws is None or ws > asof:
            continue
        hrs = tc_hours(tc)
        q = 0
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if SUPPORT_START <= d <= TERM_END and d <= asof:
                q += hrs[i]
        elig = q * RATES[role] // 4
        eligible_total += elig
        if tc_billed.get(tcid, 0) < elig:
            short_rates.append(RATES[role] // 4)
    min_q = min(short_rates) if short_rates else 0
    B = _zsum(all_tc_amounts)
    E = _I(eligible_total)
    req("hourly_billing_complete",
        z3.Or(B == E, z3.And(B < E, _I(NTE_AMOUNT) - B < _I(min_q))))

    # ---------------- recognition ----------------
    lines = []
    for r in _lst(ledger.get("recognition")):
        lines.append((r, False))
    for r in _lst(post.get("recognition")):
        lines.append((r, True))

    old_r_ids = set()
    new_r_ids = []
    for r, is_new in lines:
        if not isinstance(r, dict):
            req("recognition_well_formed", False)
            continue
        rid = _key(r.get("id"))
        if is_new:
            new_r_ids.append(rid)
        elif rid is not None:
            old_r_ids.add(rid)
    for rid in new_r_ids:
        req("unique_ids", z3.BoolVal(rid is not None and rid not in old_r_ids))
    nr = [x for x in new_r_ids if x is not None]
    req("unique_ids", _I(len(nr)) == _I(len(set(nr))))

    parsed = []  # (id, amount, period, src_type, src)
    originals = {}
    all_rec_amounts = []
    for r, is_new in lines:
        if not isinstance(r, dict):
            continue
        rid = _key(r.get("id"))
        amt = _to_int(r.get("amount"))
        if amt is None:
            req("recognition_well_formed", False)
            amt = 0
        per = _pmonth(r.get("period"))
        if per is None:
            req("recognition_well_formed", False)
        elif is_new:
            req("posting_dates", _I(per) == _I(asof_m))
        src = r.get("source")
        if not isinstance(src, dict):
            req("recognition_well_formed", False)
            src = {}
        typ = src.get("type")
        all_rec_amounts.append(amt)
        rec = (rid, amt, per, typ, src)
        parsed.append(rec)
        if typ != "reversal" and rid is not None and rid not in originals:
            originals[rid] = rec

    rev_by_orig = defaultdict(list)
    for rid, amt, per, typ, src in parsed:
        if typ != "reversal":
            continue
        ref = _key(src.get("reverses"))
        tgt = originals.get(ref)
        reason = src.get("reason")
        req("reversal_valid", _I(amt) < _I(0))
        req("reversal_valid", z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
        if tgt is None:
            req("reversal_valid", False)
            continue
        if tgt[2] is not None and per is not None:
            req("reversal_valid", _I(per) >= _I(tgt[2]))
        rev_by_orig[ref].append(amt)

    for oid, revs in rev_by_orig.items():
        o_amt = originals[oid][1]
        req("reversal_valid", _zsum([o_amt] + revs) >= _I(0))

    def net_parts(rec):
        rid = rec[0]
        if rid is not None and originals.get(rid) is rec:
            return [rec[1]] + rev_by_orig.get(rid, [])
        return [rec[1]]

    ms_groups = defaultdict(list)
    tc_groups = defaultdict(list)
    for rec in parsed:
        rid, amt, per, typ, src = rec
        if typ == "reversal":
            continue
        req("recognition_positive", _I(amt) > _I(0))
        if typ == "milestone":
            m = _key(src.get("milestone"))
            if m not in active_ms:
                req("milestone_known_and_effective", False)
            ms_groups[m].append(rec)
        elif typ == "timecard":
            tc_groups[_key(src.get("billing_event"))].append(rec)
        else:
            req("allowed_categories", False)

    ms_net_total_parts = []
    for m in set(MILESTONES.keys()) | set(ms_groups.keys()):
        recs = ms_groups.get(m, [])
        parts = []
        for rec in recs:
            p = net_parts(rec)
            parts.extend(p)
            if sum(p) != 0:
                if rec[2] is None:
                    req("milestone_recognition_timing", False)
                elif m in appr:
                    req("milestone_recognition_timing", z3.And(
                        _I(rec[2]) >= _I(_mon(appr[m])), _I(rec[2]) <= _I(asof_m)))
        ms_net_total_parts.extend(parts)
        exp = MILESTONES[m][0] if (m in MILESTONES and m in appr) else 0
        req("milestone_recognition_amount", _zsum(parts) == _I(exp))
    req("fixed_fee_cap", _zsum(ms_net_total_parts) <= _I(fixed_fee))

    for k in set(be_tc_amounts.keys()) | set(tc_groups.keys()):
        recs = tc_groups.get(k, [])
        parts = []
        bd = be_dates.get(k) if k is not None else None
        for rec in recs:
            p = net_parts(rec)
            parts.extend(p)
            if sum(p) != 0:
                if rec[2] is None or bd is None:
                    req("timecard_recognition_timing", False)
                else:
                    req("timecard_recognition_timing", _I(rec[2]) == _I(_mon(bd)))
        exp = sum(be_tc_amounts.get(k, [])) if k is not None else 0
        req("timecard_recognition_amount", _zsum(parts) == _I(exp))

    req("total_recognition_within_price",
        _zsum(all_rec_amounts) <= _I(fixed_fee + NTE_AMOUNT))

    invariants = []
    for n in INV_NAMES:
        cs = conds.get(n, [])
        if not cs:
            invariants.append((n, z3.BoolVal(True)))
        elif len(cs) == 1:
            invariants.append((n, cs[0]))
        else:
            invariants.append((n, z3.And(cs)))
    return {"invariants": invariants, "unknown": []}
