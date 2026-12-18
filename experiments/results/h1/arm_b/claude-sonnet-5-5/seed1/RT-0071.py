import z3
import datetime
import calendar

MONTHLY_FEE = 560000
INCLUDED_Q_PER_MONTH = 160          # 40 hours
TERM_START = datetime.date(2025, 12, 1)
ORIG_TERM_END = datetime.date(2026, 8, 31)
CO1_EFFECTIVE = datetime.date(2026, 6, 1)
EXT_TERM_END = datetime.date(2026, 11, 30)
RATE_ORIG = 17500
RATE_CO1 = 19000
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _eq(a, b):
    if not _isint(a) or not _isint(b):
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _months(upto):
    res = []
    y, m = 2025, 12
    while True:
        first = datetime.date(y, m, 1)
        if first > EXT_TERM_END:
            break
        res.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return res


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or datetime.date(2025, 12, 1)
    term_end = EXT_TERM_END if as_of >= CO1_EFFECTIVE else ORIG_TERM_END

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    items = []  # (event_date_str, item)
    bad_item = False
    for e in events:
        if not isinstance(e, dict):
            bad_item = True
            continue
        for it in (e.get("items") or []):
            if not isinstance(it, dict):
                bad_item = True
                continue
            items.append((str(e.get("date")), it))
            if it.get("category") != "Miscellaneous Adjustment" or it.get("component") not in ALLOWED_COMPONENTS:
                bad_item = True
    rec_src = []
    bad_rec = False
    for r in recs:
        if not isinstance(r, dict):
            bad_rec = True
            continue
        s = r.get("source")
        if not isinstance(s, dict) or s.get("type") not in ("retainer_fee", "true_up"):
            bad_rec = True
            continue
        rec_src.append(r)

    # months and quarters
    months = []
    for (y, m) in _months(as_of):
        first = datetime.date(y, m, 1)
        if first <= as_of and first <= term_end:
            months.append((y, m))
    all_m = _months(as_of)
    quarters = []
    for k in range(0, len(all_m), 3):
        grp = all_m[k:k + 3]
        s = datetime.date(grp[0][0], grp[0][1], 1)
        ly, lm = grp[-1]
        e = datetime.date(ly, lm, calendar.monthrange(ly, lm)[1])
        quarters.append((s, e, len(grp)))

    # hours used per quarter
    assign_ok = {}
    for tc in (history.get("timecards") or []):
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q") or []
        if ws is None:
            continue
        for i, h in enumerate(hrs):
            if not _isint(h):
                continue
            day = ws + datetime.timedelta(days=i)
            if day > as_of:
                continue
            for qi, (qs, qe, n) in enumerate(quarters):
                if qs <= day <= qe:
                    assign_ok[qi] = assign_ok.get(qi, 0) + h

    inv = []

    inv.append(("only retainer fee and true-up billing allowed", z3.BoolVal(not bad_item)))
    inv.append(("only retainer fee and true-up recognition allowed", z3.BoolVal(not bad_rec)))

    ids = [str(e.get("id")) for e in events if isinstance(e, dict)]
    rids = [str(r.get("id")) for r in recs if isinstance(r, dict)]
    inv.append(("unique ids", z3.BoolVal(len(set(ids)) == len(ids) and len(set(rids)) == len(rids))))

    # retainer billing
    ret_items = [(d, it) for d, it in items if it.get("component") == "retainer_fee"]
    exp_keys = ["%04d-%02d" % ym for ym in months]
    conds = [z3.BoolVal(all(str(it.get("month")) in exp_keys for _, it in ret_items))]
    for (y, m) in months:
        key = "%04d-%02d" % (y, m)
        mt = [(d, it) for d, it in ret_items if str(it.get("month")) == key]
        conds.append(_eq(len(mt), 1))
        for d, it in mt:
            conds.append(_eq(it.get("amount"), MONTHLY_FEE))
            conds.append(z3.BoolVal(d == key + "-01"))
    inv.append(("retainer fee billed once per month at 5600 on first day", z3.And(*conds)))

    # retainer recognition
    ret_rec = [r for r in rec_src if r["source"].get("type") == "retainer_fee"]
    conds = [z3.BoolVal(all(str(r["source"].get("month")) in exp_keys for r in ret_rec))]
    for key in exp_keys:
        mt = [r for r in ret_rec if str(r["source"].get("month")) == key]
        conds.append(_eq(len(mt), 1))
        for r in mt:
            conds.append(_eq(r.get("amount"), MONTHLY_FEE))
            conds.append(z3.BoolVal(str(r.get("period")) == key))
    inv.append(("retainer revenue recognised once in its month", z3.And(*conds)))

    # true-up
    tu_items = [(d, it) for d, it in items if it.get("component") == "true_up"]
    tu_rec = [r for r in rec_src if r["source"].get("type") == "true_up"]
    exp_q = {}
    for qi, (qs, qe, n) in enumerate(quarters):
        if qe <= as_of and qe <= EXT_TERM_END:
            used = assign_ok.get(qi, 0)
            ov = max(0, used - INCLUDED_Q_PER_MONTH * n)
            rate = RATE_CO1 if qe >= CO1_EFFECTIVE else RATE_ORIG
            exp_q[qe.isoformat()] = (ov, rate)
    conds_b = [z3.BoolVal(all(str(it.get("quarter_end")) in exp_q for _, it in tu_items))]
    conds_r = [z3.BoolVal(all(str(r["source"].get("quarter_end")) in exp_q for r in tu_rec))]
    for qe, (ov, rate) in exp_q.items():
        amt = ov * rate // 4
        mt = [(d, it) for d, it in tu_items if str(it.get("quarter_end")) == qe]
        conds_b.append(_eq(len(mt), 1 if ov > 0 else 0))
        for d, it in mt:
            conds_b.append(_eq(it.get("hours_q"), ov))
            conds_b.append(_eq(it.get("rate"), rate))
            conds_b.append(_eq(it.get("amount"), amt))
            conds_b.append(z3.BoolVal(d == qe))
        rt = [r for r in tu_rec if str(r["source"].get("quarter_end")) == qe]
        conds_r.append(_eq(len(rt), 1 if ov > 0 else 0))
        for r in rt:
            conds_r.append(_eq(r.get("amount"), amt))
            conds_r.append(z3.BoolVal(str(r.get("period")) == qe[:7]))
    inv.append(("quarterly overage billed correctly (hours, rate, date)", z3.And(*conds_b)))
    inv.append(("overage revenue recognised in final month of quarter", z3.And(*conds_r)))

    return {"invariants": inv, "unknown": []}
