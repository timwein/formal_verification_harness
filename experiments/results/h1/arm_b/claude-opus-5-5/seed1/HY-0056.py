import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Halcyon Wharf Partners, LLC / Pinecrest Mutual Insurance
# Order Management Implementation and Stabilization SOW (Agreement 2026-05-01)
# No Change Orders are recorded in the contract.
# ---------------------------------------------------------------------------
TERM_START = "2026-05-18"
TERM_END = "2027-04-29"
FIXED_FEE = 15100000                       # $151,000.00 total fixed fee
MILESTONES = {                             # earned and payable on written acceptance
    "M1": 1600000,                         # $16,000
    "M2": 4800000,                         # $48,000
    "M3": 3200000,                         # $32,000
    "M4": 3235000,                         # $32,350
}
HOLDBACK = 2265000                         # 15% of fixed fee, $22,650, on Final Acceptance
SUPPORT_START = "2026-11-02"               # hourly support starts; earlier hours covered by fixed fee
RATES = {"Consultant": 18500, "QA Analyst": 13500}   # cents per hour
NTE = 12500000                             # $125,000 hourly fee cap
ALLOWED_REC_TYPES = ("milestone", "holdback", "timecard", "reversal")

BAD = -999999999999


def _ord(s):
    try:
        return datetime.date.fromisoformat(str(s)).toordinal()
    except Exception:
        return None


def _month_of_date(s):
    try:
        d = datetime.date.fromisoformat(str(s))
        return d.year * 12 + d.month - 1
    except Exception:
        return None


def _month_of_period(p):
    try:
        s = str(p)
        if len(s) != 7 or s[4] != "-":
            return None
        y = int(s[0:4])
        m = int(s[5:7])
        if not 1 <= m <= 12:
            return None
        return y * 12 + m - 1
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _iv(x):
    return z3.IntVal(x if isinstance(x, int) and not isinstance(x, bool) else BAD)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    try:
        _build(_dict(history), _dict(ledger), _dict(action), inv)
    except Exception:
        inv.append(("input is well formed", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": []}


def _build(history, ledger, action, inv):
    as_of = action.get("as_of")
    aso = _ord(as_of)
    if aso is None:
        inv.append(("action has a valid as_of date", z3.BoolVal(False)))
        return
    as_of_m = _month_of_date(as_of)
    support_o = _ord(SUPPORT_START)
    term_end_o = _ord(TERM_END)

    post = _dict(action.get("post"))

    # ---------------- history (only facts dated on or before as_of) ----------------
    appr = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        o = _ord(a.get("actual_date"))
        if m in MILESTONES and o is not None and o <= aso:
            if m not in appr or o < appr[m]:
                appr[m] = o
    final_acc = max(appr.values()) if len(appr) == len(MILESTONES) else None

    roles = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if "id" in a:
            roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        if "id" in t:
            tcs[t.get("id")] = t

    def tc_ok(t):
        return t is not None and t.get("status") == "Approved" and t.get("billable") is True

    def tc_hours(t):
        h = t.get("hours_q")
        if not isinstance(h, list):
            return [0] * 7
        out = []
        for i in range(7):
            v = _int(h[i]) if i < len(h) else 0
            out.append(v if v is not None and v > 0 else 0)
        return out

    def eligible(t, lo, hi, limit):
        ws = _ord(t.get("week_start"))
        if ws is None:
            return 0
        hrs = tc_hours(t)
        tot = 0
        for i in range(7):
            d = ws + i
            if lo <= d <= hi and d >= support_o and d <= term_end_o and d <= limit:
                tot += hrs[i]
        return tot

    # ---------------- billing ----------------
    old_bes = [(_dict(b), False) for b in _list(ledger.get("billing_events"))]
    new_bes = [(_dict(b), True) for b in _list(post.get("billing_events"))]
    all_bes = old_bes + new_bes

    be_ids = [b.get("id") for b, _ in all_bes]
    for bid in set(map(str, be_ids)):
        cnt = sum(1 for x in be_ids if str(x) == bid)
        inv.append((f"billing event id {bid} unique", z3.IntVal(cnt) <= 1))

    be_by_id = {}
    for b, _ in all_bes:
        be_by_id.setdefault(b.get("id"), b)

    hourly_amounts = []
    billed_hours_by_tc = {}
    ranges = []
    be_tc_total = {}
    ms_billed = {m: 0 for m in MILESTONES}
    hb_billed = 0

    for b, is_new in all_bes:
        bid = b.get("id")
        bdate = _ord(b.get("date"))
        if is_new:
            inv.append((f"{bid} dated on the action date {as_of}",
                        _iv(bdate) == z3.IntVal(aso)))
        if bdate is None:
            inv.append((f"{bid} has a valid date", z3.BoolVal(False)))
            bdate = BAD
        for k, it in enumerate(_list(b.get("items"))):
            it = _dict(it)
            cat = it.get("category")
            tag = f"{bid} item {k}"
            amt = _int(it.get("amount"))
            if cat == "Timecard":
                tcid = it.get("timecard")
                t = tcs.get(tcid)
                inv.append((f"{tag} timecard {tcid} exists, approved and billable",
                            z3.BoolVal(tc_ok(t))))
                role = roles.get(t.get("assignment")) if t is not None else None
                exp_rate = RATES.get(role)
                rate = _int(it.get("rate"))
                hq = _int(it.get("hours_q"))
                wf = _ord(it.get("work_from"))
                wt = _ord(it.get("work_to"))
                ws = _ord(t.get("week_start")) if t is not None else None
                inv.append((f"{tag} rate matches role {role}",
                            z3.And(z3.BoolVal(exp_rate is not None),
                                   _iv(rate) == _iv(exp_rate))))
                inv.append((f"{tag} amount equals hours x rate",
                            _iv(amt) * 4 == _iv(hq) * _iv(rate)))
                inv.append((f"{tag} work range within timecard week and before invoice",
                            z3.And(z3.BoolVal(ws is not None and wf is not None and wt is not None),
                                   _iv(ws) <= _iv(wf), _iv(wf) <= _iv(wt),
                                   _iv(wt) <= _iv(ws) + 6, _iv(wt) <= z3.IntVal(bdate))))
                elig = 0
                if t is not None and wf is not None and wt is not None:
                    elig = eligible(t, wf, wt, bdate)
                inv.append((f"{tag} hours billable (support phase, in term, worked)",
                            z3.And(_iv(hq) > 0, _iv(hq) <= z3.IntVal(elig))))
                hourly_amounts.append(_iv(amt))
                billed_hours_by_tc[tcid] = billed_hours_by_tc.get(tcid, 0) + (hq if hq is not None else 0)
                ranges.append((tcid, wf, wt, tag))
                be_tc_total[bid] = be_tc_total.get(bid, 0) + (amt if amt is not None else BAD)
            elif cat == "Milestone":
                m = it.get("milestone")
                inv.append((f"{tag} milestone {m} defined in contract",
                            z3.BoolVal(m in MILESTONES)))
                if m in MILESTONES:
                    ms_billed[m] += 1
                    inv.append((f"{tag} milestone {m} amount",
                                _iv(amt) == z3.IntVal(MILESTONES[m])))
                    inv.append((f"{tag} milestone {m} accepted before invoicing",
                                z3.And(z3.BoolVal(m in appr),
                                       _iv(appr.get(m)) <= z3.IntVal(bdate))))
            elif cat == "Miscellaneous Adjustment":
                comp = it.get("component")
                if comp == "holdback_release":
                    hb_billed += 1
                    inv.append((f"{tag} holdback amount", _iv(amt) == z3.IntVal(HOLDBACK)))
                    inv.append((f"{tag} holdback only after Final Acceptance",
                                z3.And(z3.BoolVal(final_acc is not None),
                                       _iv(final_acc) <= z3.IntVal(bdate))))
                else:
                    inv.append((f"{tag} adjustment component {comp} not permitted",
                                z3.BoolVal(False)))
            else:
                inv.append((f"{tag} category {cat} not permitted", z3.BoolVal(False)))

    for m in MILESTONES:
        inv.append((f"milestone {m} invoiced at most once", z3.IntVal(ms_billed[m]) <= 1))
        if m in appr:
            inv.append((f"accepted milestone {m} invoiced", z3.IntVal(ms_billed[m]) >= 1))
    inv.append(("holdback invoiced at most once", z3.IntVal(hb_billed) <= 1))
    if final_acc is not None:
        inv.append(("holdback invoiced after Final Acceptance", z3.IntVal(hb_billed) >= 1))

    hourly_total = z3.Sum(hourly_amounts) if hourly_amounts else z3.IntVal(0)
    inv.append(("hourly fees within not-to-exceed", hourly_total <= z3.IntVal(NTE)))

    for i in range(len(ranges)):
        for j in range(i + 1, len(ranges)):
            a, b = ranges[i], ranges[j]
            if a[0] == b[0]:
                inv.append((f"no duplicate time billing {a[3]} vs {b[3]}",
                            z3.Or(_iv(a[2]) < _iv(b[1]), _iv(b[2]) < _iv(a[1]))))

    # omission of approved billable hours (unless NTE exhausted)
    for tcid, t in tcs.items():
        if not tc_ok(t):
            continue
        elig = eligible(t, -10**9, 10**9, aso)
        if elig <= 0:
            continue
        rate = RATES.get(roles.get(t.get("assignment")))
        if rate is None:
            continue
        billed = billed_hours_by_tc.get(tcid, 0)
        inv.append((f"approved hours on {tcid} invoiced",
                    z3.Or(z3.IntVal(elig) - z3.IntVal(billed) <= 0,
                          (z3.IntVal(NTE) - hourly_total) * 4 < z3.IntVal(rate))))

    # ---------------- recognition ----------------
    old_rec = [(_dict(r), False) for r in _list(ledger.get("recognition"))]
    new_rec = [(_dict(r), True) for r in _list(post.get("recognition"))]
    all_rec = old_rec + new_rec

    rec_ids = [r.get("id") for r, _ in all_rec]
    for rid in set(map(str, rec_ids)):
        cnt = sum(1 for x in rec_ids if str(x) == rid)
        inv.append((f"recognition id {rid} unique", z3.IntVal(cnt) <= 1))
    rec_by_id = {}
    for r, _ in all_rec:
        rec_by_id.setdefault(r.get("id"), r)

    def stype(r):
        return _dict(r.get("source")).get("type")

    reversed_count = {}
    for r, is_new in all_rec:
        rid = r.get("id")
        per = _month_of_period(r.get("period"))
        if is_new:
            inv.append((f"{rid} recognised in action month",
                        _iv(per) == z3.IntVal(as_of_m)))
        inv.append((f"{rid} period not after action month",
                    z3.And(z3.BoolVal(per is not None), _iv(per) <= z3.IntVal(as_of_m))))
        if stype(r) == "reversal":
            src = _dict(r.get("source"))
            tgt = src.get("reverses")
            orig = rec_by_id.get(tgt)
            ok = orig is not None and stype(orig) != "reversal" and tgt != rid
            inv.append((f"{rid} reverses an existing line", z3.BoolVal(ok)))
            inv.append((f"{rid} reversal has a reason", z3.BoolVal(bool(src.get("reason")))))
            if ok:
                reversed_count[tgt] = reversed_count.get(tgt, 0) + 1
                inv.append((f"{rid} reversal amount equals original",
                            _iv(_int(r.get("amount"))) == -_iv(_int(orig.get("amount")))))
                inv.append((f"{rid} reversal not before original",
                            _iv(per) >= _iv(_month_of_period(orig.get("period")))))
    for tgt, c in reversed_count.items():
        inv.append((f"line {tgt} reversed at most once", z3.IntVal(c) <= 1))

    effective = [r for r, _ in all_rec
                 if stype(r) != "reversal" and reversed_count.get(r.get("id"), 0) == 0]

    ms_rec = {m: 0 for m in MILESTONES}
    hb_rec = 0
    fixed_amts = []
    tc_rec_by_be = {}
    for r in effective:
        rid = r.get("id")
        t = stype(r)
        src = _dict(r.get("source"))
        amt = _int(r.get("amount"))
        per = _month_of_period(r.get("period"))
        if t not in ALLOWED_REC_TYPES:
            inv.append((f"{rid} source type {t} not permitted", z3.BoolVal(False)))
            continue
        inv.append((f"{rid} amount positive", _iv(amt) > 0))
        if t == "milestone":
            m = src.get("milestone")
            inv.append((f"{rid} milestone {m} defined", z3.BoolVal(m in MILESTONES)))
            if m in MILESTONES:
                ms_rec[m] += 1
                fixed_amts.append(_iv(amt))
                inv.append((f"{rid} milestone {m} revenue amount",
                            _iv(amt) == z3.IntVal(MILESTONES[m])))
                am = None
                if m in appr:
                    am = datetime.date.fromordinal(appr[m]).year * 12 + \
                        datetime.date.fromordinal(appr[m]).month - 1
                inv.append((f"{rid} milestone {m} recognised only after acceptance",
                            z3.And(z3.BoolVal(am is not None), _iv(per) >= _iv(am))))
        elif t == "holdback":
            hb_rec += 1
            fixed_amts.append(_iv(amt))
            inv.append((f"{rid} holdback revenue amount", _iv(amt) == z3.IntVal(HOLDBACK)))
            fm = None
            if final_acc is not None:
                d = datetime.date.fromordinal(final_acc)
                fm = d.year * 12 + d.month - 1
            inv.append((f"{rid} holdback recognised only after Final Acceptance",
                        z3.And(z3.BoolVal(fm is not None), _iv(per) >= _iv(fm))))
        elif t == "timecard":
            beid = src.get("billing_event")
            be = be_by_id.get(beid)
            inv.append((f"{rid} references an invoice with time items",
                        z3.BoolVal(be is not None and beid in be_tc_total)))
            if be is not None:
                inv.append((f"{rid} hourly revenue in invoice month",
                            _iv(per) == _iv(_month_of_date(be.get("date")))))
            tc_rec_by_be.setdefault(beid, []).append(_iv(amt))

    for m in MILESTONES:
        inv.append((f"milestone {m} recognised at most once", z3.IntVal(ms_rec[m]) <= 1))
        if m in appr:
            inv.append((f"accepted milestone {m} recognised", z3.IntVal(ms_rec[m]) >= 1))
    inv.append(("holdback recognised at most once", z3.IntVal(hb_rec) <= 1))
    if final_acc is not None:
        inv.append(("holdback recognised after Final Acceptance", z3.IntVal(hb_rec) >= 1))
    inv.append(("fixed-fee revenue within fixed fee",
                (z3.Sum(fixed_amts) if fixed_amts else z3.IntVal(0)) <= z3.IntVal(FIXED_FEE)))

    for beid, tot in be_tc_total.items():
        lines = tc_rec_by_be.get(beid, [])
        s = z3.Sum(lines) if lines else z3.IntVal(0)
        inv.append((f"hourly revenue equals time invoiced on {beid}", s == z3.IntVal(tot)))
