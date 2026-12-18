import z3
import datetime
import calendar

START_Y, START_M = 2026, 1
N_MONTHS = 24
TRUEUP_RATE = 17500  # cents per hour


def _fee_cents(idx):
    # monthly fee in cents for month index idx (0 = 2026-01)
    if idx < 9:
        return 25600 * 100
    if idx < 12:
        return 19200 * 100
    base = 19200
    years = idx // 12  # anniversaries passed (>=1 here)
    for _ in range(years):
        base = (base * 103 + 50) // 100
    return base * 100


def _included_q(idx):
    return (160 if idx < 9 else 120) * 4


def _cap_q(idx):
    return (40 if idx < 22 else 60) * 4


def _mkey(y, m):
    return (y - START_Y) * 12 + (m - START_M)


def _month_label(idx):
    y = START_Y + idx // 12
    m = idx % 12 + 1
    return "%04d-%02d" % (y, m)


def _month_end(idx):
    y = START_Y + idx // 12
    m = idx % 12 + 1
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def _pdate(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _idx_of_label(s):
    try:
        y, m = s.split("-")[:2]
        return _mkey(int(y), int(m))
    except Exception:
        return None


def _S(vals):
    return z3.Sum([z3.IntVal(v) for v in vals] + [z3.IntVal(0)])


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    asof = _pdate(action.get("as_of", ""))
    if asof is None:
        asof = datetime.date(2026, 1, 31)
    last = _mkey(asof.year, asof.month)
    if asof.day != calendar.monthrange(asof.year, asof.month)[1]:
        last -= 1  # only complete months
    last = min(last, N_MONTHS - 1)

    # ---- hours used per month
    used = [0] * N_MONTHS
    seen = set()
    for tc in history.get("timecards", []) or []:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        if tc.get("id") in seen:
            continue
        seen.add(tc.get("id"))
        ws = _pdate(tc.get("week_start", ""))
        if ws is None:
            continue
        for i, h in enumerate(tc.get("hours_q", []) or []):
            d = ws + datetime.timedelta(days=i)
            if d > asof:
                continue
            k = _mkey(d.year, d.month)
            if 0 <= k < N_MONTHS:
                used[k] += _int(h)

    # ---- simulate carry forward and overage
    carry = 0
    over_q_by_quarter = {}
    qacc = 0
    for idx in range(0, max(last, -1) + 1):
        avail = _included_q(idx) + carry
        u = used[idx]
        qacc += max(0, u - avail)
        carry = min(_cap_q(idx), max(0, avail - u))
        if idx % 3 == 2:
            over_q_by_quarter[idx] = qacc
            qacc = 0
            carry = 0
    quarters = sorted(over_q_by_quarter.keys())  # quarter-end month indexes

    # ---- gather billing
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    bad_bill = 0
    fee_items = {i: [] for i in range(last + 1)}
    fee_date_bad = 0
    tu_items = {q: [] for q in quarters}
    tu_bad_fields = 0
    for ev in events:
        edate = ev.get("date")
        for it in ev.get("items", []) or []:
            if it.get("category") != "Miscellaneous Adjustment":
                bad_bill += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                k = _idx_of_label(str(it.get("month", "")))
                if k is None or k not in fee_items:
                    bad_bill += 1
                    continue
                fee_items[k].append(_int(it.get("amount")))
                if edate != _month_end(k):
                    fee_date_bad += 1
            elif comp == "true_up":
                qe = _pdate(str(it.get("quarter_end", "")))
                k = _mkey(qe.year, qe.month) if qe else None
                if k is None or k not in tu_items or qe.isoformat() != _month_end(k):
                    bad_bill += 1
                    continue
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                a = _int(it.get("amount"))
                tu_items[k].append((h, a))
                if r != TRUEUP_RATE or h * r != a * 4 or edate != _month_end(k):
                    tu_bad_fields += 1
            else:
                bad_bill += 1

    inv = []
    inv.append(("only retainer fee and true-up billing at valid periods", z3.IntVal(bad_bill) == 0))
    inv.append(("retainer fee billed once per month at fee in effect",
                z3.And([z3.And(z3.IntVal(len(fee_items[i])) == 1,
                               _S(fee_items[i]) == z3.IntVal(_fee_cents(i)))
                        for i in fee_items] + [z3.BoolVal(True)])))
    inv.append(("retainer fee invoiced on month end", z3.IntVal(fee_date_bad) == 0))
    tu_conds = []
    for q in quarters:
        hrs = over_q_by_quarter[q]
        exp_amt = hrs * TRUEUP_RATE // 4
        items = tu_items[q]
        tu_conds.append(z3.And(z3.IntVal(len(items)) <= 1,
                               _S([a for _, a in items]) == z3.IntVal(exp_amt),
                               _S([h for h, _ in items]) == z3.IntVal(hrs)))
    inv.append(("true-up billed once per quarter at overage hours", z3.And(tu_conds + [z3.BoolVal(True)])))
    inv.append(("true-up rate, amount and date valid", z3.IntVal(tu_bad_fields) == 0))

    # ---- recognition
    lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    byid = {}
    for ln in lines:
        byid[ln.get("id")] = ln
    bad_rec = 0
    fee_net = {i: [] for i in range(last + 1)}
    tu_net = {q: [] for q in quarters}

    def key_of(ln):
        src = ln.get("source") or {}
        t = src.get("type")
        if t == "retainer_fee":
            k = _idx_of_label(str(src.get("month", "")))
            if k in fee_net and ln.get("period") == _month_label(k):
                return ("f", k)
        elif t == "true_up":
            qe = _pdate(str(src.get("quarter_end", "")))
            k = _mkey(qe.year, qe.month) if qe else None
            if k in tu_net and ln.get("period") == _month_label(k):
                return ("t", k)
        return None

    for ln in lines:
        src = ln.get("source") or {}
        t = src.get("type")
        amt = _int(ln.get("amount"))
        if t in ("retainer_fee", "true_up"):
            kk = key_of(ln)
            if kk is None or amt < 0:
                bad_rec += 1
                continue
            (fee_net if kk[0] == "f" else tu_net)[kk[1]].append(amt)
        elif t == "reversal":
            tgt = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or not isinstance(reason, str) or not reason.strip() or amt >= 0:
                bad_rec += 1
                continue
            tk = key_of(tgt)
            if tk is None or -amt > _int(tgt.get("amount")):
                bad_rec += 1
                continue
            (fee_net if tk[0] == "f" else tu_net)[tk[1]].append(amt)
        else:
            bad_rec += 1

    inv.append(("recognition lines valid type, period and sign", z3.IntVal(bad_rec) == 0))
    inv.append(("retainer fee revenue equals fee for each month",
                z3.And([_S(fee_net[i]) == z3.IntVal(_fee_cents(i)) for i in fee_net] + [z3.BoolVal(True)])))
    inv.append(("true-up revenue equals overage in final month of quarter",
                z3.And([_S(tu_net[q]) == z3.IntVal(over_q_by_quarter[q] * TRUEUP_RATE // 4)
                        for q in quarters] + [z3.BoolVal(True)])))

    return {"invariants": inv, "unknown": []}
