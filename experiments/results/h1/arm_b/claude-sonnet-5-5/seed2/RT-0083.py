import z3
import datetime
import calendar

TERM_START = (2025, 11)
N_MONTHS = 18  # Nov 2025 .. Apr 2027
FEE = 410000
INCLUDED_Q = 80
CARRY_CAP_Q = 40
OVER_RATE = 21500


def _iv(x):
    try:
        return int(x)
    except Exception:
        return 0


def _mk(i):
    y = TERM_START[0] + (TERM_START[1] - 1 + i) // 12
    m = (TERM_START[1] - 1 + i) % 12 + 1
    return y, m


def _ms(i):
    y, m = _mk(i)
    return "%04d-%02d" % (y, m)


def _first(i):
    y, m = _mk(i)
    return "%04d-%02d-01" % (y, m)


def _last(i):
    y, m = _mk(i)
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    as_of_d = _d(as_of)
    if as_of_d is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    months = [_ms(i) for i in range(N_MONTHS)]
    midx = {m: i for i, m in enumerate(months)}
    rmonths = [i for i in range(N_MONTHS) if _first(i) <= as_of]
    qends = {}
    for q in range(N_MONTHS // 3):
        e = _last(3 * q + 2)
        if e <= as_of:
            qends[e] = q

    # hours used per month
    used = [0] * N_MONTHS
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
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            day = ws + datetime.timedelta(days=i)
            if day > as_of_d:
                continue
            k = "%04d-%02d" % (day.year, day.month)
            if k in midx:
                used[midx[k]] += _iv(h)
    over = [0] * N_MONTHS
    carry = 0
    for i in range(N_MONTHS):
        if _first(i) > as_of:
            break
        avail = INCLUDED_Q + carry
        u = used[i]
        over[i] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    exp_q = {}
    for e, q in qends.items():
        exp_q[e] = sum(over[3 * q:3 * q + 3])

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    inv = []
    T = z3.BoolVal(True)

    # billing
    bad = 0
    ret_cnt = {i: 0 for i in rmonths}
    ret_ok = []
    tu_cnt = {e: 0 for e in qends}
    tu_ok = []
    ids = []
    for ev in events:
        ids.append(ev.get("id"))
        edate = str(ev.get("date", ""))
        if edate > as_of:
            bad += 1
        for it in ev.get("items", []) or []:
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment":
                bad += 1
                continue
            if comp == "retainer_fee":
                m = it.get("month")
                if m in midx and midx[m] in ret_cnt:
                    i = midx[m]
                    ret_cnt[i] += 1
                    ret_ok.append(z3.And(z3.IntVal(_iv(it.get("amount"))) == FEE,
                                         z3.BoolVal(edate == _first(i))))
                else:
                    bad += 1
            elif comp == "true_up":
                e = it.get("quarter_end")
                if e in tu_cnt:
                    tu_cnt[e] += 1
                    h = _iv(it.get("hours_q"))
                    r = _iv(it.get("rate"))
                    a = _iv(it.get("amount"))
                    tu_ok.append(z3.And(z3.IntVal(h) == exp_q[e],
                                        z3.IntVal(r) == OVER_RATE,
                                        z3.IntVal(a) == exp_q[e] * OVER_RATE // 4,
                                        z3.IntVal(a * 4) == h * r,
                                        z3.BoolVal(edate == e)))
                else:
                    bad += 1
            else:
                bad += 1
    inv.append(("only retainer and true-up billing in term, not future", z3.IntVal(bad) == 0))
    inv.append(("unique billing event ids", z3.BoolVal(len(ids) == len(set(ids)))))
    inv.append(("retainer billed exactly once per month",
                z3.And([z3.IntVal(c) == 1 for c in ret_cnt.values()] or [T])))
    inv.append(("retainer amount and date", z3.And(ret_ok or [T])))
    inv.append(("true-up billed once when overage exists",
                z3.And([z3.IntVal(tu_cnt[e]) == (1 if exp_q[e] > 0 else 0) for e in qends] or [T])))
    inv.append(("true-up hours rate amount", z3.And(tu_ok or [T])))

    # recognition
    rid = {}
    rbad = 0
    net_ret = {i: 0 for i in rmonths}
    net_tu = {e: 0 for e in qends}
    ids2 = []
    rev_total = {}
    for r in recs:
        ids2.append(r.get("id"))
        if r.get("id") not in rid:
            rid[r.get("id")] = r
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _iv(r.get("amount"))
        per = str(r.get("period", ""))
        if per > as_of[:7]:
            rbad += 1
        if t == "reversal":
            tgt = rid.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or amt >= 0 or not reason or not str(reason).strip():
                rbad += 1
                continue
            k = src.get("reverses")
            rev_total[k] = rev_total.get(k, 0) + (-amt)
            tsrc = tgt.get("source") or {}
            tt = tsrc.get("type")
            if tt == "retainer_fee" and tsrc.get("month") in midx and midx[tsrc.get("month")] in net_ret:
                net_ret[midx[tsrc.get("month")]] += amt
            elif tt == "true_up" and tsrc.get("quarter_end") in net_tu:
                net_tu[tsrc.get("quarter_end")] += amt
            else:
                rbad += 1
        elif t == "retainer_fee":
            m = src.get("month")
            if m in midx and midx[m] in net_ret and per == m:
                net_ret[midx[m]] += amt
            else:
                rbad += 1
        elif t == "true_up":
            e = src.get("quarter_end")
            if e in net_tu and per == str(e)[:7]:
                net_tu[e] += amt
            else:
                rbad += 1
        else:
            rbad += 1
    for k, v in rev_total.items():
        if v > _iv((rid.get(k) or {}).get("amount")):
            rbad += 1
    inv.append(("recognition lines valid and supported", z3.IntVal(rbad) == 0))
    inv.append(("unique recognition ids", z3.BoolVal(len(ids2) == len(set(ids2)))))
    inv.append(("retainer revenue earned in its month",
                z3.And([z3.IntVal(net_ret[i]) == FEE for i in rmonths] or [T])))
    inv.append(("true-up revenue equals overage in final month",
                z3.And([z3.IntVal(net_tu[e]) == exp_q[e] * OVER_RATE // 4 for e in qends] or [T])))

    return {"invariants": inv, "unknown": []}
