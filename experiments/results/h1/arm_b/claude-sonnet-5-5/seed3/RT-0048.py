import z3
import datetime
import calendar


def check(history: dict, ledger: dict, action: dict) -> dict:
    TERM_START = (2026, 2)
    TERM_END = (2027, 4)
    BASE_FEE = 640000
    INCL_Q = 120
    CO1 = datetime.date(2026, 12, 1)
    CO2 = datetime.date(2027, 1, 1)

    def pd(s):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None

    def iv(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else 0

    def mend(y, m):
        return datetime.date(y, m, calendar.monthrange(y, m)[1])

    def ms(y, m):
        return "%04d-%02d" % (y, m)

    def idx(y, m):
        return y * 12 + m - 1

    def fromidx(i):
        return (i // 12, i % 12 + 1)

    as_of = pd(action.get("as_of", "")) or datetime.date(1900, 1, 1)

    months = []
    i = idx(*TERM_START)
    while i <= idx(*TERM_END):
        months.append(fromidx(i))
        i += 1

    def fee(y, m):
        n = (idx(y, m) - idx(*TERM_START)) // 12
        f = BASE_FEE // 100
        for _ in range(n):
            f = (f * 104 + 50) // 100
        return f * 100

    def cap(y, m):
        return 120 if datetime.date(y, m, 1) >= CO1 else 60

    def rate_at(d):
        return 28500 if d >= CO2 else 26000

    # hours used per month
    used = {}
    seen = set()
    assigns = history.get("assignments", [])
    for tc in history.get("timecards", []):
        if tc.get("id") in seen:
            continue
        seen.add(tc.get("id"))
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        ws = pd(tc.get("week_start", ""))
        if ws is None:
            continue
        for k, h in enumerate(tc.get("hours_q", [])):
            d = ws + datetime.timedelta(days=k)
            if d <= as_of:
                used[(d.year, d.month)] = used.get((d.year, d.month), 0) + iv(h)

    # overage per month, carry
    carry = 0
    over = {}
    for (y, m) in months:
        if mend(y, m) > as_of:
            break
        avail = INCL_Q + carry
        u = used.get((y, m), 0)
        over[(y, m)] = max(0, u - avail)
        carry = min(cap(y, m), max(0, avail - u))

    # quarters
    quarters = []
    for q in range(0, len(months), 3):
        grp = months[q:q + 3]
        quarters.append(grp)
    exp_fee = {}
    exp_tu = {}
    for (y, m) in months:
        if mend(y, m) <= as_of:
            exp_fee[ms(y, m)] = fee(y, m)
    for grp in quarters:
        ly, lm = grp[-1]
        qe = mend(ly, lm)
        if qe <= as_of:
            hrs = sum(over.get(g, 0) for g in grp)
            if hrs > 0:
                exp_tu[qe.isoformat()] = (hrs, rate_at(qe), hrs * rate_at(qe) // 4, ms(ly, lm))

    # billing
    bad_bill = 0
    fee_bill = {}
    tu_bill = {}
    tu_detail_bad = 0
    events = list(ledger.get("billing_events", [])) + list(action.get("post", {}).get("billing_events", []))
    for be in events:
        bd = pd(be.get("date", ""))
        for it in be.get("items", []):
            comp = it.get("component")
            if it.get("category") == "Miscellaneous Adjustment" and comp == "retainer_fee":
                mo = it.get("month")
                try:
                    y, m = int(mo[:4]), int(mo[5:7])
                    okd = bd == mend(y, m)
                except Exception:
                    okd = False
                if not okd:
                    bad_bill += 1
                fee_bill.setdefault(mo, []).append(iv(it.get("amount")))
            elif it.get("category") == "Miscellaneous Adjustment" and comp == "true_up":
                qe = it.get("quarter_end")
                e = exp_tu.get(qe)
                if bd is None or qe != bd.isoformat():
                    bad_bill += 1
                if e is not None:
                    if iv(it.get("hours_q")) != e[0] or iv(it.get("rate")) != e[1]:
                        tu_detail_bad += 1
                else:
                    tu_detail_bad += 0
                tu_bill.setdefault(qe, []).append(iv(it.get("amount")))
            else:
                bad_bill += 1

    # recognition
    lines = list(ledger.get("recognition", [])) + list(action.get("post", {}).get("recognition", []))
    byid = {l.get("id"): l for l in lines if l.get("id") is not None}
    bad_rec = 0
    fee_rec = {}
    tu_rec = {}

    def addrec(src, period, amt, sign):
        nonlocal bad_rec
        t = src.get("type")
        if t == "retainer_fee":
            mo = src.get("month")
            if period != mo and sign > 0:
                bad_rec += 1
            d = fee_rec.setdefault(mo, [0, 0])
        elif t == "true_up":
            qe = src.get("quarter_end")
            e = exp_tu.get(qe)
            if sign > 0 and (e is None or period != e[3]):
                bad_rec += 1
            d = tu_rec.setdefault(qe, [0, 0])
        else:
            bad_rec += 1
            return
        d[0] += amt
        d[1] += sign

    for l in lines:
        src = l.get("source", {}) or {}
        amt = iv(l.get("amount"))
        per = l.get("period")
        pdte = pd(str(per) + "-01") if isinstance(per, str) else None
        if pdte is None or mend(pdte.year, pdte.month) > as_of:
            bad_rec += 1
        if src.get("type") == "reversal":
            tgt = byid.get(src.get("reverses"))
            if tgt is None or not src.get("reason") or amt >= 0:
                bad_rec += 1
                continue
            tsrc = tgt.get("source", {}) or {}
            if tsrc.get("type") == "reversal":
                bad_rec += 1
                continue
            addrec(tsrc, None, amt, -1)
        else:
            addrec(src, per, amt, 1)

    Z = z3.IntVal
    inv = []

    cf = []
    for mo in set(list(exp_fee) + list(fee_bill)):
        e = exp_fee.get(mo)
        a = fee_bill.get(mo, [])
        if e is None:
            cf.append(z3.BoolVal(False))
        else:
            cf.append(z3.And(Z(len(a)) == 1, z3.Sum([Z(x) for x in a] + [Z(0)]) == Z(e)))
    inv.append(("retainer fee billed once at correct amount", z3.And(cf) if cf else z3.BoolVal(True)))

    ct = []
    for qe in set(list(exp_tu) + list(tu_bill)):
        e = exp_tu.get(qe)
        a = tu_bill.get(qe, [])
        if e is None:
            ct.append(z3.BoolVal(False))
        else:
            ct.append(z3.And(Z(len(a)) == 1, z3.Sum([Z(x) for x in a] + [Z(0)]) == Z(e[2])))
    inv.append(("true-up billed once at correct amount", z3.And(ct) if ct else z3.BoolVal(True)))
    inv.append(("true-up hours and rate correct", Z(tu_detail_bad) == 0))
    inv.append(("only allowed billing items and dates", Z(bad_bill) == 0))

    cr = []
    for mo in set(list(exp_fee) + list(fee_rec)):
        e = exp_fee.get(mo)
        a = fee_rec.get(mo, [0, 0])
        if e is None:
            cr.append(z3.BoolVal(False))
        else:
            cr.append(z3.And(Z(a[1]) == 1, Z(a[0]) == Z(e)))
    inv.append(("retainer revenue recognised once in its month", z3.And(cr) if cr else z3.BoolVal(True)))

    ctr = []
    for qe in set(list(exp_tu) + list(tu_rec)):
        e = exp_tu.get(qe)
        a = tu_rec.get(qe, [0, 0])
        if e is None:
            ctr.append(z3.BoolVal(False))
        else:
            ctr.append(z3.And(Z(a[1]) == 1, Z(a[0]) == Z(e[2])))
    inv.append(("true-up revenue recognised once in final quarter month", z3.And(ctr) if ctr else z3.BoolVal(True)))
    inv.append(("recognition lines valid, supported and not future", Z(bad_rec) == 0))

    return {"invariants": inv, "unknown": []}
