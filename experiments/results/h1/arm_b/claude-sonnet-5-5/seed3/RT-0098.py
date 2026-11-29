import z3
import datetime
import calendar

MONTHLY_FEE = 680000
INCLUDED_Q = 120
RATE = 26500
TERM_START = datetime.date(2026, 4, 1)
MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09",
          "2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2027-03"]
QUARTERS = [(["2026-04", "2026-05", "2026-06"], "2026-06-30"),
            (["2026-07", "2026-08", "2026-09"], "2026-09-30"),
            (["2026-10", "2026-11", "2026-12"], "2026-12-31"),
            (["2027-01", "2027-02", "2027-03"], "2027-03-31")]


def _mend(m):
    y, mo = int(m[:4]), int(m[5:7])
    return "%04d-%02d-%02d" % (y, mo, calendar.monthrange(y, mo)[1])


def _int(x):
    try:
        return int(x)
    except Exception:
        return -10**12


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _overage(history, as_of_d, months):
    used = {m: 0 for m in months}
    for tc in history.get("timecards", []) or []:
        if tc.get("status") != "Approved" or not tc.get("billable", False):
            continue
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            d = ws + datetime.timedelta(days=i)
            if as_of_d is not None and d > as_of_d:
                continue
            k = "%04d-%02d" % (d.year, d.month)
            if k in used:
                used[k] += _int(h)
    return sum(max(0, used[m] - INCLUDED_Q) for m in months)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    as_of_d = _d(as_of)
    akey = as_of[:7]
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    exp_months = [m for m in MONTHS if m <= akey]
    done_q = [(ms, qe) for ms, qe in QUARTERS if as_of_d is not None and _d(qe) <= as_of_d]
    exp_over = {qe: _overage(history, as_of_d, ms) for ms, qe in done_q}
    all_q = {qe: ms for ms, qe in QUARTERS}

    items = []
    for e in events:
        for it in (e.get("items", []) or []):
            items.append((e, it))

    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    I = z3.IntVal

    # 1. only allowed billing categories
    bad = [1 for e, it in items
           if not (it.get("category") == "Miscellaneous Adjustment"
                   and it.get("component") in ("retainer_fee", "true_up"))]
    inv_cat = z3.And(I(len(bad)) == I(0))

    # retainer billing items
    ret = [(e, it) for e, it in items if it.get("category") == "Miscellaneous Adjustment"
           and it.get("component") == "retainer_fee"]
    conds = []
    for e, it in ret:
        m = it.get("month")
        ok = m in exp_months
        conds.append(z3.And(z3.BoolVal(ok), I(_int(it.get("amount"))) == I(MONTHLY_FEE),
                            z3.BoolVal(ok and e.get("date") == _mend(m))))
    inv_ret_item = z3.And(conds) if conds else T
    c2 = []
    for m in exp_months:
        n = sum(1 for e, it in ret if it.get("month") == m)
        c2.append(I(n) == I(1))
    inv_ret_count = z3.And(c2) if c2 else T

    # true-up billing
    tu = [(e, it) for e, it in items if it.get("category") == "Miscellaneous Adjustment"
          and it.get("component") == "true_up"]
    conds = []
    done_ends = [qe for _, qe in done_q]
    for e, it in tu:
        qe = it.get("quarter_end")
        if qe in done_ends:
            h = exp_over[qe]
            conds.append(z3.And(I(_int(it.get("hours_q"))) == I(h),
                                I(_int(it.get("rate"))) == I(RATE),
                                I(_int(it.get("amount"))) == I(h * RATE // 4),
                                z3.BoolVal(e.get("date") == qe)))
        else:
            conds.append(F)
    inv_tu_item = z3.And(conds) if conds else T
    c4 = []
    for qe in done_ends:
        n = sum(1 for e, it in tu if it.get("quarter_end") == qe)
        if exp_over[qe] > 0:
            c4.append(I(n) == I(1))
        else:
            c4.append(I(n) <= I(1))
    inv_tu_count = z3.And(c4) if c4 else T

    # event dates not after as_of
    dconds = []
    for e in events:
        d = _d(e.get("date"))
        dconds.append(z3.BoolVal(d is not None and as_of_d is not None and d <= as_of_d))
    inv_dates = z3.And(dconds) if dconds else T

    # recognition
    rconds = []
    rret = {}
    rtu = {}
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _int(r.get("amount"))
        if t == "retainer_fee":
            m = src.get("month")
            ok = m in exp_months
            rconds.append(z3.And(z3.BoolVal(ok), z3.BoolVal(r.get("period") == m),
                                 I(amt) == I(MONTHLY_FEE)))
            rret[m] = rret.get(m, 0) + 1
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe in done_ends:
                rconds.append(z3.And(z3.BoolVal(r.get("period") == qe[:7]),
                                     I(amt) == I(exp_over[qe] * RATE // 4)))
                rtu[qe] = rtu.get(qe, 0) + 1
            else:
                rconds.append(F)
        else:
            rconds.append(F)
    inv_rec_item = z3.And(rconds) if rconds else T
    c = []
    for m in exp_months:
        c.append(I(rret.get(m, 0)) == I(1))
    for qe in done_ends:
        if exp_over[qe] > 0:
            c.append(I(rtu.get(qe, 0)) == I(1))
        else:
            c.append(I(rtu.get(qe, 0)) <= I(1))
    inv_rec_count = z3.And(c) if c else T

    return {"invariants": [
        ("only retainer and true-up billing items", inv_cat),
        ("retainer billing amount, month and date", inv_ret_item),
        ("retainer billed exactly once per month", inv_ret_count),
        ("true-up billing hours, rate, amount and date", inv_tu_item),
        ("true-up billed once per completed quarter", inv_tu_count),
        ("billing events dated on or before as_of", inv_dates),
        ("recognition lines valid, amount and period", inv_rec_item),
        ("recognition exactly once per earned item", inv_rec_count),
    ], "unknown": []}
