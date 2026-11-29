import z3
import datetime
import calendar


def _int(x):
    try:
        return int(x)
    except Exception:
        return 0


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _ms(y, m):
    return "%04d-%02d" % (y, m)


def _fee(y, m):
    if (y, m) < (2026, 10):
        return 25600 * 100
    if (y, m) < (2027, 1):
        return 19200 * 100
    return 19776 * 100  # 19200 * 1.03 = 19776 (annual adjustment on 2027-01-01)


def _inc(y, m):
    return 160 * 4 if (y, m) < (2026, 10) else 120 * 4


def _cap(y, m):
    return 60 * 4 if (y, m) >= (2027, 11) else 40 * 4


OVER_RATE = 17500


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    asof = _date(action.get("as_of"))
    if asof is None:
        asof = datetime.date(2026, 1, 1)
    asof_ym = (asof.year, asof.month)

    # expected months
    months = []
    y, m = 2026, 1
    while (y, m) <= (2027, 12) and (y, m) <= asof_ym:
        months.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1

    # hours used
    used = {}
    seen = set()
    for tc in history.get("timecards", []) or []:
        try:
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            if tc.get("id") in seen:
                continue
            seen.add(tc.get("id"))
            ws = _date(tc.get("week_start"))
            if ws is None:
                continue
            for i, h in enumerate(tc.get("hours_q") or []):
                d = ws + datetime.timedelta(days=i)
                if d <= asof and (2026, 1) <= (d.year, d.month) <= (2027, 12):
                    used[(d.year, d.month)] = used.get((d.year, d.month), 0) + _int(h)
        except Exception:
            continue

    # carry / overage
    over = {}
    carry = 0
    for (y, m) in months:
        if (m - 1) % 3 == 0:
            carry = 0
        avail = _inc(y, m) + carry
        u = used.get((y, m), 0)
        over[(y, m)] = max(0, u - avail)
        carry = min(_cap(y, m), max(0, avail - u))
    qover = {}
    qtotal = {}
    for (y, m) in months:
        q0 = ((m - 1) // 3) * 3 + 1
        qe = (y, q0 + 2)
        qtotal[qe] = qtotal.get(qe, 0) + over[(y, m)]
    for (y, m) in months:
        if m % 3 == 0:
            last = calendar.monthrange(y, m)[1]
            qover["%04d-%02d-%02d" % (y, m, last)] = qtotal.get((y, m), 0)

    exp_ret = {_ms(y, m): _fee(y, m) for (y, m) in months}

    # collect billing
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    structure_ok = True
    ids = set()
    ret_items = []   # (month, amount, event date)
    tu_items = []    # (qe, hours, rate, amount, event date)
    for ev in events:
        if not isinstance(ev, dict):
            structure_ok = False
            continue
        if ev.get("id") in ids:
            structure_ok = False
        ids.add(ev.get("id"))
        d = _date(ev.get("date"))
        if d is None or d > asof:
            structure_ok = False
        for it in ev.get("items", []) or []:
            if not isinstance(it, dict):
                structure_ok = False
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                structure_ok = False
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                ret_items.append((str(it.get("month")), _int(it.get("amount")), str(ev.get("date"))))
            elif comp == "true_up":
                tu_items.append((str(it.get("quarter_end")), _int(it.get("hours_q")),
                                 _int(it.get("rate")), _int(it.get("amount")), str(ev.get("date"))))
            else:
                structure_ok = False

    invs = []
    invs.append(("billing entries allowed and well-formed", z3.BoolVal(structure_ok)))

    # retainer billing
    conds = []
    for ms, fee in exp_ret.items():
        mt = [it for it in ret_items if it[0] == ms]
        y, m = int(ms[:4]), int(ms[5:])
        eom = "%s-%02d" % (ms, calendar.monthrange(y, m)[1])
        conds.append(z3.BoolVal(len(mt) == 1))
        conds.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(i[1]) for i in mt]) == z3.IntVal(fee))
        conds.append(z3.BoolVal(all(i[2] == eom for i in mt)))
    conds.append(z3.BoolVal(all(i[0] in exp_ret for i in ret_items)))
    invs.append(("retainer fee billed once per month at correct amount", z3.And(conds)))

    # true-up billing
    conds = []
    for qe, oh in qover.items():
        mt = [it for it in tu_items if it[0] == qe]
        conds.append(z3.BoolVal(len(mt) <= 1 and (oh == 0 or len(mt) == 1)))
        conds.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(i[1]) for i in mt]) == z3.IntVal(oh))
        conds.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(i[3]) for i in mt]) ==
                     z3.IntVal(oh * OVER_RATE // 4))
        for i in mt:
            conds.append(z3.IntVal(i[2]) == z3.IntVal(OVER_RATE))
            conds.append(z3.IntVal(i[3]) == z3.IntVal(i[1]) * z3.IntVal(OVER_RATE) / 4
                         if False else z3.IntVal(i[3]) * 4 == z3.IntVal(i[1]) * OVER_RATE)
            conds.append(z3.BoolVal(i[4] == qe))
    conds.append(z3.BoolVal(all(i[0] in qover for i in tu_items)))
    invs.append(("quarterly true-up billed correctly", z3.And(conds)))

    # recognition
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    byid = {}
    rec_ok = True
    for r in recs:
        if not isinstance(r, dict):
            rec_ok = False
            continue
        if r.get("id") in byid:
            rec_ok = False
        byid[r.get("id")] = r

    def key_of(r):
        src = r.get("source") or {}
        t = src.get("type")
        if t == "retainer_fee":
            return ("r", str(src.get("month")))
        if t == "true_up":
            return ("t", str(src.get("quarter_end")))
        return None

    net = {}
    for r in recs:
        if not isinstance(r, dict):
            continue
        src = r.get("source") or {}
        if not isinstance(src, dict):
            rec_ok = False
            continue
        amt = _int(r.get("amount"))
        if src.get("type") == "reversal":
            tg = byid.get(src.get("reverses"))
            k = key_of(tg) if isinstance(tg, dict) else None
            reason = src.get("reason")
            if k is None or amt >= 0 or not (isinstance(reason, str) and reason.strip()):
                rec_ok = False
                continue
            net[k] = net.get(k, 0) + amt
        else:
            k = key_of(r)
            if k is None:
                rec_ok = False
                continue
            per = str(r.get("period"))
            if k[0] == "r" and per != k[1]:
                rec_ok = False
            if k[0] == "t" and per != k[1][:7]:
                rec_ok = False
            if amt < 0:
                rec_ok = False
            net[k] = net.get(k, 0) + amt
    invs.append(("recognition entries allowed, timed and reversals supported", z3.BoolVal(rec_ok)))

    expected = {}
    for ms, fee in exp_ret.items():
        expected[("r", ms)] = fee
    for qe, oh in qover.items():
        expected[("t", qe)] = oh * OVER_RATE // 4
    conds = []
    for k, v in expected.items():
        conds.append(z3.IntVal(net.get(k, 0)) == z3.IntVal(v))
    for k, v in net.items():
        if k not in expected:
            conds.append(z3.BoolVal(v == 0 and False))
    invs.append(("recognised revenue equals earned retainer and overage", z3.And(conds) if conds else z3.BoolVal(True)))

    return {"invariants": invs, "unknown": []}
