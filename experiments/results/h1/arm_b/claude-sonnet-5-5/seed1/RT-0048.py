import z3
import datetime
import calendar

TERM_START = (2026, 2)
TERM_END = (2027, 4)
FEE_BASE = 640000
FEE_RAISED = 665600            # 6,400 * 1.04 = 6,656 dollars, from 2027-02
INCLUDED_Q = 120               # 30 hours
CAP_OLD_Q = 60                 # 15 hours
CAP_NEW_Q = 120                # 30 hours, from 2026-12-01
CAP_NEW_FROM = (2026, 12)
RATE_OLD = 26000
RATE_NEW = 28500               # from 2027-01-01
RATE_NEW_FROM = datetime.date(2027, 1, 1)
QUARTERS = [((2026, 2), (2026, 4)), ((2026, 5), (2026, 7)), ((2026, 8), (2026, 10)),
            ((2026, 11), (2027, 1)), ((2027, 2), (2027, 4))]


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x, True
    return 0, False


def _months():
    out = []
    y, m = TERM_START
    while (y, m) <= TERM_END:
        out.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _mend(ym):
    return datetime.date(ym[0], ym[1], calendar.monthrange(ym[0], ym[1])[1])


def _key(ym):
    return "%04d-%02d" % ym


def _fee(ym):
    return FEE_RAISED if ym >= (2027, 2) else FEE_BASE


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    inv = []
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    months = _months()

    # ---- hours used per month (approved, billable timecards)
    used = {m: 0 for m in months}
    for tc in history.get("timecards") or []:
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q") or []
        if ws is None:
            continue
        for i, h in enumerate(hrs[:7]):
            hv, ok = _int(h)
            if not ok:
                continue
            day = ws + datetime.timedelta(days=i)
            if day > as_of:
                continue
            if (day.year, day.month) in used:
                used[(day.year, day.month)] += hv

    # ---- carry and overage per month
    carry = 0
    over = {}
    for m in months:
        avail = INCLUDED_Q + carry
        u = used[m]
        over[m] = max(0, u - avail)
        cap = CAP_NEW_Q if m >= CAP_NEW_FROM else CAP_OLD_Q
        carry = min(cap, max(0, avail - u))

    def due(ym):
        return _mend(ym) <= as_of

    qinfo = {}
    for qs, qe in QUARTERS:
        qend = _mend(qe)
        oh = sum(over[m] for m in months if qs <= m <= qe)
        rate = RATE_NEW if qend >= RATE_NEW_FROM else RATE_OLD
        qinfo[qend.isoformat()] = (qe, oh, rate, oh * rate // 4)

    # ---- scan billing
    bad_items = 0
    bad_dates = 0
    ret_cnt = {m: 0 for m in months}
    ret_amt = {m: 0 for m in months}
    tu_cnt = {k: 0 for k in qinfo}
    tu_amt = {k: 0 for k in qinfo}
    tu_mismatch = {k: 0 for k in qinfo}
    ids = []
    for ev in events:
        if not isinstance(ev, dict):
            bad_items += 1
            continue
        ids.append(ev.get("id"))
        edate = _d(ev.get("date"))
        if edate is None or edate > as_of:
            bad_dates += 1
        for it in ev.get("items") or []:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                bad_items += 1
                continue
            comp = it.get("component")
            amt, ok = _int(it.get("amount"))
            if not ok:
                bad_items += 1
                continue
            if comp == "retainer_fee":
                mk = it.get("month")
                found = None
                for m in months:
                    if _key(m) == mk:
                        found = m
                if found is None:
                    bad_items += 1
                    continue
                ret_cnt[found] += 1
                ret_amt[found] += amt
                if edate != _mend(found) or not due(found):
                    bad_dates += 1
            elif comp == "true_up":
                qk = it.get("quarter_end")
                if qk not in qinfo:
                    bad_items += 1
                    continue
                tu_cnt[qk] += 1
                tu_amt[qk] += amt
                h, ok1 = _int(it.get("hours_q"))
                r, ok2 = _int(it.get("rate"))
                qe, oh, rate, eam = qinfo[qk]
                if not (ok1 and ok2) or h != oh or r != rate or amt != h * r // 4:
                    tu_mismatch[qk] += 1
                if edate != _d(qk) or not due(qe):
                    bad_dates += 1
            else:
                bad_items += 1

    inv.append(("only retainer fee and true-up billed", z3.BoolVal(bad_items == 0)))
    inv.append(("billing dates on period end and not future", z3.BoolVal(bad_dates == 0)))
    inv.append(("unique billing event ids",
                z3.BoolVal(len(ids) == len(set(map(str, ids))))))

    ok_ret = []
    for m in months:
        exp_cnt = 1 if due(m) else 0
        ok_ret.append(z3.And(z3.IntVal(ret_cnt[m]) == exp_cnt,
                             z3.IntVal(ret_amt[m]) == (_fee(m) if due(m) else 0)))
    inv.append(("monthly retainer billed once at correct fee", z3.And(*ok_ret)))

    ok_tu = []
    for k, (qe, oh, rate, eam) in qinfo.items():
        if due(qe):
            ok_tu.append(z3.And(z3.IntVal(tu_cnt[k]) <= 1,
                                z3.IntVal(tu_amt[k]) == eam,
                                z3.IntVal(tu_mismatch[k]) == 0))
        else:
            ok_tu.append(z3.IntVal(tu_cnt[k]) == 0)
    inv.append(("quarterly overage billed correctly", z3.And(*ok_tu)))

    # ---- recognition
    by_id = {}
    for r in recs:
        if isinstance(r, dict):
            by_id[r.get("id")] = r
    rids = [r.get("id") for r in recs if isinstance(r, dict)]
    inv.append(("unique recognition ids", z3.BoolVal(len(rids) == len(set(map(str, rids))))))

    bad_rec = 0
    bad_rev = 0
    rret = {m: 0 for m in months}
    rtu = {k: 0 for k in qinfo}
    for r in recs:
        if not isinstance(r, dict):
            bad_rec += 1
            continue
        amt, ok = _int(r.get("amount"))
        src = r.get("source") or {}
        per = r.get("period")
        if not ok or not isinstance(src, dict):
            bad_rec += 1
            continue
        pd = None
        if isinstance(per, str) and len(per) == 7:
            pd = _d(per + "-01")
        if pd is None or (pd.year, pd.month) > (as_of.year, as_of.month):
            bad_rec += 1
            continue
        typ = src.get("type")
        if typ == "reversal":
            orig = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            oamt, ook = _int(orig.get("amount")) if orig else (0, False)
            if (orig is None or not ook or amt >= 0 or -amt > oamt
                    or not isinstance(reason, str) or not reason.strip()
                    or (orig.get("source") or {}).get("type") == "reversal"):
                bad_rev += 1
                continue
            src = orig.get("source") or {}
            typ = src.get("type")
        elif amt < 0:
            bad_rec += 1
            continue
        if typ == "retainer_fee":
            found = None
            for m in months:
                if _key(m) == src.get("month"):
                    found = m
            if found is None or (r["source"].get("type") != "reversal" and per != _key(found)):
                bad_rec += 1
                continue
            rret[found] += amt
        elif typ == "true_up":
            qk = src.get("quarter_end")
            if qk not in qinfo:
                bad_rec += 1
                continue
            qe = qinfo[qk][0]
            if r["source"].get("type") != "reversal" and per != _key(qe):
                bad_rec += 1
                continue
            rtu[qk] += amt
        else:
            bad_rec += 1
    inv.append(("only allowed recognition sources and periods", z3.BoolVal(bad_rec == 0)))
    inv.append(("reversals explicit and supported", z3.BoolVal(bad_rev == 0)))
    inv.append(("retainer revenue earned in its month",
                z3.And(*[z3.IntVal(rret[m]) == (_fee(m) if due(m) else 0) for m in months])))
    inv.append(("overage revenue earned in final month of quarter",
                z3.And(*[z3.IntVal(rtu[k]) == (qinfo[k][3] if due(qinfo[k][0]) else 0)
                         for k in qinfo])))
    return {"invariants": inv, "unknown": []}
