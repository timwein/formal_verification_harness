import z3
import datetime

MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
QUARTERS = [(["2026-04", "2026-05", "2026-06"], "2026-06-30"),
            (["2026-07", "2026-08", "2026-09"], "2026-09-30")]
FEE = 700000
INCL_Q = 160
CAP_Q = 160
RATE = 17500


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _eq(v, c):
    if _isint(v):
        return z3.IntVal(v) == z3.IntVal(c)
    return z3.BoolVal(False)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = action.get("as_of") or ""
    ad = _d(as_of)
    if ad is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    aom = as_of[:7]

    # ---- hours used per month
    used = {m: 0 for m in MONTHS}
    for tc in history.get("timecards", []) or []:
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs):
            if not _isint(h):
                continue
            day = ws + datetime.timedelta(days=i)
            if day > ad:
                continue
            k = day.isoformat()[:7]
            if k in used:
                used[k] += h
    carry = 0
    overage = {}
    for m in MONTHS:
        avail = INCL_Q + carry
        u = used[m]
        overage[m] = max(0, u - avail)
        carry = min(CAP_Q, max(0, avail - u))
    due_months = [m for m in MONTHS if m <= aom]
    q_ov = {}
    for ms, qe in QUARTERS:
        if qe <= as_of:
            q_ov[qe] = sum(overage[m] for m in ms)

    # ---- billing items
    items = []
    for be in (ledger.get("billing_events") or []) + (post.get("billing_events") or []):
        for it in be.get("items") or []:
            items.append((be.get("date"), it))

    def comp(it):
        if it.get("category") == "Miscellaneous Adjustment":
            return it.get("component")
        return None

    inv = []
    other = [1 for d, it in items if comp(it) not in ("retainer_fee", "true_up")]
    inv.append(("only retainer and true-up billing items",
                z3.IntVal(len(other)) == 0))

    ret = [(d, it) for d, it in items if comp(it) == "retainer_fee"]
    bad = [1 for d, it in ret if it.get("month") not in due_months]
    inv.append(("retainer billed only for elapsed term months", z3.IntVal(len(bad)) == 0))
    for m in due_months:
        ms_ = [(d, it) for d, it in ret if it.get("month") == m]
        conds = [z3.IntVal(len(ms_)) == 1]
        for d, it in ms_:
            conds.append(_eq(it.get("amount"), FEE))
            conds.append(z3.BoolVal(d == m + "-01"))
        inv.append(("retainer invoice " + m, z3.And(*conds)))

    tu = [(d, it) for d, it in items if comp(it) == "true_up"]
    bad = [1 for d, it in tu if it.get("quarter_end") not in q_ov]
    inv.append(("true-up billed only for completed quarters", z3.IntVal(len(bad)) == 0))
    for qe, ov in q_ov.items():
        ms_ = [(d, it) for d, it in tu if it.get("quarter_end") == qe]
        conds = [z3.IntVal(len(ms_)) == (1 if ov > 0 else 0)]
        for d, it in ms_:
            conds.append(_eq(it.get("hours_q"), ov))
            conds.append(_eq(it.get("rate"), RATE))
            conds.append(_eq(it.get("amount"), ov * RATE // 4))
            conds.append(z3.BoolVal(d == qe))
        inv.append(("true-up " + qe, z3.And(*conds)))

    # ---- recognition
    lines = (ledger.get("recognition") or []) + (post.get("recognition") or [])
    byid = {}
    for l in lines:
        if l.get("id") is not None:
            byid[l.get("id")] = l
    net = {}
    badcount = 0
    revbad = 0
    for l in lines:
        src = l.get("source") or {}
        t = src.get("type")
        amt = l.get("amount")
        if not _isint(amt):
            badcount += 1
            continue
        if t == "retainer_fee":
            key = ("r", src.get("month"))
            if l.get("period") != src.get("month"):
                badcount += 1
        elif t == "true_up":
            qe = src.get("quarter_end")
            key = ("t", qe)
            if not isinstance(qe, str) or l.get("period") != qe[:7]:
                badcount += 1
        elif t == "reversal":
            tg = byid.get(src.get("reverses"))
            ok = (tg is not None and (tg.get("source") or {}).get("type") in ("retainer_fee", "true_up")
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != ""
                  and _isint(tg.get("amount")) and amt == -tg.get("amount"))
            if not ok:
                revbad += 1
                continue
            ts = tg.get("source")
            key = ("r", ts.get("month")) if ts.get("type") == "retainer_fee" else ("t", ts.get("quarter_end"))
        else:
            badcount += 1
            continue
        net[key] = net.get(key, 0) + amt
    inv.append(("recognition sources and periods valid", z3.IntVal(badcount) == 0))
    inv.append(("reversals explicit and supported", z3.IntVal(revbad) == 0))
    expected = {}
    for m in due_months:
        expected[("r", m)] = FEE
    for qe, ov in q_ov.items():
        expected[("t", qe)] = ov * RATE // 4
    extra = [k for k in net if k not in expected and net[k] != 0]
    inv.append(("no revenue outside earned periods", z3.IntVal(len(extra)) == 0))
    for k, v in expected.items():
        inv.append(("recognized revenue " + k[0] + " " + k[1],
                    z3.IntVal(net.get(k, 0)) == z3.IntVal(v)))
    return {"invariants": inv, "unknown": []}
