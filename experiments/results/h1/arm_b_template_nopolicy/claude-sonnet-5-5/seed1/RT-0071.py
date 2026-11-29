import z3
import datetime


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def check(history, ledger, action):
    FEE = 560000
    INCL_Q = 160  # 40 hours per month, in quarter-hours
    CO1_EFF = datetime.date(2026, 6, 1)
    RATE_OLD, RATE_NEW = 17500, 19000
    TERM_START = (2025, 12)
    TERM_END = (2026, 11)  # extended by Change Order 1 effective 2026-06-01
    QUARTERS = [
        ("2025-12", "2026-01", "2026-02", datetime.date(2025, 12, 1), datetime.date(2026, 2, 28)),
        ("2026-03", "2026-04", "2026-05", datetime.date(2026, 3, 1), datetime.date(2026, 5, 31)),
        ("2026-06", "2026-07", "2026-08", datetime.date(2026, 6, 1), datetime.date(2026, 8, 31)),
        ("2026-09", "2026-10", "2026-11", datetime.date(2026, 9, 1), datetime.date(2026, 11, 30)),
    ]

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or datetime.date(1900, 1, 1)
    asof_ym = (as_of.year, as_of.month)

    events = []
    for src in (ledger.get("billing_events") or [], post.get("billing_events") or []):
        for e in src:
            events.append(e)
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    items = []  # (event date string, item)
    for e in events:
        for it in (e.get("items") or []):
            items.append((e.get("date"), it))

    def mstr(y, m):
        return "%04d-%02d" % (y, m)

    # expected months
    months = []
    y, m = TERM_START
    while (y, m) <= TERM_END and (y, m) <= asof_ym:
        months.append(mstr(y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    mset = set(months)

    inv = []
    unknown = []

    # allowed categories
    bad = 0
    for dt, it in items:
        cat = it.get("category")
        comp = it.get("component")
        if cat == "Miscellaneous Adjustment" and comp in ("retainer_fee", "true_up"):
            continue
        bad += 1
    inv.append(("only retainer and true-up billing items", z3.IntVal(bad) == 0))

    allowed_src = ("retainer_fee", "true_up")
    badr = 0
    for r in recs:
        if (r.get("source") or {}).get("type") not in allowed_src:
            badr += 1
    inv.append(("only retainer and true-up recognition", z3.IntVal(badr) == 0))

    # no future-dated postings
    fut = 0
    for e in events:
        dd = _d(e.get("date"))
        if dd is None or dd > as_of:
            fut += 1
    for r in recs:
        p = str(r.get("period"))
        try:
            py, pm = int(p[:4]), int(p[5:7])
            if (py, pm) > asof_ym:
                fut += 1
        except Exception:
            fut += 1
    inv.append(("nothing dated after as_of", z3.IntVal(fut) == 0))

    # retainer billing
    rb = [(dt, it) for dt, it in items
          if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee"]
    stray = 0
    for dt, it in rb:
        mo = it.get("month")
        if mo not in mset or _i(it.get("amount")) != FEE or dt != str(mo) + "-01":
            stray += 1
    inv.append(("retainer invoices valid", z3.IntVal(stray) == 0))
    for mo in months:
        n = sum(1 for dt, it in rb if it.get("month") == mo)
        inv.append(("retainer invoiced once " + mo, z3.IntVal(n) == 1))

    # retainer recognition
    rr = [r for r in recs if (r.get("source") or {}).get("type") == "retainer_fee"]
    stray = 0
    for r in rr:
        mo = r["source"].get("month")
        if mo not in mset or r.get("period") != mo:
            stray += 1
    inv.append(("retainer recognition month valid", z3.IntVal(stray) == 0))
    for mo in months:
        tot = sum(_i(r.get("amount")) for r in rr if r["source"].get("month") == mo)
        n = sum(1 for r in rr if r["source"].get("month") == mo)
        inv.append(("retainer revenue " + mo, z3.And(z3.IntVal(tot) == z3.IntVal(FEE), z3.IntVal(n) == 1)))

    # hours used
    cards = {}
    for tc in (history.get("timecards") or []):
        cards[tc.get("id")] = tc

    def used(qs, qe):
        last = min(qe, as_of)
        tot = 0
        for tc in cards.values():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = _d(tc.get("week_start"))
            hq = tc.get("hours_q") or []
            if ws is None:
                continue
            for k in range(min(7, len(hq))):
                day = ws + datetime.timedelta(days=k)
                if qs <= day <= last:
                    tot += _i(hq[k])
        return tot

    tu = [(dt, it) for dt, it in items
          if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up"]
    tr = [r for r in recs if (r.get("source") or {}).get("type") == "true_up"]
    valid_qe = set()
    for q in QUARTERS:
        if q[4] <= as_of:
            valid_qe.add(q[4].isoformat())

    stray = 0
    for dt, it in tu:
        if it.get("quarter_end") not in valid_qe or dt != it.get("quarter_end"):
            stray += 1
    inv.append(("true-up invoices on valid quarter ends", z3.IntVal(stray) == 0))
    stray = 0
    for r in tr:
        qe = r["source"].get("quarter_end")
        if qe not in valid_qe or r.get("period") != str(qe)[:7]:
            stray += 1
    inv.append(("true-up recognition on valid quarter ends", z3.IntVal(stray) == 0))

    for q in QUARTERS:
        qs, qe = q[3], q[4]
        if qe > as_of:
            continue
        rate = RATE_NEW if qe >= CO1_EFF else RATE_OLD
        over = max(0, used(qs, qe) - INCL_Q * 3)
        exp_amt = over * rate // 4
        key = qe.isoformat()
        its = [it for dt, it in tu if it.get("quarter_end") == key]
        hrs = sum(_i(it.get("hours_q")) for it in its)
        amt = sum(_i(it.get("amount")) for it in its)
        badit = sum(1 for it in its
                    if _i(it.get("rate")) != rate
                    or _i(it.get("amount")) * 4 != _i(it.get("hours_q")) * rate)
        inv.append(("true-up hours " + key, z3.IntVal(hrs) == z3.IntVal(over)))
        inv.append(("true-up amount " + key, z3.IntVal(amt) == z3.IntVal(exp_amt)))
        inv.append(("true-up rate " + key, z3.IntVal(badit) == 0))
        rl = [r for r in tr if r["source"].get("quarter_end") == key]
        ramt = sum(_i(r.get("amount")) for r in rl)
        inv.append(("true-up revenue " + key, z3.IntVal(ramt) == z3.IntVal(exp_amt)))
        if over > 0:
            inv.append(("true-up revenue single line " + key, z3.IntVal(len(rl)) == 1))
        else:
            inv.append(("no true-up revenue lines " + key, z3.IntVal(len(rl)) == 0))

    return {"invariants": inv, "unknown": unknown}
