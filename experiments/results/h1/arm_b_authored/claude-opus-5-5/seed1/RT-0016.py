import z3
import datetime
import calendar

# Contract constants: Halcyon Wharf Partners / Larkspur Medical Devices
# Retainer Services Agreement dated 2025-09-16, as changed by CO-1 and CO-2
TERM_START = datetime.date(2025, 10, 1)
TERM_END = datetime.date(2027, 9, 30)

BASE_MONTHLY_FEE_DOLLARS = 6000            # Exhibit A, at Commencement Date
ANNUAL_ADJ_PCT = 4                          # Sec. 7: compounding, rounded to nearest dollar
INCLUDED_Q = 30 * 4                         # 30 Included Hours per month (quarter-hours)

CAP_Q_BASE = 30 * 4                         # Carry-Forward Cap before CO-1
CAP_Q_CO1 = 60 * 4                          # Carry-Forward Cap from CO-1
CO1_EFFECTIVE = datetime.date(2026, 2, 1)

RATE_BASE = 23000                           # Overage Rate $230/h before CO-2
RATE_CO2 = 25000                            # Overage Rate $250/h from CO-2
CO2_EFFECTIVE = datetime.date(2026, 10, 1)

ALLOWED_BILLING_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REV_SOURCES = ("retainer_fee", "true_up", "reversal")


def _mi(y, m):
    return y * 12 + (m - 1)


def _ym(mi):
    return mi // 12, mi % 12 + 1


START_MI = _mi(TERM_START.year, TERM_START.month)
END_MI = _mi(TERM_END.year, TERM_END.month)
CO1_MI = _mi(CO1_EFFECTIVE.year, CO1_EFFECTIVE.month)
QUARTER_END_MIS = set(mi for mi in range(START_MI, END_MI + 1) if (mi - START_MI) % 3 == 2)


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        y, m, d = s.split("-")
        return datetime.date(int(y), int(m), int(d))
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7:
        return None
    try:
        y, m = s.split("-")
        y, m = int(y), int(m)
        if m < 1 or m > 12:
            return None
        return _mi(y, m)
    except Exception:
        return None


def _mlast(mi):
    y, m = _ym(mi)
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _int(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    return None


def _fee(mi):
    n = (mi - START_MI) // 12
    f = BASE_MONTHLY_FEE_DOLLARS
    for _ in range(max(0, n)):
        f = (f * (100 + ANNUAL_ADJ_PCT) + 50) // 100
    return f * 100


def _cap(mi):
    return CAP_Q_CO1 if mi >= CO1_MI else CAP_Q_BASE


def _rate(qe_date):
    return RATE_CO2 if qe_date >= CO2_EFFECTIVE else RATE_BASE


def _usage(history, asof):
    used = {}
    tcs = {}
    lst = history.get("timecards") if isinstance(history, dict) else None
    if not isinstance(lst, list):
        lst = []
    for i, tc in enumerate(lst):
        if not isinstance(tc, dict):
            continue
        key = tc.get("id")
        if not isinstance(key, str):
            key = ("noid", i)
        tcs[key] = tc
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > asof or d < TERM_START or d > TERM_END:
                continue
            mi = _mi(d.year, d.month)
            used[mi] = used.get(mi, 0) + h
    return used


def _overages(used, upto_mi):
    out = {}
    cf = 0
    for mi in range(START_MI, min(upto_mi, END_MI) + 1):
        avail = INCLUDED_Q + cf
        u = used.get(mi, 0)
        out[mi] = max(0, u - avail)
        cf = min(_cap(mi), max(0, avail - u))
    return out


def _S(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _check(history, ledger, action):
    inv = {}

    def add(name, expr):
        inv.setdefault(name, []).append(expr)

    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    asof = _date(action.get("as_of"))
    if asof is None:
        add("action as_of is a valid date", F)
        asof = datetime.date(1900, 1, 1)
    asof_mi = _mi(asof.year, asof.month)

    used = _usage(history, asof)
    ov = _overages(used, asof_mi)

    def exp_trueup(qe_mi):
        hours = sum(ov.get(m, 0) for m in range(qe_mi - 2, qe_mi + 1))
        rate = _rate(_mlast(qe_mi))
        return hours, rate, hours * rate // 4

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    old_events = [e if isinstance(e, dict) else {} for e in lst(ledger, "billing_events")]
    new_events = [e if isinstance(e, dict) else {} for e in lst(post, "billing_events")]
    old_lines = [l if isinstance(l, dict) else {} for l in lst(ledger, "recognition")]
    new_lines = [l if isinstance(l, dict) else {} for l in lst(post, "recognition")]

    # ---------- Billing ----------
    ev_ids = [e.get("id") for e in old_events + new_events]
    for e in new_events:
        eid = e.get("id")
        add("billing event id present and unique",
            z3.BoolVal(isinstance(eid, str) and eid != "" and ev_ids.count(eid) == 1))

    rf_billed = {}   # mi -> list of amounts
    tu_billed = {}   # qe_mi -> list of amounts
    touched_rf = set()
    touched_tu = set()

    for is_new, events in ((False, old_events), (True, new_events)):
        for e in events:
            ed = _date(e.get("date"))
            if is_new:
                add("billing event dated on or before as_of",
                    z3.BoolVal(ed is not None and ed <= asof))
            items = e.get("items")
            if not isinstance(items, list):
                items = []
                if is_new:
                    add("billing event has item list", F)
            for it in items:
                if not isinstance(it, dict):
                    if is_new:
                        add("only retainer fee and quarterly true-up may be billed", F)
                    continue
                cat = it.get("category")
                comp = it.get("component")
                amt = _int(it.get("amount"))
                allowed = cat == "Miscellaneous Adjustment" and comp in ALLOWED_BILLING_COMPONENTS
                if is_new:
                    add("only retainer fee and quarterly true-up may be billed", z3.BoolVal(allowed))
                    add("billing amount is integer cents", z3.BoolVal(amt is not None))
                if not allowed:
                    continue
                if comp == "retainer_fee":
                    mi = _month(it.get("month"))
                    if mi is not None and amt is not None:
                        rf_billed.setdefault(mi, []).append(amt)
                    if not is_new:
                        continue
                    if mi is None:
                        add("retainer month valid", F)
                        continue
                    touched_rf.add(mi)
                    add("retainer month within Term",
                        z3.And(z3.IntVal(mi) >= z3.IntVal(START_MI), z3.IntVal(mi) <= z3.IntVal(END_MI)))
                    ml = _mlast(mi)
                    add("retainer invoiced on or after last day of its month",
                        z3.BoolVal(ed is not None and ed >= ml))
                    if amt is not None:
                        add("retainer fee amount matches Monthly Fee for month",
                            z3.IntVal(amt) == z3.IntVal(_fee(mi)))
                else:  # true_up
                    qd = _date(it.get("quarter_end"))
                    qmi = _mi(qd.year, qd.month) if qd is not None else None
                    valid_q = (qd is not None and qd == _mlast(qmi) and qmi in QUARTER_END_MIS)
                    if valid_q and amt is not None:
                        tu_billed.setdefault(qmi, []).append(amt)
                    if not is_new:
                        continue
                    add("true-up quarter_end is a Contract Quarter end within Term", z3.BoolVal(valid_q))
                    if not valid_q:
                        continue
                    touched_tu.add(qmi)
                    add("true-up invoiced on or after quarter end",
                        z3.BoolVal(ed is not None and ed >= qd and qd <= asof))
                    eh, er, ea = exp_trueup(qmi)
                    h = _int(it.get("hours_q"))
                    r = _int(it.get("rate"))
                    add("true-up hours equal quarter Overage Hours",
                        z3.IntVal(h if h is not None else -1) == z3.IntVal(eh))
                    add("true-up rate equals Overage Rate in effect",
                        z3.IntVal(r if r is not None else -1) == z3.IntVal(er))
                    if amt is not None and h is not None and r is not None:
                        add("true-up amount equals hours times rate",
                            z3.IntVal(amt) * 4 == z3.IntVal(h) * z3.IntVal(r))
                    if amt is not None:
                        add("true-up amount equals expected overage charge",
                            z3.IntVal(amt) == z3.IntVal(ea))

    # ---------- Recognition ----------
    all_lines = old_lines + new_lines
    by_id = {}
    for l in all_lines:
        lid = l.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = l
    line_ids = [l.get("id") for l in all_lines]
    for l in new_lines:
        lid = l.get("id")
        add("recognition line id present and unique",
            z3.BoolVal(isinstance(lid, str) and lid != "" and line_ids.count(lid) == 1))

    def line_key(l):
        src = l.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee":
            mi = _month(src.get("month"))
            return ("rf", mi) if mi is not None else None
        if t == "true_up":
            qd = _date(src.get("quarter_end"))
            if qd is None:
                return None
            return ("tu", _mi(qd.year, qd.month))
        return None

    rev_net = {}
    reversal_counts = {}
    for l in all_lines:
        src = l.get("source") if isinstance(l.get("source"), dict) else {}
        amt = _int(l.get("amount"))
        if amt is None:
            continue
        if src.get("type") == "reversal":
            tid = src.get("reverses")
            if isinstance(tid, str):
                reversal_counts[tid] = reversal_counts.get(tid, 0) + 1
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            k = line_key(tgt) if tgt is not None and tgt is not l else None
        else:
            k = line_key(l)
        if k is not None:
            rev_net.setdefault(k, []).append(amt)

    for l in new_lines:
        src = l.get("source")
        amt = _int(l.get("amount"))
        pmi = _month(l.get("period"))
        add("recognition amount is integer cents", z3.BoolVal(amt is not None))
        add("recognition period valid and not after as_of",
            z3.BoolVal(pmi is not None and pmi <= asof_mi))
        if not isinstance(src, dict) or src.get("type") not in ALLOWED_REV_SOURCES:
            add("only retainer fee, true-up and reversal revenue allowed", F)
            continue
        add("only retainer fee, true-up and reversal revenue allowed", T)
        t = src.get("type")
        if t == "retainer_fee":
            mi = _month(src.get("month"))
            if mi is None:
                add("retainer revenue month valid", F)
                continue
            touched_rf.add(mi)
            add("retainer revenue month within Term",
                z3.And(z3.IntVal(mi) >= z3.IntVal(START_MI), z3.IntVal(mi) <= z3.IntVal(END_MI)))
            add("retainer earned in the month invoiced",
                z3.BoolVal(pmi is not None and pmi == mi))
            if amt is not None:
                add("retainer revenue equals Monthly Fee",
                    z3.IntVal(amt) == z3.IntVal(_fee(mi)))
        elif t == "true_up":
            qd = _date(src.get("quarter_end"))
            qmi = _mi(qd.year, qd.month) if qd is not None else None
            valid_q = qd is not None and qd == _mlast(qmi) and qmi in QUARTER_END_MIS and qd <= asof
            add("true-up revenue for a completed Contract Quarter", z3.BoolVal(valid_q))
            if not valid_q:
                continue
            touched_tu.add(qmi)
            add("overage earned in final month of quarter",
                z3.BoolVal(pmi is not None and pmi == qmi))
            if amt is not None:
                add("true-up revenue equals quarter overage charge",
                    z3.IntVal(amt) == z3.IntVal(exp_trueup(qmi)[2]))
        else:  # reversal
            tid = src.get("reverses")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            ok_tgt = tgt is not None and tgt is not l
            add("reversal targets an existing line", z3.BoolVal(ok_tgt))
            reason = src.get("reason")
            add("reversal has a stated reason", z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            if not ok_tgt:
                continue
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            add("reversal does not reverse a reversal", z3.BoolVal(tsrc.get("type") != "reversal"))
            add("line reversed at most once", z3.BoolVal(reversal_counts.get(tid, 0) <= 1))
            tamt = _int(tgt.get("amount"))
            if amt is not None and tamt is not None:
                add("reversal amount negates reversed line",
                    z3.And(z3.IntVal(amt) < 0, z3.IntVal(amt) == -z3.IntVal(tamt)))
            else:
                add("reversal amount negates reversed line", F)
            tp = _month(tgt.get("period"))
            add("reversal not dated before reversed line",
                z3.BoolVal(tp is not None and pmi is not None and pmi >= tp))
            k = line_key(tgt)
            if k is not None:
                if k[0] == "rf":
                    touched_rf.add(k[1])
                elif k[1] in QUARTER_END_MIS and _mlast(k[1]) <= asof:
                    touched_tu.add(k[1])

    # ---------- Completeness for the month being closed ----------
    if asof == _mlast(asof_mi) and START_MI <= asof_mi <= END_MI:
        touched_rf.add(asof_mi)
        if asof_mi in QUARTER_END_MIS:
            touched_tu.add(asof_mi)

    # ---------- Net totals: no duplicates, no omissions, no unsupported reversals ----------
    for mi in sorted(touched_rf):
        if not (START_MI <= mi <= END_MI and mi <= asof_mi):
            continue
        fee = z3.IntVal(_fee(mi))
        add("Monthly Fee billed exactly once for month", _S(rf_billed.get(mi, [])) == fee)
        add("Monthly Fee recognised exactly once for month", _S(rev_net.get(("rf", mi), [])) == fee)
    for qmi in sorted(touched_tu):
        if qmi not in QUARTER_END_MIS or _mlast(qmi) > asof:
            continue
        ea = z3.IntVal(exp_trueup(qmi)[2])
        add("quarter overage billed exactly once in full", _S(tu_billed.get(qmi, [])) == ea)
        add("quarter overage recognised exactly once in full", _S(rev_net.get(("tu", qmi), [])) == ea)

    out = []
    for name, exprs in inv.items():
        out.append((name, z3.And(*exprs) if len(exprs) > 1 else exprs[0]))
    if not out:
        out.append(("no posting rule violated", T))
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invs = _check(history, ledger, action)
    except Exception:
        invs = [("input well-formed", z3.BoolVal(False))]
    return {"invariants": invs, "unknown": []}
