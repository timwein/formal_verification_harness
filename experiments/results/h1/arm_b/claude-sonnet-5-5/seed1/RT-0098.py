import z3
import datetime
import calendar

FEE = 680000
INCLUDED_Q = 120
RATE = 26500
TERM_START = (2026, 4)
N_MONTHS = 12


def _mkey(y, m):
    return "%04d-%02d" % (y, m)


def _mend(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _months():
    out = []
    y, m = TERM_START
    for _ in range(N_MONTHS):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _pd(s):
    try:
        return datetime.datetime.strptime(str(s), "%Y-%m-%d").date()
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action.get("as_of")) or datetime.date(1900, 1, 1)

    months = _months()
    mkeys = [_mkey(y, m) for y, m in months]
    mend = {_mkey(y, m): _mend(y, m) for y, m in months}
    quarters = []
    for i in range(0, N_MONTHS, 3):
        grp = months[i:i + 3]
        quarters.append(grp)
    qend = {}
    qmonths = {}
    for g in quarters:
        e = _mend(*g[-1])
        qend[e.isoformat()] = _mkey(*g[-1])
        qmonths[e.isoformat()] = [_mkey(y, m) for y, m in g]

    due_months = [k for k in mkeys if mend[k] <= as_of]
    # month containing as_of is due only when as_of is its last day (postings at month end)
    due_q = [q for q in qend if _pd(q) <= as_of]

    # overage per quarter
    used = {k: 0 for k in mkeys}
    for tc in history.get("timecards") or []:
        try:
            if tc.get("status") != "Approved" or not tc.get("billable"):
                continue
            ws = _pd(tc.get("week_start"))
            if ws is None:
                continue
            for i, h in enumerate(tc.get("hours_q") or []):
                d = ws + datetime.timedelta(days=i)
                if d > as_of:
                    continue
                k = _mkey(d.year, d.month)
                if k in used:
                    used[k] += int(h)
        except Exception:
            continue
    overage = {}
    for q in qend:
        overage[q] = sum(max(0, used[k] - INCLUDED_Q) for k in qmonths[q])

    # gather billing items
    bitems = []
    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    for ev in events:
        if not isinstance(ev, dict):
            continue
        for it in ev.get("items") or []:
            if isinstance(it, dict):
                bitems.append((ev.get("date"), it))
    rec = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    bad_bill = 0
    ret_b = {k: [] for k in mkeys}
    tu_b = {q: [] for q in qend}
    for d, it in bitems:
        comp = it.get("component")
        if it.get("category") == "Miscellaneous Adjustment" and comp == "retainer_fee" and it.get("month") in ret_b:
            ret_b[it["month"]].append((d, it))
        elif it.get("category") == "Miscellaneous Adjustment" and comp == "true_up" and it.get("quarter_end") in tu_b:
            tu_b[it["quarter_end"]].append((d, it))
        else:
            bad_bill += 1

    bad_rec = 0
    ret_r = {k: [] for k in mkeys}
    tu_r = {q: [] for q in qend}
    for r in rec:
        if not isinstance(r, dict):
            bad_rec += 1
            continue
        s = r.get("source") or {}
        t = s.get("type") if isinstance(s, dict) else None
        if t == "retainer_fee" and s.get("month") in ret_r:
            ret_r[s["month"]].append(r)
        elif t == "true_up" and s.get("quarter_end") in tu_r:
            tu_r[s["quarter_end"]].append(r)
        else:
            bad_rec += 1

    def iv(x):
        try:
            return z3.IntVal(int(x))
        except Exception:
            return z3.IntVal(-10**9)

    inv = []
    inv.append(("no disallowed billing items", iv(bad_bill) == 0))
    inv.append(("no disallowed recognition lines", iv(bad_rec) == 0))

    # retainer billing
    c = []
    for k in mkeys:
        items = ret_b[k]
        n = len(items) if k in due_months else len(items)
        want = 1 if k in due_months else 0
        c.append(iv(n) == want)
        for d, it in items:
            c.append(iv(it.get("amount")) == FEE)
            c.append(z3.BoolVal(d == mend[k].isoformat()))
    inv.append(("retainer fee billed once per month at fixed fee", z3.And(*c) if c else z3.BoolVal(True)))

    # retainer recognition
    c = []
    for k in mkeys:
        items = ret_r[k]
        want = 1 if k in due_months else 0
        c.append(iv(len(items)) == want)
        for r in items:
            c.append(iv(r.get("amount")) == FEE)
            c.append(z3.BoolVal(r.get("period") == k))
    inv.append(("retainer revenue recognised once in its month", z3.And(*c)))

    # true-up billing
    c = []
    for q in qend:
        items = tu_b[q]
        if q not in due_q:
            c.append(iv(len(items)) == 0)
            continue
        c.append(iv(len(items)) <= 1)
        c.append(z3.Sum([iv(it.get("hours_q")) for _, it in items] + [z3.IntVal(0)]) == overage[q])
        c.append(z3.Sum([iv(it.get("amount")) for _, it in items] + [z3.IntVal(0)]) == overage[q] * RATE // 4)
        for d, it in items:
            c.append(iv(it.get("rate")) == RATE)
            c.append(iv(it.get("amount")) * 4 == iv(it.get("hours_q")) * RATE)
            c.append(z3.BoolVal(d == q))
        if overage[q] > 0:
            c.append(iv(len(items)) == 1)
    inv.append(("quarterly true-up billed correctly", z3.And(*c)))

    # true-up recognition
    c = []
    for q in qend:
        items = tu_r[q]
        if q not in due_q:
            c.append(iv(len(items)) == 0)
            continue
        c.append(iv(len(items)) <= 1)
        c.append(z3.Sum([iv(r.get("amount")) for r in items] + [z3.IntVal(0)]) == overage[q] * RATE // 4)
        for r in items:
            c.append(z3.BoolVal(r.get("period") == qend[q]))
        if overage[q] > 0:
            c.append(iv(len(items)) == 1)
    inv.append(("true-up revenue recognised in final month of quarter", z3.And(*c)))

    return {"invariants": inv, "unknown": []}
