import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement dated 2026-01-30
# Quorum Peak Technologies, Inc. / City of Easton Falls
# Platform Administration Services, as changed by Change Order No. 1
# ---------------------------------------------------------------------------
PROVIDER = "Quorum Peak Technologies, Inc."
CLIENT = "City of Easton Falls"
PROJECT = "Platform Administration Services"

TERM_START = datetime.date(2026, 2, 1)       # Sec. 3.1 Commencement Date
TERM_END = datetime.date(2028, 1, 31)        # Sec. 3.1
TERM_FIRST_ABS_MONTH = 2026 * 12 + 1         # absolute month number of 2026-02
NUM_TERM_MONTHS = 24
MONTHS_PER_QUARTER = 3                       # Sec. 4.4
NUM_QUARTERS = 8

MONTHLY_FEE_BASE = 560000                    # Exhibit A Item 1: $5,600
CO1_EFFECTIVE = datetime.date(2027, 2, 1)    # CO-1 Effective Date
MONTHLY_FEE_CO1 = 580000                     # CO-1 Sec. 2: $5,800 from 2027-02-01
# Sec. 4.6 annual adjustment (5%): the only anniversary inside the Term is
# 2027-02-01, the date from which CO-1 states the Monthly Fee as $5,800.
# The later Change Order prevails (Sec. 12.3), so no separate escalation applies.

INCLUDED_Q_PER_MONTH = 160                   # Item 2: 40 hours / month
INCLUDED_Q_PER_QUARTER = INCLUDED_Q_PER_MONTH * MONTHS_PER_QUARTER
CARRY_CAP_Q = 80                             # Item 3: 20 hours
OVERAGE_RATE = 16000                         # Item 4: $160 / hour

ALLOWED_BILLING_CATEGORY = "Miscellaneous Adjustment"
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_SOURCES = ("retainer_fee", "true_up", "reversal")


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float) and x.is_integer():
        return int(x)
    return None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _abs_month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if m < 1 or m > 12:
        return None
    return y * 12 + (m - 1)


def _date_abs_month(d):
    return d.year * 12 + (d.month - 1)


def _term_idx(abs_m):
    if abs_m is None:
        return None
    i = abs_m - TERM_FIRST_ABS_MONTH
    if 0 <= i < NUM_TERM_MONTHS:
        return i
    return None


def _idx_first_day(i):
    a = TERM_FIRST_ABS_MONTH + i
    return datetime.date(a // 12, a % 12 + 1, 1)


def _idx_last_day(i):
    a = TERM_FIRST_ABS_MONTH + i
    y, m = a // 12, a % 12 + 1
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _fee(i):
    return MONTHLY_FEE_CO1 if _idx_first_day(i) >= CO1_EFFECTIVE else MONTHLY_FEE_BASE


QUARTER_ENDS = [_idx_last_day(q * MONTHS_PER_QUARTER + 2) for q in range(NUM_QUARTERS)]


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _all(lst):
    if not lst:
        return z3.BoolVal(True)
    if len(lst) == 1:
        return lst[0]
    return z3.And(*lst)


def _check(history, ledger, action):
    C = {}

    def add(name, expr):
        C.setdefault(name, []).append(expr)

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _date(action.get("as_of"))
    add("valid as_of date", z3.BoolVal(as_of is not None))
    if as_of is None:
        return C
    as_of_abs = _date_abs_month(as_of)
    as_of_idx = _term_idx(as_of_abs)

    # ------------------------------------------------------------------
    # Hours used per Contract Quarter (approved billable time, dated <= as_of)
    # ------------------------------------------------------------------
    used = [0] * NUM_QUARTERS
    seen_tc = set()
    for tc in (history.get("timecards") or []):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        key = tid if isinstance(tid, str) else repr(tid)
        if key in seen_tc:
            continue
        seen_tc.add(key)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hi = _int(h)
            if hi is None or hi <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            mi = _term_idx(_date_abs_month(d))
            if mi is None:
                continue
            used[mi // MONTHS_PER_QUARTER] += hi

    over_q = [0] * NUM_QUARTERS
    cf = 0
    for q in range(NUM_QUARTERS):
        u = used[q]
        over_q[q] = max(0, u - INCLUDED_Q_PER_QUARTER - cf)
        cf = min(CARRY_CAP_Q, max(0, cf + INCLUDED_Q_PER_QUARTER - u))
    over_amt = [over_q[q] * OVERAGE_RATE // 4 for q in range(NUM_QUARTERS)]

    asof_quarter = None
    for q in range(NUM_QUARTERS):
        if QUARTER_ENDS[q] == as_of:
            asof_quarter = q

    post = action.get("post")
    post = post if isinstance(post, dict) else {}

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    old_events = _lst(ledger, "billing_events")
    new_events = _lst(post, "billing_events")
    old_rec = _lst(ledger, "recognition")
    new_rec = _lst(post, "recognition")

    # ------------------------------------------------------------------
    # Billing
    # ------------------------------------------------------------------
    ev_ids = []
    billed_ret = {}
    count_ret = {}
    billed_tu = {}
    count_tu = {}
    touched_bill_ret = set()
    touched_bill_tu = set()

    for is_new, events in ((False, old_events), (True, new_events)):
        for ev in events:
            if not isinstance(ev, dict):
                add("well-formed billing event", z3.BoolVal(False))
                continue
            ev_ids.append(ev.get("id") if isinstance(ev.get("id"), str) else repr(ev.get("id")))
            ev_date = _date(ev.get("date"))
            add("well-formed billing event", z3.BoolVal(ev_date is not None))
            if is_new and ev_date is not None:
                add("billing event dated in the action month",
                    z3.And(_eq(_date_abs_month(ev_date), as_of_abs),
                           z3.BoolVal(ev_date <= as_of)))
            items = ev.get("items")
            if not isinstance(items, list):
                add("well-formed billing event", z3.BoolVal(False))
                continue
            for it in items:
                if not isinstance(it, dict):
                    add("allowed billing item", z3.BoolVal(False))
                    continue
                cat = it.get("category")
                comp = it.get("component")
                ok = (cat == ALLOWED_BILLING_CATEGORY and comp in ALLOWED_COMPONENTS)
                add("allowed billing item", z3.BoolVal(ok))
                if not ok:
                    continue
                amt = _int(it.get("amount"))
                if comp == "retainer_fee":
                    mabs = _abs_month(it.get("month"))
                    mi = _term_idx(mabs)
                    add("retainer billed only for a month of the Term",
                        z3.BoolVal(mi is not None))
                    if mi is None:
                        continue
                    add("retainer not billed in advance",
                        _le(mabs, as_of_abs))
                    add("retainer fee amount", _eq(amt, _fee(mi)))
                    add("retainer invoiced in its own month",
                        _eq(_date_abs_month(ev_date) if ev_date else None, mabs))
                    billed_ret[mi] = billed_ret.get(mi, 0) + (amt if amt is not None else 0)
                    count_ret[mi] = count_ret.get(mi, 0) + 1
                    if is_new:
                        touched_bill_ret.add(mi)
                else:  # true_up
                    qe = _date(it.get("quarter_end"))
                    q = QUARTER_ENDS.index(qe) if qe in QUARTER_ENDS else None
                    add("true-up for a Contract Quarter end", z3.BoolVal(q is not None))
                    if q is None:
                        continue
                    add("true-up not billed before quarter end",
                        z3.BoolVal(qe <= as_of))
                    add("true-up invoiced on the last day of the quarter",
                        z3.BoolVal(ev_date == qe))
                    rate = _int(it.get("rate"))
                    hq = _int(it.get("hours_q"))
                    add("true-up overage rate", _eq(rate, OVERAGE_RATE))
                    add("true-up overage hours", _eq(hq, over_q[q]))
                    if hq is not None and rate is not None and amt is not None:
                        add("true-up amount", z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                    else:
                        add("true-up amount", z3.BoolVal(False))
                    add("true-up amount", _eq(amt, over_amt[q]))
                    billed_tu[q] = billed_tu.get(q, 0) + (amt if amt is not None else 0)
                    count_tu[q] = count_tu.get(q, 0) + 1
                    if is_new:
                        touched_bill_tu.add(q)

    add("unique billing event ids", z3.BoolVal(len(ev_ids) == len(set(ev_ids))))

    for mi, c in count_ret.items():
        add("retainer billed at most once per month", _le(c, 1))
        add("retainer billed at most once per month", _le(billed_ret[mi], _fee(mi)))
    for q, c in count_tu.items():
        add("true-up billed at most once per quarter", _le(c, 1))

    req_bill_ret = set(touched_bill_ret)
    if as_of_idx is not None:
        req_bill_ret.add(as_of_idx)
    for mi in req_bill_ret:
        add("retainer fee billed for the month", _eq(billed_ret.get(mi, 0), _fee(mi)))
    req_bill_tu = set(touched_bill_tu)
    if asof_quarter is not None:
        req_bill_tu.add(asof_quarter)
    for q in req_bill_tu:
        if QUARTER_ENDS[q] <= as_of:
            add("quarterly true-up billed", _eq(billed_tu.get(q, 0), over_amt[q]))

    # ------------------------------------------------------------------
    # Revenue recognition
    # ------------------------------------------------------------------
    all_lines = []
    for is_new, lines in ((False, old_rec), (True, new_rec)):
        for ln in lines:
            if not isinstance(ln, dict):
                add("well-formed recognition line", z3.BoolVal(False))
                continue
            all_lines.append((is_new, ln))

    rec_ids = []
    by_id = {}
    for is_new, ln in all_lines:
        lid = ln.get("id") if isinstance(ln.get("id"), str) else repr(ln.get("id"))
        rec_ids.append(lid)
        if lid not in by_id:
            by_id[lid] = ln
    add("unique recognition line ids", z3.BoolVal(len(rec_ids) == len(set(rec_ids))))

    def _key(ln):
        src = ln.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee":
            mi = _term_idx(_abs_month(src.get("month")))
            return ("R", mi) if mi is not None else None
        if t == "true_up":
            qe = _date(src.get("quarter_end"))
            if qe in QUARTER_ENDS:
                return ("T", QUARTER_ENDS.index(qe))
        return None

    net = {}
    touched_rec = set()
    reversed_count = {}

    for is_new, ln in all_lines:
        src = ln.get("source")
        st = src.get("type") if isinstance(src, dict) else None
        period_abs = _abs_month(ln.get("period"))
        amt = _int(ln.get("amount"))
        add("well-formed recognition line",
            z3.BoolVal(period_abs is not None and amt is not None))
        add("allowed recognition source", z3.BoolVal(st in ALLOWED_REC_SOURCES))
        if is_new:
            add("recognition posted in the action month", _eq(period_abs, as_of_abs))
        if st not in ALLOWED_REC_SOURCES:
            continue
        if st == "retainer_fee":
            mabs = _abs_month(src.get("month"))
            mi = _term_idx(mabs)
            add("retainer recognised only for a month of the Term", z3.BoolVal(mi is not None))
            if mi is None:
                continue
            add("retainer earned in its own month", _eq(period_abs, mabs))
            add("retainer not recognised in advance", _le(mabs, as_of_abs))
            add("retainer revenue amount", _eq(amt, _fee(mi)))
            k = ("R", mi)
        elif st == "true_up":
            qe = _date(src.get("quarter_end"))
            q = QUARTER_ENDS.index(qe) if qe in QUARTER_ENDS else None
            add("true-up for a Contract Quarter end", z3.BoolVal(q is not None))
            if q is None:
                continue
            add("true-up earned in the quarter's final month",
                _eq(period_abs, _date_abs_month(qe)))
            add("true-up not recognised before quarter end", z3.BoolVal(qe <= as_of))
            add("true-up revenue amount", _eq(amt, over_amt[q]))
            k = ("T", q)
        else:  # reversal
            target_id = src.get("reverses")
            tkey = target_id if isinstance(target_id, str) else repr(target_id)
            target = by_id.get(tkey)
            tsrc = target.get("source") if isinstance(target, dict) else None
            valid_target = (isinstance(tsrc, dict) and tsrc.get("type") != "reversal"
                            and target is not ln)
            add("reversal references an earlier recognition line", z3.BoolVal(valid_target))
            reason = src.get("reason")
            add("reversal states a reason",
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            if period_abs is not None:
                add("reversal not posted in a future period", _le(period_abs, as_of_abs))
            if not valid_target:
                continue
            tamt = _int(target.get("amount"))
            add("reversal amount negates the reversed line",
                _eq(amt, -tamt if tamt is not None else None))
            reversed_count[tkey] = reversed_count.get(tkey, 0) + 1
            k = _key(target)
            if k is None:
                continue
        if amt is not None:
            net[k] = net.get(k, 0) + amt
        else:
            net.setdefault(k, 0)
        if is_new:
            touched_rec.add(k)

    for tkey, c in reversed_count.items():
        add("line reversed at most once", _le(c, 1))

    def _expected(k):
        if k[0] == "R":
            return _fee(k[1])
        return over_amt[k[1]]

    for k, v in net.items():
        exp = _expected(k)
        add("no duplicate or excess revenue", _le(v, exp))
        add("no negative net revenue", _le(0, v))

    req_rec = set(touched_rec)
    if as_of_idx is not None:
        req_rec.add(("R", as_of_idx))
    if asof_quarter is not None:
        req_rec.add(("T", asof_quarter))
    for k in req_rec:
        if k[0] == "R" and k[1] is not None and _date_abs_month(_idx_first_day(k[1])) <= as_of_abs:
            add("retainer fee recognised for the month", _eq(net.get(k, 0), _expected(k)))
        if k[0] == "T" and QUARTER_ENDS[k[1]] <= as_of:
            add("quarterly true-up recognised", _eq(net.get(k, 0), _expected(k)))

    return C


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        C = _check(history, ledger, action)
        invariants = [(name, _all(exprs)) for name, exprs in C.items()]
    except Exception:
        invariants = [("well-formed input", z3.BoolVal(False))]
    return {"invariants": invariants, "unknown": []}
