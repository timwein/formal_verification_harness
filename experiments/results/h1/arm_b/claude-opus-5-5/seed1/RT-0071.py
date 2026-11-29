import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement (Ironbridge / Coppermine)
# Fractional Solution Architecture, agreement dated 2025-11-12
# ---------------------------------------------------------------------------
PROVIDER = "Ironbridge Professional Services, LLC"
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2025, 12, 1)
ORIG_TERM_END = datetime.date(2026, 8, 31)
MONTHLY_FEE = 560000            # $5,600 in cents
INCLUDED_Q_PER_MONTH = 160      # 40 hours in quarter-hours
ORIG_OVERAGE_RATE = 17500       # $175/hour in cents
CARRY_IN_Q = 0                  # unused hours expire monthly, nothing carries forward

# Change Order No. 1: signed 2026-05-15, effective 2026-06-01
CO1_EFFECTIVE = datetime.date(2026, 6, 1)
CO1_TERM_END = datetime.date(2026, 11, 30)
CO1_OVERAGE_RATE = 19000        # $190/hour in cents

# Contract Quarters, three months each from the start of the Term
QUARTERS = [
    (datetime.date(2025, 12, 1), datetime.date(2026, 2, 28)),
    (datetime.date(2026, 3, 1), datetime.date(2026, 5, 31)),
    (datetime.date(2026, 6, 1), datetime.date(2026, 8, 31)),
    (datetime.date(2026, 9, 1), datetime.date(2026, 11, 30)),
]


def _pd(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pm(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return (y, m)


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return None


def _list(v):
    return v if isinstance(v, list) else []


def _dict(v):
    return v if isinstance(v, dict) else {}


def _all(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


def _term_end(as_of):
    return CO1_TERM_END if as_of >= CO1_EFFECTIVE else ORIG_TERM_END


def _rate_for_quarter(qstart, as_of):
    if qstart >= CO1_EFFECTIVE and as_of >= CO1_EFFECTIVE:
        return CO1_OVERAGE_RATE
    return ORIG_OVERAGE_RATE


def _months_between(start, end):
    out = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _check(history, ledger, action):
    invs = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def inv(name, expr):
        invs.append((name, expr))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        inv("action as_of is a valid date", F)
        return {"invariants": invs, "unknown": unknown}
    asm = (as_of.year, as_of.month)
    if as_of.day != calendar.monthrange(as_of.year, as_of.month)[1]:
        inv("action posted at a month end", F)

    term_end = _term_end(as_of)
    term_months = _months_between(TERM_START, term_end)
    term_month_set = set(term_months)
    required_months = [m for m in term_months if m <= asm]
    quarters = [q for q in QUARTERS if q[1] <= term_end]
    qend_map = {q[1]: q for q in quarters}
    due_quarters = [q for q in quarters if q[1] <= as_of]

    # ---- hours used per quarter (approved, billable, dated <= as_of) ----
    used = {q[1]: 0 for q in quarters}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pd(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of:
                continue
            for q in quarters:
                if q[0] <= d <= q[1]:
                    used[q[1]] += h
    overage_q = {}
    overage_amt = {}
    for q in quarters:
        nmonths = len(_months_between(q[0], q[1]))
        incl = nmonths * INCLUDED_Q_PER_MONTH + CARRY_IN_Q
        ov = max(0, used[q[1]] - incl)
        overage_q[q[1]] = ov
        overage_amt[q[1]] = ov * _rate_for_quarter(q[0], as_of) // 4

    # ---- billing events ----
    old_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]

    ids = [e.get("id") for e in old_events + new_events]
    inv("billing event ids unique",
        z3.BoolVal(len(ids) == len(set(map(str, ids))) and all(isinstance(i, str) and i for i in ids)))

    retainer_count = {}
    trueup_count = {}
    touched_quarters = set()
    kind_ok = []
    date_ok = []
    ret_ok = []
    tu_ok = []

    for is_new, events in ((False, old_events), (True, new_events)):
        for ev in events:
            ed = _pd(ev.get("date"))
            if is_new:
                date_ok.append(z3.BoolVal(ed is not None and ed <= as_of))
            for it in _list(ev.get("items")):
                it = _dict(it)
                cat = it.get("category")
                comp = it.get("component")
                if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                    mk = _pm(it.get("month"))
                    retainer_count[mk] = retainer_count.get(mk, 0) + 1
                    if is_new:
                        amt = _int(it.get("amount"))
                        ok_month = mk is not None and mk in term_month_set
                        ret_ok.append(z3.BoolVal(ok_month))
                        first = datetime.date(mk[0], mk[1], 1) if mk else None
                        ret_ok.append(z3.BoolVal(ed is not None and first is not None and ed == first))
                        ret_ok.append(z3.IntVal(amt if amt is not None else -1) == z3.IntVal(MONTHLY_FEE))
                elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                    qe = _pd(it.get("quarter_end"))
                    trueup_count[qe] = trueup_count.get(qe, 0) + 1
                    if is_new:
                        touched_quarters.add(qe)
                        valid = qe is not None and qe in qend_map and qe <= as_of
                        tu_ok.append(z3.BoolVal(valid))
                        tu_ok.append(z3.BoolVal(ed is not None and qe is not None and ed == qe))
                        hq = _int(it.get("hours_q"))
                        rt = _int(it.get("rate"))
                        amt = _int(it.get("amount"))
                        if valid and hq is not None and rt is not None and amt is not None:
                            exp_rate = _rate_for_quarter(qend_map[qe][0], as_of)
                            tu_ok.append(z3.IntVal(hq) == z3.IntVal(overage_q[qe]))
                            tu_ok.append(z3.IntVal(rt) == z3.IntVal(exp_rate))
                            tu_ok.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rt))
                        else:
                            tu_ok.append(F)
                else:
                    if is_new:
                        kind_ok.append(F)

    inv("billing item kinds allowed by contract (retainer fee, quarterly true-up only)", _all(kind_ok))
    inv("billing event dated on or before as_of", _all(date_ok))
    inv("retainer invoice: term month, dated 1st of month, $5,600", _all(ret_ok))
    inv("true-up invoice: quarter end, overage hours, contract rate, amount", _all(tu_ok))

    # retainer billed exactly once for each term month up to as_of, never otherwise
    rb = []
    for m in required_months:
        rb.append(z3.IntVal(retainer_count.get(m, 0)) == z3.IntVal(1))
    for mk, c in retainer_count.items():
        if mk not in required_months:
            rb.append(z3.IntVal(c) == z3.IntVal(0))
    inv("retainer billed exactly once per elapsed term month", _all(rb))

    tb = []
    for q in due_quarters:
        qe = q[1]
        c = trueup_count.get(qe, 0)
        if overage_q[qe] > 0:
            tb.append(z3.IntVal(c) == z3.IntVal(1))
        else:
            tb.append(z3.IntVal(c) <= z3.IntVal(1))
    for qe, c in trueup_count.items():
        if qe not in [q[1] for q in due_quarters]:
            tb.append(z3.IntVal(c) == z3.IntVal(0))
    inv("quarterly true-up billed once when overage exists, no duplicates", _all(tb))

    # ---- recognition ----
    old_lines = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_lines = [_dict(r) for r in _list(post.get("recognition"))]
    rids = [r.get("id") for r in old_lines + new_lines]
    inv("recognition line ids unique",
        z3.BoolVal(len(rids) == len(set(map(str, rids))) and all(isinstance(i, str) and i for i in rids)))

    by_id = {}
    for r in old_lines + new_lines:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def key_of(r):
        src = _dict(r.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            return ("R", _pm(src.get("month")))
        if t == "true_up":
            return ("T", _pd(src.get("quarter_end")))
        return None

    net = {}
    rev_counts = {}
    rk_ok = []
    rp_ok = []
    rl_ok = []
    rv_ok = []
    new_ids = set(str(r.get("id")) for r in new_lines)

    for r in old_lines + new_lines:
        is_new = str(r.get("id")) in new_ids and r in new_lines
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = _int(r.get("amount"))
        per = _pm(r.get("period"))
        if is_new:
            rp_ok.append(z3.BoolVal(per is not None and per <= asm))
        if t in ("retainer_fee", "true_up"):
            k = key_of(r)
            if amt is not None:
                net[k] = net.get(k, 0) + amt
            if is_new:
                if amt is None:
                    rl_ok.append(F)
                if t == "retainer_fee":
                    mk = k[1]
                    rl_ok.append(z3.BoolVal(mk is not None and mk in term_month_set and per == mk))
                else:
                    qe = k[1]
                    touched_quarters.add(qe)
                    rl_ok.append(z3.BoolVal(qe is not None and qe in qend_map and qe <= as_of
                                            and per == (qe.year, qe.month)))
        elif t == "reversal":
            target = src.get("reverses")
            orig = by_id.get(target) if isinstance(target, str) else None
            ok = orig is not None and orig is not r
            k = None
            if ok:
                osrc = _dict(orig.get("source"))
                if osrc.get("type") not in ("retainer_fee", "true_up"):
                    ok = False
                else:
                    k = key_of(orig)
            oamt = _int(orig.get("amount")) if orig is not None else None
            if ok and amt is not None and oamt is not None:
                net[k] = net.get(k, 0) + amt
                rev_counts[target] = rev_counts.get(target, 0) + 1
            if is_new:
                reason = src.get("reason")
                if ok and amt is not None and oamt is not None:
                    rv_ok.append(z3.IntVal(amt) == -z3.IntVal(oamt))
                    rv_ok.append(z3.IntVal(oamt) > z3.IntVal(0))
                    rv_ok.append(z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
                    if k is not None and k[0] == "T":
                        touched_quarters.add(k[1])
                else:
                    rv_ok.append(F)
        else:
            if is_new:
                rk_ok.append(F)

    for tgt, c in rev_counts.items():
        rv_ok.append(z3.IntVal(c) <= z3.IntVal(1))

    inv("recognition source types allowed by contract", _all(rk_ok))
    inv("recognition period valid and not after as_of", _all(rp_ok))
    inv("recognition in earning month (retainer month / quarter's final month)", _all(rl_ok))
    inv("reversals explicit, supported, exact and not repeated", _all(rv_ok))

    rr = []
    for m in required_months:
        rr.append(z3.IntVal(net.get(("R", m), 0)) == z3.IntVal(MONTHLY_FEE))
    for k, v in net.items():
        if k[0] == "R" and k[1] not in required_months:
            rr.append(z3.IntVal(v) == z3.IntVal(0))
    inv("retainer revenue $5,600 recognised for each elapsed term month", _all(rr))

    tr = []
    due_ends = [q[1] for q in due_quarters]
    for qe in due_ends:
        v = net.get(("T", qe), 0)
        if qe in touched_quarters:
            tr.append(z3.IntVal(v) == z3.IntVal(overage_amt[qe]))
        else:
            if overage_amt[qe] > 0:
                tr.append(z3.IntVal(v) != z3.IntVal(0))
            tr.append(z3.IntVal(v) >= z3.IntVal(0))
    for k, v in net.items():
        if k[0] == "T" and k[1] not in due_ends:
            tr.append(z3.IntVal(v) == z3.IntVal(0))
    inv("true-up revenue equals quarter overage at contract rate", _all(tr))

    return {"invariants": invs, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well-formed", z3.BoolVal(False))], "unknown": []}
