import z3
import datetime as _dt

FEE = 460000
RATE = 26500
MONTH_Q = 80  # 20 hours in quarter-hours
TERM_START = _dt.date(2025, 8, 1)
TERM_END = _dt.date(2026, 2, 28)
MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
QUARTERS = [(_dt.date(2025, 8, 1), _dt.date(2025, 10, 31), 3),
            (_dt.date(2025, 11, 1), _dt.date(2026, 1, 31), 3),
            (_dt.date(2026, 2, 1), _dt.date(2026, 2, 28), 1)]


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _i(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or _dt.date(1900, 1, 1)
    as_m = as_of.year * 12 + as_of.month

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    lines = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # ---- billing scan
    bad_items = 0
    bad_dates = 0
    ret_cnt = {m: 0 for m in MONTHS}
    ret_amt = {m: 0 for m in MONTHS}
    tu_cnt = {q[1]: 0 for q in QUARTERS}
    tu_items = {q[1]: [] for q in QUARTERS}
    for ev in events:
        ed = _d((ev or {}).get("date"))
        if ed is None or ed > as_of:
            bad_dates += 1
        for it in (ev or {}).get("items") or []:
            it = it or {}
            if it.get("category") != "Miscellaneous Adjustment":
                bad_items += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in ret_cnt:
                    bad_items += 1
                    continue
                ret_cnt[m] += 1
                a = _i(it.get("amount"))
                ret_amt[m] += a if a is not None else -10**12
                if ed is None or ed != _d(m + "-01"):
                    bad_dates += 1
            elif comp == "true_up":
                qe = _d(it.get("quarter_end"))
                if qe in tu_cnt:
                    tu_cnt[qe] += 1
                    tu_items[qe].append(it)
                else:
                    bad_items += 1
            else:
                bad_items += 1

    # ---- hours used
    used_days = {}
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q") or []
        if ws is None:
            continue
        for k, h in enumerate(hrs):
            if _i(h) is None:
                continue
            used_days[(tc.get("id"), ws + _dt.timedelta(days=k))] = h
    # overage chain
    expected_tu = {}
    bal = 0
    for qs, qe, nm in QUARTERS:
        if qe > as_of:
            expected_tu[qe] = 0
            continue
        used = sum(h for (_, d), h in used_days.items() if qs <= d <= qe and d <= as_of)
        avail = MONTH_Q * nm + bal
        over = max(0, used - avail)
        expected_tu[qe] = over
        bal = min(MONTH_Q, max(0, avail - used))

    inv = []
    inv.append(("allowed billing items only", z3.IntVal(bad_items) == 0))
    inv.append(("billing dates valid", z3.IntVal(bad_dates) == 0))

    for m in MONTHS:
        ms = _d(m + "-01")
        due = 1 if ms <= as_of else 0
        inv.append(("retainer invoiced once " + m, z3.IntVal(ret_cnt[m]) == due))
        inv.append(("retainer amount " + m, z3.IntVal(ret_amt[m]) == FEE * due))

    for qs, qe, nm in QUARTERS:
        over = expected_tu[qe]
        n = tu_cnt[qe]
        ok_cnt = z3.IntVal(n) == (1 if over > 0 else 0)
        inv.append(("true-up count " + str(qe), ok_cnt))
        bad = 0
        for it in tu_items[qe]:
            h = _i(it.get("hours_q"))
            r = _i(it.get("rate"))
            a = _i(it.get("amount"))
            if h is None or r is None or a is None or h != over or r != RATE or a * 4 != h * r:
                bad += 1
        inv.append(("true-up hours/rate/amount " + str(qe), z3.IntVal(bad) == 0))

    # ---- recognition
    byid = {}
    dup = 0
    for ln in lines:
        i = (ln or {}).get("id")
        if i in byid:
            dup += 1
        byid[i] = ln or {}
    bad_rec = 0
    ret_net = {m: 0 for m in MONTHS}
    tu_net = {q[1]: 0 for q in QUARTERS}
    for ln in lines:
        ln = ln or {}
        src = ln.get("source") or {}
        t = src.get("type")
        a = _i(ln.get("amount"))
        pd = ln.get("period")
        pds = _d(str(pd) + "-01") if isinstance(pd, str) and len(pd) == 7 else None
        if a is None or pds is None or pds.year * 12 + pds.month > as_m:
            bad_rec += 1
            continue
        if t == "reversal":
            tgt = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if (tgt is None or not reason or a >= 0
                    or (tgt.get("source") or {}).get("type") not in ("retainer_fee", "true_up")):
                bad_rec += 1
                continue
            ts = tgt.get("source") or {}
            if ts.get("type") == "retainer_fee" and ts.get("month") in ret_net:
                ret_net[ts["month"]] += a
            elif ts.get("type") == "true_up" and _d(ts.get("quarter_end")) in tu_net:
                tu_net[_d(ts.get("quarter_end"))] += a
            else:
                bad_rec += 1
        elif t == "retainer_fee":
            m = src.get("month")
            if m not in ret_net or pd != m:
                bad_rec += 1
                continue
            ret_net[m] += a
        elif t == "true_up":
            qe = _d(src.get("quarter_end"))
            if qe not in tu_net or pd != qe.strftime("%Y-%m"):
                bad_rec += 1
                continue
            tu_net[qe] += a
        else:
            bad_rec += 1
    inv.append(("recognition lines valid", z3.IntVal(bad_rec) == 0))
    inv.append(("no duplicate line ids", z3.IntVal(dup) == 0))
    for m in MONTHS:
        ms = _d(m + "-01")
        due = FEE if ms <= as_of else 0
        inv.append(("retainer revenue " + m, z3.IntVal(ret_net[m]) == due))
    for qs, qe, nm in QUARTERS:
        want = expected_tu[qe] * RATE // 4
        inv.append(("true-up revenue " + str(qe), z3.IntVal(tu_net[qe]) == want))

    return {"invariants": inv, "unknown": []}
