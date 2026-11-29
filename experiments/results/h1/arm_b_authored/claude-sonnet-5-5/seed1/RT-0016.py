import z3
import datetime
import calendar

FEE0 = 600000
FEE1 = 624000          # 6,000 x 1.04 = 6,240 from the first anniversary, 2026-10-01
INCLUDED_Q = 120       # 30 hours
CAP0_Q = 120           # 30 hours before 2026-02-01
CAP1_Q = 240           # 60 hours from CO-1 effective date
RATE0 = 23000
RATE1 = 25000          # from CO-2 effective date 2026-10-01
TERM_START = (2025, 10)
N_MONTHS = 24


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _mkey(i):
    y = TERM_START[0] + (TERM_START[1] - 1 + i) // 12
    m = (TERM_START[1] - 1 + i) % 12 + 1
    return y, m


def _mstr(i):
    y, m = _mkey(i)
    return "%04d-%02d" % (y, m)


def _mend(i):
    y, m = _mkey(i)
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _fee(i):
    return FEE0 if i < 12 else FEE1


def _cap(i):
    return CAP0_Q if _mstr(i) < "2026-02" else CAP1_Q


def _rate_on(d):
    return RATE0 if d < datetime.date(2026, 10, 1) else RATE1


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or datetime.date(1970, 1, 1)

    # ---- usage per month from approved billable timecards, up to as_of
    usage = [0] * N_MONTHS
    idx = {_mstr(i): i for i in range(N_MONTHS)}
    seen = set()
    for tc in history.get("timecards", []) or []:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        tid = tc.get("id")
        if tid in seen:
            continue
        seen.add(tid)
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        for k, h in enumerate(tc.get("hours_q") or []):
            h = _int(h)
            if h is None:
                continue
            d = ws + datetime.timedelta(days=k)
            if d <= as_of:
                mi = idx.get(d.strftime("%Y-%m"))
                if mi is not None:
                    usage[mi] += h

    # ---- simulate carry-forward
    carry = 0
    over = [0] * N_MONTHS
    for i in range(N_MONTHS):
        avail = INCLUDED_Q + carry
        if usage[i] > avail:
            over[i] = usage[i] - avail
            carry = 0
        else:
            carry = min(_cap(i), avail - usage[i])

    exp_fee = {}
    for i in range(N_MONTHS):
        if _mend(i) <= as_of or _mstr(i) == as_of.strftime("%Y-%m"):
            if _mend(i) <= as_of:
                exp_fee[_mstr(i)] = _fee(i)
    exp_tu = {}
    for q in range(N_MONTHS // 3):
        qe = _mend(q * 3 + 2)
        if qe <= as_of:
            hq = sum(over[q * 3:q * 3 + 3])
            r = _rate_on(qe)
            exp_tu[qe.isoformat()] = (hq, r, hq * r // 4)

    # ---- collect billing items
    events = list(ledger.get("billing_events", []) or [])
    new_events = list(post.get("billing_events", []) or [])
    bad_items = []
    bad_dates = []
    fee_items = {}
    tu_items = {}
    for ev, is_new in [(e, False) for e in events] + [(e, True) for e in new_events]:
        ed = _d(ev.get("date")) if isinstance(ev, dict) else None
        if is_new and ed != as_of:
            bad_dates.append(str(ev.get("id")) if isinstance(ev, dict) else "?")
        if not isinstance(ev, dict):
            bad_items.append("event")
            continue
        for it in ev.get("items", []) or []:
            if not isinstance(it, dict):
                bad_items.append("item")
                continue
            cat = it.get("category")
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if cat != "Miscellaneous Adjustment" or amt is None:
                bad_items.append(str(cat))
            elif comp == "retainer_fee":
                m = it.get("month")
                fee_items.setdefault(m, []).append(amt)
                if ed is None or m not in idx or _mend(idx[m]) != ed:
                    bad_dates.append("fee " + str(m))
            elif comp == "true_up":
                qe = it.get("quarter_end")
                tu_items.setdefault(qe, []).append(
                    (amt, _int(it.get("hours_q")), _int(it.get("rate"))))
                if ed is None or _d(qe) != ed:
                    bad_dates.append("tu " + str(qe))
            else:
                bad_items.append(str(comp))

    invs = []
    invs.append(("no unsupported billing items",
                 z3.BoolVal(len(bad_items) == 0)))
    invs.append(("billing dates", z3.BoolVal(len(bad_dates) == 0)))

    # retainer fee billing
    conds = [z3.BoolVal(all(k in exp_fee for k in fee_items))]
    for m, f in exp_fee.items():
        lst = fee_items.get(m, [])
        conds.append(z3.IntVal(len(lst)) == 1)
        conds.append(z3.Sum([z3.IntVal(a) for a in lst] + [z3.IntVal(0)]) == f)
    invs.append(("monthly fee billed once at correct amount", z3.And(conds)))

    # true-up billing
    conds = [z3.BoolVal(all(k in exp_tu for k in tu_items))]
    for qe, (hq, r, a) in exp_tu.items():
        lst = tu_items.get(qe, [])
        if hq > 0:
            conds.append(z3.IntVal(len(lst)) == 1)
        else:
            conds.append(z3.IntVal(len(lst)) <= 1)
        for (amt, h, rt) in lst:
            conds.append(z3.IntVal(amt) == a)
            conds.append(z3.BoolVal(h == hq and rt == r))
    invs.append(("overage true-up hours, rate and amount", z3.And(conds)))

    # ---- recognition
    lines = {}
    allrec = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    for ln in allrec:
        if isinstance(ln, dict):
            lines[ln.get("id")] = ln
    net_fee = {}
    net_tu = {}
    bad_rec = []

    def key_of(ln):
        src = ln.get("source") or {}
        t = src.get("type")
        if t == "retainer_fee":
            m = src.get("month")
            if ln.get("period") != m:
                return None
            return ("f", m)
        if t == "true_up":
            qe = src.get("quarter_end")
            if not isinstance(qe, str) or ln.get("period") != qe[:7]:
                return None
            return ("t", qe)
        return None

    for ln in allrec:
        if not isinstance(ln, dict):
            bad_rec.append("line")
            continue
        amt = _int(ln.get("amount"))
        src = ln.get("source") or {}
        if amt is None or not isinstance(src, dict):
            bad_rec.append("amount")
            continue
        if src.get("type") == "reversal":
            tgt = lines.get(src.get("reverses"))
            reason = src.get("reason")
            if (tgt is None or amt >= 0 or not isinstance(reason, str)
                    or not reason.strip()
                    or (tgt.get("source") or {}).get("type") == "reversal"):
                bad_rec.append("reversal")
                continue
            k = key_of(tgt)
        else:
            k = key_of(ln)
        if k is None:
            bad_rec.append(str(src.get("type")))
            continue
        d = net_fee if k[0] == "f" else net_tu
        d[k[1]] = d.get(k[1], 0) + amt
    invs.append(("recognition lines are allowed and well-formed",
                 z3.BoolVal(len(bad_rec) == 0)))

    conds = [z3.BoolVal(all(k in exp_fee for k in net_fee))]
    for m, f in exp_fee.items():
        conds.append(z3.IntVal(net_fee.get(m, 0)) == f)
    invs.append(("monthly fee revenue earned in its month", z3.And(conds)))

    conds = [z3.BoolVal(all(k in exp_tu and exp_tu[k][2] >= 0 for k in net_tu))]
    for qe, (hq, r, a) in exp_tu.items():
        conds.append(z3.IntVal(net_tu.get(qe, 0)) == a)
    invs.append(("overage revenue earned in quarter-end month", z3.And(conds)))

    return {"invariants": invs, "unknown": []}
