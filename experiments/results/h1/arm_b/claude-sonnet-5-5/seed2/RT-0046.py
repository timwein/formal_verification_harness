import z3
import datetime
import calendar


def _pd(s):
    y, m, d = s.split("-")
    return datetime.date(int(y), int(m), int(d))


def _mk(d):
    return "%04d-%02d" % (d.year, d.month)


def _mend(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _fee(y, m):
    k = y * 12 + m
    if k < 2026 * 12 + 10:
        return 2560000
    if y == 2026:
        return 1920000
    return 1977600  # 19,200 * 1.03 = 19,776 from the 2027 anniversary


def _inc(y, m):
    return 640 if y * 12 + m < 2026 * 12 + 10 else 480


def _cap(y, m):
    return 240 if y * 12 + m >= 2027 * 12 + 11 else 160


RATE = 17500


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action["as_of"])

    # months in scope
    months = []
    y, m = 2026, 1
    while (y, m) <= (2027, 12) and _mend(y, m) <= as_of:
        months.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1

    # usage per month from approved billable timecards
    tcs = {}
    for tc in history.get("timecards", []) or []:
        tcs[tc.get("id")] = tc
    usage = {}
    for tc in tcs.values():
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        ws = _pd(tc["week_start"])
        for i, h in enumerate(tc.get("hours_q", []) or []):
            d = ws + datetime.timedelta(days=i)
            if d <= as_of:
                usage[_mk(d)] = usage.get(_mk(d), 0) + h

    carry = 0
    qover = {}
    for (y, m) in months:
        u = usage.get("%04d-%02d" % (y, m), 0)
        avail = _inc(y, m) + carry
        over = max(0, u - avail)
        rem = max(0, avail - u)
        carry = min(_cap(y, m), rem)
        qe = _mend(y, ((m - 1) // 3 + 1) * 3)
        qover[qe] = qover.get(qe, 0) + over
        if m % 3 == 0:
            carry = 0
    exp_q = {}
    for qe, o in qover.items():
        if qe <= as_of:
            exp_q[qe.isoformat()] = o

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    ret_items = {}
    tu_items = {}
    bad_items = 0
    for ev in events:
        for it in ev.get("items", []) or []:
            if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee":
                ret_items.setdefault(it.get("month"), []).append((it.get("amount", 0), ev.get("date")))
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up":
                tu_items.setdefault(it.get("quarter_end"), []).append(
                    (it.get("amount", 0), it.get("hours_q"), it.get("rate"), ev.get("date")))
            else:
                bad_items += 1

    ret_rec = {}
    tu_rec = {}
    bad_rec = 0
    for r in recs:
        s = r.get("source") or {}
        t = s.get("type")
        if t == "retainer_fee":
            ret_rec.setdefault(s.get("month"), []).append((r.get("amount", 0), r.get("period")))
        elif t == "true_up":
            tu_rec.setdefault(s.get("quarter_end"), []).append((r.get("amount", 0), r.get("period")))
        else:
            bad_rec += 1

    def B(x):
        return z3.BoolVal(bool(x))

    def I(x):
        return z3.IntVal(int(x))

    exp_months = {"%04d-%02d" % (y, m): (y, m) for (y, m) in months}

    c_bill = []
    c_rec = []
    for k, (y, m) in exp_months.items():
        fee = _fee(y, m)
        its = ret_items.get(k, [])
        c_bill.append(B(len(its) == 1))
        c_bill.append(z3.Sum([I(a) for a, _ in its] + [I(0)]) == I(fee))
        c_bill.append(B(all(d == _mend(y, m).isoformat() for _, d in its)))
        rs = ret_rec.get(k, [])
        c_rec.append(B(len(rs) == 1))
        c_rec.append(z3.Sum([I(a) for a, _ in rs] + [I(0)]) == I(fee))
        c_rec.append(B(all(p == k for _, p in rs)))
    extra_ret = [k for k in list(ret_items) + list(ret_rec) if k not in exp_months]

    t_bill = []
    t_rec = []
    for qk, o in exp_q.items():
        amt = o * RATE // 4
        qd = _pd(qk)
        its = tu_items.get(qk, [])
        t_bill.append(z3.Sum([I(a) for a, _, _, _ in its] + [I(0)]) == I(amt))
        t_bill.append(B(len(its) == (1 if o > 0 else 0) or (o == 0 and all(a == 0 for a, _, _, _ in its))))
        for a, h, r, d in its:
            if o > 0:
                t_bill.append(B(h == o and r == RATE and d == qk))
        rs = tu_rec.get(qk, [])
        t_rec.append(z3.Sum([I(a) for a, _ in rs] + [I(0)]) == I(amt))
        t_rec.append(B(len(rs) == (1 if o > 0 else 0) or (o == 0 and all(a == 0 for a, _ in rs))))
        pm = "%04d-%02d" % (qd.year, qd.month)
        t_rec.append(B(all(p == pm for _, p in rs)))
    extra_tu = [k for k in list(tu_items) + list(tu_rec) if k not in exp_q]

    ev_ids = [e.get("id") for e in events]
    rc_ids = [r.get("id") for r in recs]

    inv = [
        ("retainer fee billed once at correct amount", z3.And(c_bill) if c_bill else B(True)),
        ("retainer fee recognised once in its month", z3.And(c_rec) if c_rec else B(True)),
        ("no retainer entries outside term/as_of", B(len(extra_ret) == 0)),
        ("true-up billed correctly", z3.And(t_bill) if t_bill else B(True)),
        ("true-up recognised correctly", z3.And(t_rec) if t_rec else B(True)),
        ("no true-up for unexpected quarter", B(len(extra_tu) == 0)),
        ("only retainer and true-up billing items allowed", B(bad_items == 0)),
        ("only retainer and true-up recognition allowed", B(bad_rec == 0)),
        ("no duplicate ids", B(len(set(ev_ids)) == len(ev_ids) and len(set(rc_ids)) == len(rc_ids))),
    ]
    return {"invariants": inv, "unknown": []}
