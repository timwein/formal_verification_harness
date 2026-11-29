import z3
import calendar
import datetime

TERM_START = (2026, 2)
TERM_END = (2027, 4)
FEE_Y1 = 640000
FEE_Y2 = 665600            # 6400 * 1.04 = 6656 dollars, from 2027-02
INCLUDED_Q = 120           # 30 hours
CAP_OLD_Q = 60             # 15 hours
CAP_NEW_Q = 120            # 30 hours, from 2026-12
CAP_CHANGE = (2026, 12)
RATE_OLD = 26000
RATE_NEW = 28500
RATE_CHANGE_DATE = "2027-01-01"


def _months():
    out = []
    y, m = TERM_START
    while (y, m) <= TERM_END:
        out.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


MONTHS = _months()


def _ms(ym):
    return "%04d-%02d" % ym


def _mend(ym):
    return "%04d-%02d-%02d" % (ym[0], ym[1], calendar.monthrange(ym[0], ym[1])[1])


QUARTERS = [MONTHS[i:i + 3] for i in range(0, len(MONTHS), 3)]
QEND = {_mend(q[-1]): q for q in QUARTERS}


def _fee(ym):
    return FEE_Y2 if ym >= (2027, 2) else FEE_Y1


def _int(v):
    try:
        return int(v)
    except Exception:
        return 0


def _ym(s):
    try:
        return (int(s[0:4]), int(s[5:7]))
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    asym = _ym(as_of)
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- hours used per month
    assign_ok = True
    used = {ym: 0 for ym in MONTHS}
    for tc in history.get("timecards") or []:
        if tc.get("status") != "Approved" or not tc.get("billable", False):
            continue
        try:
            ws = datetime.date.fromisoformat(tc["week_start"])
        except Exception:
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            d = ws + datetime.timedelta(days=i)
            if d.isoformat() > as_of:
                continue
            if (d.year, d.month) in used:
                used[(d.year, d.month)] += _int(h)

    due_months = [ym for ym in MONTHS if asym is not None and ym <= asym and _mend(ym) <= as_of or
                  (asym is not None and ym < asym)]
    carry = 0
    overage = {}
    for ym in MONTHS:
        if asym is None or ym > asym:
            break
        avail = INCLUDED_Q + carry
        overage[ym] = max(0, used[ym] - avail)
        cap = CAP_NEW_Q if ym >= CAP_CHANGE else CAP_OLD_Q
        carry = min(cap, max(0, avail - used[ym]))

    def rate_at(date):
        return RATE_NEW if date >= RATE_CHANGE_DATE else RATE_OLD

    exp_ret = {}
    exp_tu = {}
    for ym in due_months:
        exp_ret[_ms(ym)] = _fee(ym)
    for qe, q in QEND.items():
        if qe <= as_of and all(ym in overage for ym in q):
            h = sum(overage[ym] for ym in q)
            exp_tu[qe] = (h, h * rate_at(qe) // 4)

    bad = []          # structural violations
    seen = set()
    b_ret = {}
    b_tu_h = {}
    b_tu_a = {}
    b_tu_n = {}
    item_checks = []
    for ev in bes:
        eid = ev.get("id")
        if ("b", eid) in seen:
            bad.append("duplicate billing event id")
        seen.add(("b", eid))
        edate = str(ev.get("date", ""))
        if edate > as_of:
            bad.append("billing dated after as_of")
        for it in ev.get("items") or []:
            cat = it.get("category")
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                mo = str(it.get("month", ""))
                ym = _ym(mo)
                if ym not in MONTHS or len(mo) != 7:
                    bad.append("retainer month outside term")
                    continue
                if edate != _mend(ym):
                    bad.append("retainer not invoiced on month end")
                b_ret[mo] = b_ret.get(mo, 0) + amt
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = str(it.get("quarter_end", ""))
                if qe not in QEND:
                    bad.append("true-up quarter invalid")
                    continue
                if edate != qe:
                    bad.append("true-up not invoiced on quarter end")
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                if r != rate_at(qe):
                    bad.append("true-up rate wrong")
                if h * r != 4 * amt:
                    bad.append("true-up amount inconsistent")
                b_tu_h[qe] = b_tu_h.get(qe, 0) + h
                b_tu_a[qe] = b_tu_a.get(qe, 0) + amt
                b_tu_n[qe] = b_tu_n.get(qe, 0) + 1
            else:
                bad.append("billing item not allowed by contract")

    # ---- recognition
    lines = {}
    for r in recs:
        rid = r.get("id")
        if ("r", rid) in seen:
            bad.append("duplicate recognition id")
        seen.add(("r", rid))
        lines[rid] = r

    def key_of(r):
        s = r.get("source") or {}
        t = s.get("type")
        if t == "retainer_fee":
            mo = str(s.get("month", ""))
            if _ym(mo) in MONTHS and len(mo) == 7 and str(r.get("period")) == mo:
                return ("ret", mo)
            return None
        if t == "true_up":
            qe = str(s.get("quarter_end", ""))
            if qe in QEND and str(r.get("period")) == qe[:7]:
                return ("tu", qe)
            return None
        return None

    net = {}
    for r in recs:
        s = r.get("source") or {}
        amt = _int(r.get("amount"))
        if str(r.get("period", "")) > as_of[:7]:
            bad.append("recognition in future period")
        if s.get("type") == "reversal":
            tgt = lines.get(s.get("reverses"))
            if tgt is None or not str(s.get("reason", "")).strip() or amt >= 0:
                bad.append("unsupported reversal")
                continue
            k = key_of(tgt)
            if k is None or (tgt.get("source") or {}).get("type") == "reversal":
                bad.append("unsupported reversal")
                continue
            net[k] = net.get(k, 0) + amt
        else:
            k = key_of(r)
            if k is None:
                bad.append("recognition line not allowed")
                continue
            net[k] = net.get(k, 0) + amt

    inv = []
    inv.append(("no disallowed or malformed entries", z3.BoolVal(len(bad) == 0)))

    # billing retainer
    keys = set(exp_ret) | set(b_ret)
    inv.append(("retainer fee billed exactly once per month at fee in effect",
                z3.And([z3.Sum([z3.IntVal(b_ret.get(k, 0))]) == z3.IntVal(exp_ret.get(k, 0))
                        for k in sorted(keys)] + [z3.BoolVal(True)])))
    # true-up billing
    tkeys = set(exp_tu) | set(b_tu_h)
    cs = [z3.BoolVal(True)]
    for k in sorted(tkeys):
        eh, ea = exp_tu.get(k, (0, 0))
        cs.append(z3.IntVal(b_tu_h.get(k, 0)) == z3.IntVal(eh))
        cs.append(z3.IntVal(b_tu_a.get(k, 0)) == z3.IntVal(ea))
        cs.append(z3.IntVal(b_tu_n.get(k, 0)) <= z3.IntVal(1))
    inv.append(("quarterly overage billed correctly", z3.And(cs)))

    # recognition
    rk = set(net) | {("ret", k) for k in exp_ret} | {("tu", k) for k in exp_tu}
    cs = [z3.BoolVal(True)]
    for k in sorted(rk):
        if k[0] == "ret":
            e = exp_ret.get(k[1], 0)
        else:
            e = exp_tu.get(k[1], (0, 0))[1]
        cs.append(z3.IntVal(net.get(k, 0)) == z3.IntVal(e))
    inv.append(("revenue recognised equals amount earned in period", z3.And(cs)))

    return {"invariants": inv, "unknown": []}
