import z3
import datetime
import calendar

TERM_START = (2025, 10)
N_MONTHS = 24
BASE_FEE = 600000
FEE_FROM_Y2 = 624000          # 6,000 * 1.04 = 6,240.00
Y2_PERIOD = "2026-10"
INCLUDED_Q = 120              # 30 hours
CAP_OLD_Q = 120               # 30 hours
CAP_NEW_Q = 240               # 60 hours, from 2026-02
CAP_NEW_PERIOD = "2026-02"
RATE_OLD = 23000
RATE_NEW = 25000
RATE_NEW_FROM = "2026-10"
TERM_START_DATE = datetime.date(2025, 10, 1)
TERM_END_DATE = datetime.date(2027, 9, 30)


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


def _per(y, m):
    return "%04d-%02d" % (y, m)


def _mend(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _pd(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(v, d=-10**12):
    return v if isinstance(v, int) and not isinstance(v, bool) else d


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action.get("as_of")) or datetime.date(1900, 1, 1)
    months = _months()
    pers = [_per(y, m) for y, m in months]
    mend = {_per(y, m): _mend(y, m) for y, m in months}

    def fee(p):
        return FEE_FROM_Y2 if p >= Y2_PERIOD else BASE_FEE

    # ---------- hours used per month ----------
    tcs = {}
    for i, tc in enumerate(history.get("timecards") or []):
        tcs[tc.get("id", "x%d" % i)] = tc
    used = {p: 0 for p in pers}
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pd(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(tc.get("hours_q") or []):
            d = ws + datetime.timedelta(days=i)
            if d <= as_of and TERM_START_DATE <= d <= TERM_END_DATE:
                used[_per(d.year, d.month)] += _int(h, 0)

    # ---------- carry-forward and overage ----------
    carry = 0
    over = {}
    for p in pers:
        if mend[p] > as_of:
            break
        cap = CAP_NEW_Q if p >= CAP_NEW_PERIOD else CAP_OLD_Q
        avail = INCLUDED_Q + carry
        over[p] = max(0, used[p] - avail)
        carry = min(cap, max(0, avail - used[p]))

    quarters = []
    for k in range(8):
        qm = pers[3 * k:3 * k + 3]
        qend = mend[qm[2]]
        ended = qend <= as_of
        ov = sum(over.get(p, 0) for p in qm) if ended else 0
        rate = RATE_NEW if qm[2] >= RATE_NEW_FROM else RATE_OLD
        quarters.append((qm, qend, ended, ov, rate))

    # ---------- billing ----------
    items = []
    for be in (ledger.get("billing_events") or []) + (post.get("billing_events") or []):
        for it in be.get("items") or []:
            items.append((be.get("date"), it))

    bad_items = 0
    rf = {p: [] for p in pers}
    tu = {q[1].isoformat(): [] for q in quarters}
    for d, it in items:
        if it.get("category") != "Miscellaneous Adjustment":
            bad_items += 1
            continue
        c = it.get("component")
        if c == "retainer_fee" and it.get("month") in rf:
            rf[it["month"]].append((d, it))
        elif c == "true_up" and it.get("quarter_end") in tu:
            tu[it["quarter_end"]].append((d, it))
        else:
            bad_items += 1

    inv = []
    inv.append(("only retainer fee and true-up billing items on valid periods",
                z3.IntVal(bad_items) == 0))

    cons = []
    for p in pers:
        exp_n = 1 if mend[p] <= as_of else 0
        lst = rf[p]
        cons.append(z3.IntVal(len(lst)) == exp_n)
        cons.append(z3.Sum([z3.IntVal(_int(i.get("amount"))) for _, i in lst] + [z3.IntVal(0)])
                    == z3.IntVal(fee(p) * exp_n))
        for d, _ in lst:
            cons.append(z3.BoolVal(d == mend[p].isoformat()))
    inv.append(("monthly retainer fee billed once, correct amount, on month end",
                z3.And(cons) if cons else z3.BoolVal(True)))

    cons = []
    for qm, qend, ended, ov, rate in quarters:
        lst = tu[qend.isoformat()]
        exp_n = 1 if (ended and ov > 0) else 0
        cons.append(z3.IntVal(len(lst)) == exp_n)
        for d, i in lst:
            cons.append(z3.IntVal(_int(i.get("hours_q"))) == ov)
            cons.append(z3.IntVal(_int(i.get("rate"))) == rate)
            cons.append(z3.IntVal(_int(i.get("amount"))) == (ov * rate) // 4)
            cons.append(z3.BoolVal(d == qend.isoformat()))
    inv.append(("quarterly true-up billed correctly (hours, rate, amount, date)",
                z3.And(cons) if cons else z3.BoolVal(True)))

    # ---------- recognition ----------
    lines = (ledger.get("recognition") or []) + (post.get("recognition") or [])
    byid = {}
    for l in lines:
        if l.get("id") is not None:
            byid[l["id"]] = l
    bad_rec = 0
    bad_rev = 0
    net = {}
    qlast = {q[1].isoformat(): q[0][2] for q in quarters}
    for l in lines:
        src = l.get("source") or {}
        t = src.get("type")
        amt = _int(l.get("amount"), 0)
        per = l.get("period")
        key = None
        if t == "reversal":
            tgt = byid.get(src.get("reverses"))
            r = src.get("reason")
            ok = (tgt is not None and amt < 0 and isinstance(r, str) and r.strip() != ""
                  and (tgt.get("source") or {}).get("type") in ("retainer_fee", "true_up")
                  and amt >= -_int(tgt.get("amount"), 0)
                  and isinstance(per, str) and per <= _per(as_of.year, as_of.month))
            if not ok:
                bad_rev += 1
                continue
            ts = tgt["source"]
            key = ("rf", ts.get("month")) if ts.get("type") == "retainer_fee" else ("tu", ts.get("quarter_end"))
        elif t == "retainer_fee":
            if src.get("month") not in rf or per != src.get("month") or amt < 0:
                bad_rec += 1
                continue
            key = ("rf", src["month"])
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in qlast or per != qlast[qe] or amt < 0:
                bad_rec += 1
                continue
            key = ("tu", qe)
        else:
            bad_rec += 1
            continue
        net.setdefault(key, []).append(amt)

    inv.append(("recognition lines are only valid retainer/true-up lines in the right period",
                z3.IntVal(bad_rec) == 0))
    inv.append(("reversals are explicit, supported and not excessive",
                z3.IntVal(bad_rev) == 0))

    cons = []
    for p in pers:
        exp = fee(p) if mend[p] <= as_of else 0
        cons.append(z3.Sum([z3.IntVal(a) for a in net.get(("rf", p), [])] + [z3.IntVal(0)])
                    == z3.IntVal(exp))
    inv.append(("retainer fee revenue recognised once in its month", z3.And(cons)))

    cons = []
    for qm, qend, ended, ov, rate in quarters:
        exp = (ov * rate) // 4 if ended else 0
        cons.append(z3.Sum([z3.IntVal(a) for a in net.get(("tu", qend.isoformat()), [])] + [z3.IntVal(0)])
                    == z3.IntVal(exp))
    inv.append(("true-up revenue recognised in final month of quarter at correct amount",
                z3.And(cons)))

    return {"invariants": inv, "unknown": []}
