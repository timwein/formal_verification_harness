import z3
import datetime
import calendar

TERM_START = (2025, 11)
N_MONTHS = 18
FEE = 410000
INCLUDED_Q = 80
CARRY_CAP_Q = 40
RATE = 21500
PER_Q = RATE // 4  # 5375 cents per quarter-hour


def _mk(i):
    y = TERM_START[0] + (TERM_START[1] - 1 + i) // 12
    m = (TERM_START[1] - 1 + i) % 12 + 1
    return "%04d-%02d" % (y, m)


MONTHS = [_mk(i) for i in range(N_MONTHS)]


def _last_day(mstr):
    y, m = int(mstr[:4]), int(mstr[5:7])
    return "%s-%02d" % (mstr, calendar.monthrange(y, m)[1])


def _ord(s):
    try:
        return datetime.date.fromisoformat(str(s)).toordinal()
    except Exception:
        return -1


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _I(v):
    return z3.IntVal(int(v))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    as_of_ord = _ord(as_of)
    as_m = as_of[:7]
    due = [m for m in MONTHS if m <= as_m]
    due_set = set(due)

    # usage per month
    usage = {m: 0 for m in MONTHS}
    for tc in history.get("timecards", []) or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _ord(tc.get("week_start"))
        hq = tc.get("hours_q") or []
        if ws < 0:
            continue
        for i, h in enumerate(hq[:7]):
            h = _int(h)
            if h is None or h < 0:
                continue
            d = datetime.date.fromordinal(ws + i)
            if d.toordinal() > as_of_ord:
                continue
            ms = d.isoformat()[:7]
            if ms in usage:
                usage[ms] += h

    # carry-forward and overage
    carry = 0
    over = {}
    for m in MONTHS:
        if m not in due_set:
            break
        avail = INCLUDED_Q + carry
        u = usage[m]
        over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    quarters = []  # (qend_date, final_month, overage_q)
    for q in range(N_MONTHS // 3):
        fm = MONTHS[3 * q + 2]
        qe = _last_day(fm)
        if _ord(qe) <= as_of_ord:
            tot = sum(over.get(MONTHS[3 * q + k], 0) for k in range(3))
            quarters.append((qe, fm, tot))
    qmap = {qe: (fm, tot) for qe, fm, tot in quarters}

    # billing
    invalid_items = 0
    ret = {}   # month -> list of (amount, date)
    tu = {}    # qend -> list of (hours, rate, amount, date)
    stray = 0
    events = list((ledger.get("billing_events") or [])) + list((post.get("billing_events") or []))
    for ev in events:
        if not isinstance(ev, dict):
            invalid_items += 1
            continue
        edate = _ord(ev.get("date"))
        for it in ev.get("items") or []:
            if not isinstance(it, dict):
                invalid_items += 1
                continue
            comp = it.get("component")
            if it.get("category") == "Miscellaneous Adjustment" and comp == "retainer_fee":
                mo = it.get("month")
                amt = _int(it.get("amount"))
                if mo not in due_set or amt is None:
                    stray += 1
                    continue
                ret.setdefault(mo, []).append((amt, edate))
            elif it.get("category") == "Miscellaneous Adjustment" and comp == "true_up":
                qe = it.get("quarter_end")
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                amt = _int(it.get("amount"))
                if qe not in qmap or h is None or r is None or amt is None:
                    stray += 1
                    continue
                tu.setdefault(qe, []).append((h, r, amt, edate))
            else:
                invalid_items += 1

    inv = []
    inv.append(("only retainer fee and true-up billing allowed",
                _I(invalid_items) == 0))
    inv.append(("no billing for unknown, future or malformed periods",
                _I(stray) == 0))

    conds = []
    for m in due:
        items = ret.get(m, [])
        conds.append(_I(len(items)) == 1)
        conds.append(z3.Sum([_I(0)] + [_I(a) for a, d in items]) == _I(FEE))
        want = _ord(m + "-01")
        conds.append(z3.Sum([_I(0)] + [_I(1) for a, d in items if d != want]) == 0)
    inv.append(("retainer fee billed once per month at monthly fee on first day",
                z3.And(conds) if conds else z3.BoolVal(True)))

    conds = []
    for qe, fm, tot in quarters:
        items = tu.get(qe, [])
        conds.append(_I(len(items)) == (1 if tot > 0 else 0))
        conds.append(z3.Sum([_I(0)] + [_I(h) for h, r, a, d in items]) == _I(tot))
        conds.append(z3.Sum([_I(0)] + [_I(a) for h, r, a, d in items]) == _I(tot * PER_Q))
        conds.append(z3.Sum([_I(0)] + [_I(1) for h, r, a, d in items if r != RATE]) == 0)
        conds.append(z3.Sum([_I(0)] + [_I(1) for h, r, a, d in items if h * r != 4 * a]) == 0)
        want = _ord(qe)
        conds.append(z3.Sum([_I(0)] + [_I(1) for h, r, a, d in items if d != want]) == 0)
    inv.append(("true-up billed for quarter overage at contract rate on quarter end",
                z3.And(conds) if conds else z3.BoolVal(True)))

    # recognition
    lines = list((ledger.get("recognition") or [])) + list((post.get("recognition") or []))
    keyof = {}
    bad_src = 0
    bad_period = 0
    bad_rev = 0
    net = {}
    pending = []
    for ln in lines:
        if not isinstance(ln, dict):
            bad_src += 1
            continue
        src = ln.get("source") or {}
        amt = _int(ln.get("amount"))
        t = src.get("type") if isinstance(src, dict) else None
        if amt is None:
            bad_src += 1
            continue
        if t == "retainer_fee":
            mo = src.get("month")
            k = ("r", mo)
            if mo not in due_set:
                bad_src += 1
                continue
            if ln.get("period") != mo:
                bad_period += 1
            keyof[ln.get("id")] = k
            net[k] = net.get(k, 0) + amt
        elif t == "true_up":
            qe = src.get("quarter_end")
            k = ("t", qe)
            if qe not in qmap:
                bad_src += 1
                continue
            if ln.get("period") != qmap[qe][0]:
                bad_period += 1
            keyof[ln.get("id")] = k
            net[k] = net.get(k, 0) + amt
        elif t == "reversal":
            pending.append((ln, amt, src))
        else:
            bad_src += 1
    for ln, amt, src in pending:
        k = keyof.get(src.get("reverses"))
        reason = src.get("reason")
        if k is None or amt >= 0 or not reason:
            bad_rev += 1
            continue
        net[k] = net.get(k, 0) + amt

    inv.append(("only retainer and true-up recognition in valid periods",
                _I(bad_src) == 0))
    inv.append(("recognition booked in the period earned", _I(bad_period) == 0))
    inv.append(("reversals explicit, negative, supported", _I(bad_rev) == 0))

    exp = {}
    for m in due:
        exp[("r", m)] = FEE
    for qe, fm, tot in quarters:
        exp[("t", qe)] = tot * PER_Q
    conds = []
    for k in set(exp) | set(net):
        conds.append(_I(net.get(k, 0)) == _I(exp.get(k, 0)))
    inv.append(("net recognition equals earned retainer and overage",
                z3.And(conds) if conds else z3.BoolVal(True)))

    return {"invariants": inv, "unknown": []}
