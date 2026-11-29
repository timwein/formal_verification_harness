import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Brightwater Advisory
# Partners, Inc. / Coppermine Logistics, Inc., Platform Administration Services
# Agreement dated 2026-01-16; CO1 effective 2026-05-01; CO2 effective 2026-06-01
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2026, 7, 31)
MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]

# Monthly fee in cents. CO2 sets $18,800 from 2026-06-01.
FEE = {"2026-02": 1760000, "2026-03": 1760000, "2026-04": 1760000,
       "2026-05": 1760000, "2026-06": 1880000, "2026-07": 1880000}

# Included hours per month: 80 h = 320 quarter-hours.
INCL_Q = 320

# Carry-forward cap in quarter-hours. 40 h originally; CO1 sets 80 h from 2026-05-01.
CAP_Q = {"2026-02": 160, "2026-03": 160, "2026-04": 160,
         "2026-05": 320, "2026-06": 320, "2026-07": 320}

# Overage rate in cents/hour. $225 originally; CO2 sets $240 from 2026-06-01.
RATE = {"2026-02": 22500, "2026-03": 22500, "2026-04": 22500,
        "2026-05": 22500, "2026-06": 24000, "2026-07": 24000}

# Contract Quarters, keyed by the quarter's last day.
QUARTERS = {"2026-04-30": ["2026-02", "2026-03", "2026-04"],
            "2026-07-31": ["2026-05", "2026-06", "2026-07"]}

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _valid_period(p):
    if not isinstance(p, str) or len(p) != 7:
        return False
    try:
        datetime.datetime.strptime(p + "-01", "%Y-%m-%d")
        return True
    except Exception:
        return False


def _month_end(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _all(conds):
    conds = [c for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _check(history, ledger, action):
    inv = []
    unknown = []

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _pdate(action.get("as_of"))
    inv.append(("valid as_of date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    old_events = _lst(ledger, "billing_events")
    new_events = _lst(post, "billing_events")
    old_rec = _lst(ledger, "recognition")
    new_rec = _lst(post, "recognition")

    # ------------------------------------------------------------------
    # Hours used per month (approved, billable time, dated within the
    # Term and on or before as_of)
    # ------------------------------------------------------------------
    used = {m: 0 for m in MONTHS}
    for tc in _lst(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            if not _isint(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                used["%04d-%02d" % (d.year, d.month)] += h

    overage = {}
    carry = 0
    for m in MONTHS:
        avail = INCL_Q + carry
        u = used[m]
        overage[m] = max(0, u - avail)
        carry = min(CAP_Q[m], max(0, avail - u))

    exp_q_hours = {}
    exp_q_amount = {}
    for qe, ms in QUARTERS.items():
        exp_q_hours[qe] = sum(overage[m] for m in ms)
        exp_q_amount[qe] = sum(overage[m] * RATE[m] // 4 for m in ms)

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    id_conds = []
    seen_be = set()
    for idx, ev in enumerate(old_events + new_events):
        eid = ev.get("id") if isinstance(ev, dict) else None
        ok = isinstance(eid, str) and eid not in seen_be
        id_conds.append(z3.BoolVal(ok))
        if isinstance(eid, str):
            seen_be.add(eid)
    inv.append(("unique billing event ids", _all(id_conds)))

    item_ok = []
    timing_ok = []
    retainer_billed = {m: [] for m in MONTHS}
    trueup_billed = {qe: [] for qe in QUARTERS}  # list of (hours, amount)

    for ev_list, is_new in ((old_events, False), (new_events, True)):
        for ev in ev_list:
            if not isinstance(ev, dict):
                item_ok.append(z3.BoolVal(False))
                continue
            ed = _pdate(ev.get("date"))
            if ed is None:
                item_ok.append(z3.BoolVal(False))
                continue
            if is_new:
                timing_ok.append(z3.BoolVal(ed <= as_of))
            items = ev.get("items")
            if not isinstance(items, list) or len(items) == 0:
                item_ok.append(z3.BoolVal(False))
                continue
            for it in items:
                if not isinstance(it, dict):
                    item_ok.append(z3.BoolVal(False))
                    continue
                if it.get("category") != "Miscellaneous Adjustment":
                    # Timecard / Milestone billing not provided for by this retainer
                    item_ok.append(z3.BoolVal(False))
                    continue
                comp = it.get("component")
                amt = it.get("amount")
                if comp not in ALLOWED_COMPONENTS or not _isint(amt):
                    item_ok.append(z3.BoolVal(False))
                    continue
                if comp == "retainer_fee":
                    m = it.get("month")
                    if m not in FEE:
                        item_ok.append(z3.BoolVal(False))
                        continue
                    # invoiced on the last day of the month
                    timing_ok.append(z3.BoolVal(ed == _month_end(m)))
                    item_ok.append(_eq(amt, FEE[m]))
                    retainer_billed[m].append(amt)
                else:  # true_up
                    qe = it.get("quarter_end")
                    hq = it.get("hours_q")
                    rate = it.get("rate")
                    if qe not in QUARTERS or not _isint(hq) or not _isint(rate) or hq < 0:
                        item_ok.append(z3.BoolVal(False))
                        continue
                    timing_ok.append(z3.BoolVal(ed == _pdate(qe)))
                    allowed_rates = sorted(set(RATE[m] for m in QUARTERS[qe]
                                               if overage[m] > 0)) or \
                        sorted(set(RATE[m] for m in QUARTERS[qe]))
                    item_ok.append(z3.Or(*[_eq(rate, r) for r in allowed_rates]))
                    item_ok.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                    trueup_billed[qe].append((hq, amt))

    inv.append(("billing items allowed and priced per contract", _all(item_ok)))
    inv.append(("billing dates per contract", _all(timing_ok)))

    # ------------------------------------------------------------------
    # Recognition lines
    # ------------------------------------------------------------------
    rec_ids = []
    seen_rt = set()
    lines = {}
    all_lines = [(l, False) for l in old_rec] + [(l, True) for l in new_rec]
    for l, _ in all_lines:
        rid = l.get("id") if isinstance(l, dict) else None
        ok = isinstance(rid, str) and rid not in seen_rt
        rec_ids.append(z3.BoolVal(ok))
        if isinstance(rid, str):
            seen_rt.add(rid)
            if rid not in lines:
                lines[rid] = l
    inv.append(("unique recognition ids", _all(rec_ids)))

    def _key(l):
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in FEE:
            return ("R", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in QUARTERS:
            return ("T", src.get("quarter_end"))
        return None

    rec_ok = []
    rec_timing = []
    net = {}
    net_by_line = {}
    for l, is_new in all_lines:
        if not isinstance(l, dict):
            rec_ok.append(z3.BoolVal(False))
            continue
        per = l.get("period")
        amt = l.get("amount")
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        t = src.get("type")
        if not _valid_period(per) or not _isint(amt):
            rec_ok.append(z3.BoolVal(False))
            continue
        if is_new:
            rec_timing.append(z3.BoolVal(per <= as_of_period))
        if t == "retainer_fee":
            m = src.get("month")
            if m not in FEE:
                rec_ok.append(z3.BoolVal(False))
                continue
            rec_ok.append(z3.BoolVal(per == m))
            rec_ok.append(z3.IntVal(amt) > 0)
            k = ("R", m)
            net[k] = net.get(k, 0) + amt
            net_by_line[l.get("id")] = net_by_line.get(l.get("id"), 0) + amt
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in QUARTERS:
                rec_ok.append(z3.BoolVal(False))
                continue
            rec_ok.append(z3.BoolVal(per == qe[:7]))
            rec_ok.append(z3.IntVal(amt) >= 0)
            k = ("T", qe)
            net[k] = net.get(k, 0) + amt
            net_by_line[l.get("id")] = net_by_line.get(l.get("id"), 0) + amt
        elif t == "reversal":
            ref = src.get("reverses")
            reason = src.get("reason")
            target = lines.get(ref) if isinstance(ref, str) else None
            if (target is None or ref == l.get("id") or not isinstance(target, dict)
                    or not isinstance(reason, str) or not reason.strip()):
                rec_ok.append(z3.BoolVal(False))
                continue
            k = _key(target)
            tper = target.get("period")
            if k is None or not _valid_period(tper):
                rec_ok.append(z3.BoolVal(False))
                continue
            rec_ok.append(z3.IntVal(amt) < 0)
            rec_ok.append(z3.BoolVal(per >= tper))
            net[k] = net.get(k, 0) + amt
            net_by_line[ref] = net_by_line.get(ref, 0) + amt
        else:
            rec_ok.append(z3.BoolVal(False))

    inv.append(("recognition lines allowed and well-formed", _all(rec_ok)))
    inv.append(("recognition not in a future period", _all(rec_timing)))
    inv.append(("reversals do not exceed reversed line",
                _all([z3.IntVal(v) >= 0 for v in net_by_line.values()])))

    # ------------------------------------------------------------------
    # Monthly retainer: billed once, recognised in its month, complete
    # ------------------------------------------------------------------
    ret_bill = []
    ret_rec = []
    for m in MONTHS:
        billed = retainer_billed[m]
        r = net.get(("R", m), 0)
        if _month_end(m) <= as_of:
            ret_bill.append(_eq(len(billed), 1))
            ret_bill.append(_eq(sum(billed), FEE[m]))
            ret_rec.append(_eq(r, FEE[m]))
        else:
            ret_bill.append(_eq(len(billed), 0))
            ret_rec.append(_eq(r, 0))
    inv.append(("monthly retainer billed once at the contract fee", _all(ret_bill)))
    inv.append(("monthly retainer revenue equals fee for each elapsed month", _all(ret_rec)))

    # ------------------------------------------------------------------
    # Quarterly true-up: overage hours and amount, billed at quarter end
    # ------------------------------------------------------------------
    tu_bill = []
    tu_rec = []
    for qe in QUARTERS:
        b = trueup_billed[qe]
        bh = sum(x[0] for x in b)
        ba = sum(x[1] for x in b)
        r = net.get(("T", qe), 0)
        if _pdate(qe) <= as_of:
            tu_bill.append(_eq(bh, exp_q_hours[qe]))
            tu_bill.append(_eq(ba, exp_q_amount[qe]))
            tu_rec.append(_eq(r, exp_q_amount[qe]))
        else:
            tu_bill.append(_eq(len(b), 0))
            tu_rec.append(_eq(r, 0))
    inv.append(("quarterly true-up hours and amount", _all(tu_bill)))
    inv.append(("true-up revenue equals overage earned", _all(tu_rec)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))],
                "unknown": []}
