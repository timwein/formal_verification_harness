import z3
import datetime


FEE = 560000
INCLUDED_Q = 480  # 120 hours per 3-month quarter, in quarter-hours
TERM_START = (2025, 12)
QUARTERS = [
    ("2026-02-28", "2025-12-01", ["2025-12", "2025-01-x"]),
]
# (quarter start date, quarter end date, final month)
QTRS = [
    ("2025-12-01", "2026-02-28", "2026-02"),
    ("2026-03-01", "2026-05-31", "2026-05"),
    ("2026-06-01", "2026-08-31", "2026-08"),
    ("2026-09-01", "2026-11-30", "2026-11"),
]
CO1_EFFECTIVE = "2026-06-01"
LAST_MONTH = "2026-11"


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(qend):
    return 19000 if qend >= CO1_EFFECTIVE else 17500


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = action.get("as_of") if isinstance(action.get("as_of"), str) else ""
    asd = _d(as_of)
    inv = []
    unknown = []
    if asd is None:
        inv.append(("valid as_of date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}

    as_m = as_of[:7]
    months = []
    y, m = TERM_START
    while True:
        s = "%04d-%02d" % (y, m)
        if s > as_m or s > LAST_MONTH:
            break
        months.append(s)
        m += 1
        if m > 12:
            m = 1
            y += 1

    def lst(d, k):
        v = d.get(k)
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    events = lst(ledger, "billing_events") + lst(post, "billing_events")
    recs = lst(ledger, "recognition") + lst(post, "recognition")

    retainer = []   # (month, amount, event date)
    trueups = []    # (qend, hours, rate, amount, event date)
    other_items = 0
    for ev in events:
        items = ev.get("items")
        items = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
        for it in items:
            comp = it.get("component")
            if it.get("category") == "Miscellaneous Adjustment" and comp == "retainer_fee":
                retainer.append((it.get("month"), it.get("amount"), ev.get("date")))
            elif it.get("category") == "Miscellaneous Adjustment" and comp == "true_up":
                trueups.append((it.get("quarter_end"), it.get("hours_q"), it.get("rate"),
                                it.get("amount"), ev.get("date")))
            else:
                other_items += 1

    inv.append(("only retainer and true-up billing items", z3.IntVal(other_items) == 0))

    # retainer billing
    for mo in months:
        first = mo + "-01"
        tot = [r for r in retainer if r[0] == mo]
        good = [r for r in tot if r[1] == FEE and r[2] == first]
        inv.append(("retainer fee billed once, correct amount and date " + mo,
                    z3.And(z3.IntVal(len(tot)) == 1, z3.IntVal(len(good)) == 1)))
    inv.append(("no retainer fee billed outside elapsed term months",
                z3.IntVal(len([r for r in retainer if r[0] not in months])) == 0))

    # hours used per quarter
    cards = []
    for tc in lst(history, "timecards"):
        if tc.get("status") == "Approved" and tc.get("billable") is True:
            ws = _d(tc.get("week_start")) if isinstance(tc.get("week_start"), str) else None
            hq = tc.get("hours_q")
            if ws is not None and isinstance(hq, list):
                cards.append((ws, hq))

    def used(qs, qe):
        a, b = _d(qs), _d(qe)
        tot = 0
        for ws, hq in cards:
            for i in range(min(7, len(hq))):
                h = _int(hq[i])
                if h is None:
                    continue
                d = ws + datetime.timedelta(days=i)
                if a <= d <= b:
                    tot += h
        return tot

    exp_true_count = 0
    exp_true_rec = 0
    done_q = []
    for qs, qe, fm in QTRS:
        if qe > as_of:
            continue
        done_q.append(qe)
        over = max(0, used(qs, qe) - INCLUDED_Q)
        rate = _rate(qe)
        amt = over * rate // 4
        mine = [t for t in trueups if t[0] == qe]
        good = [t for t in mine if t[1] == over and t[2] == rate and t[3] == amt and t[4] == qe]
        if over > 0:
            exp_true_count += 1
            exp_true_rec += 1
            inv.append(("true-up billed once with correct hours, rate, amount, date " + qe,
                        z3.And(z3.IntVal(len(mine)) == 1, z3.IntVal(len(good)) == 1)))
        else:
            inv.append(("no true-up billed when no overage " + qe, z3.IntVal(len(mine)) == 0))
    inv.append(("no true-up billed for other quarters",
                z3.IntVal(len([t for t in trueups if t[0] not in done_q])) == 0))

    # recognition
    rr = [r for r in recs if (r.get("source") or {}).get("type") == "retainer_fee"
          ] if True else []
    tu = [r for r in recs if isinstance(r.get("source"), dict) and r["source"].get("type") == "true_up"]
    rr = [r for r in recs if isinstance(r.get("source"), dict) and r["source"].get("type") == "retainer_fee"]
    oth = [r for r in recs if not (isinstance(r.get("source"), dict)
                                   and r["source"].get("type") in ("retainer_fee", "true_up"))]
    inv.append(("only retainer and true-up recognition", z3.IntVal(len(oth)) == 0))
    for mo in months:
        mine = [r for r in rr if r["source"].get("month") == mo]
        good = [r for r in mine if r.get("period") == mo and r.get("amount") == FEE]
        inv.append(("retainer revenue recognised once in its month " + mo,
                    z3.And(z3.IntVal(len(mine)) == 1, z3.IntVal(len(good)) == 1)))
    inv.append(("no retainer revenue for other months",
                z3.IntVal(len([r for r in rr if r["source"].get("month") not in months])) == 0))
    for qs, qe, fm in QTRS:
        if qe > as_of:
            continue
        over = max(0, used(qs, qe) - INCLUDED_Q)
        amt = over * _rate(qe) // 4
        mine = [r for r in tu if r["source"].get("quarter_end") == qe]
        good = [r for r in mine if r.get("period") == fm and r.get("amount") == amt]
        exp = 1 if over > 0 else 0
        inv.append(("true-up revenue recognised in final month, correct amount " + qe,
                    z3.And(z3.IntVal(len(mine)) == exp, z3.IntVal(len(good)) == exp)))
    inv.append(("no true-up revenue for other quarters",
                z3.IntVal(len([r for r in tu if r["source"].get("quarter_end") not in done_q])) == 0))

    return {"invariants": inv, "unknown": unknown}
