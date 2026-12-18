import z3
import datetime as _dt

_MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
_QUARTERS = [(0, 3, "2025-10-31"), (3, 6, "2026-01-31"), (6, 7, "2026-02-28")]
_FEE = 460000
_INC_Q = 80
_CAP_Q = 80
_RATE = 26500
_TERM_START = "2025-08-01"
_TERM_END = "2026-02-28"


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _I(x):
    return z3.IntVal(int(x))


def _eq(a, b):
    return _I(a) == _I(b)


def _first(m):
    return m + "-01"


def _last_day_month_end(m):
    for (a, b, e) in _QUARTERS:
        pass
    return None


def _used_q(history, as_of, q):
    a, b, qend = q
    start = _d(_first(_MONTHS[a]))
    end = _d(qend)
    lim = _d(as_of)
    if lim is not None and lim < end:
        end = lim
    asg = {}
    for x in history.get("assignments", []) or []:
        if isinstance(x, dict):
            asg[x.get("id")] = x
    total = 0
    for tc in history.get("timecards", []) or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or not tc.get("billable", False):
            continue
        ws = _d(tc.get("week_start", ""))
        if ws is None:
            continue
        hrs = tc.get("hours_q", []) or []
        for i, h in enumerate(hrs):
            day = ws + _dt.timedelta(days=i)
            if start <= day <= end and isinstance(h, int):
                total += h
    return total


def _overages(history, as_of):
    res = []
    carry = 0
    for q in _QUARTERS:
        a, b, qend = q
        used = _used_q(history, as_of, q)
        inc = _INC_Q * (b - a)
        over = max(0, used - inc - carry)
        carry = min(_CAP_Q, max(0, carry + inc - used))
        res.append(over)
    return res


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = action.get("as_of", "")
    post = action.get("post", {}) or {}
    asd = _d(as_of)
    if asd is None:
        asd = _dt.date(1900, 1, 1)
        as_of = "1900-01-01"
    as_m = as_of[:7]

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    events = [e for e in events if isinstance(e, dict)]
    recs = [r for r in recs if isinstance(r, dict)]

    overs = _overages(history, as_of)

    items = []
    for e in events:
        for it in e.get("items", []) or []:
            if isinstance(it, dict):
                items.append((e, it))

    inv = []

    # 1 allowed kinds
    bad = 0
    for e, it in items:
        if not (it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") in ("retainer_fee", "true_up")):
            bad += 1
    inv.append(("only retainer and true-up billing items allowed", _eq(bad, 0)))

    # unique ids
    ids = [e.get("id") for e in events] + [r.get("id") for r in recs]
    bid = [e.get("id") for e in events]
    rid = [r.get("id") for r in recs]
    dup = (len(bid) - len(set(map(str, bid)))) + (len(rid) - len(set(map(str, rid))))
    inv.append(("no duplicate ids", _eq(dup, 0)))

    # 2 retainer billing
    rb = [(e, it) for e, it in items if it.get("component") == "retainer_fee"]
    terms = []
    for e, it in rb:
        if it.get("month") not in _MONTHS:
            terms.append(z3.BoolVal(False))
    for m in _MONTHS:
        mine = [(e, it) for e, it in rb if it.get("month") == m]
        due = m <= as_m
        terms.append(_eq(len(mine), 1 if due else 0))
        for e, it in mine:
            amt = it.get("amount")
            terms.append(_eq(amt, _FEE) if isinstance(amt, int) else z3.BoolVal(False))
            terms.append(z3.BoolVal(e.get("date") == _first(m)))
    inv.append(("monthly retainer billed once at fee on first day", z3.And(terms) if terms else z3.BoolVal(True)))

    # 3 true-up billing
    tb = [(e, it) for e, it in items if it.get("component") == "true_up"]
    terms = []
    qends = [q[2] for q in _QUARTERS]
    for e, it in tb:
        if it.get("quarter_end") not in qends:
            terms.append(z3.BoolVal(False))
    for qi, q in enumerate(_QUARTERS):
        qend = q[2]
        mine = [(e, it) for e, it in tb if it.get("quarter_end") == qend]
        E = overs[qi]
        due = qend <= as_of
        n = 1 if (due and E > 0) else 0
        terms.append(_eq(len(mine), n))
        for e, it in mine:
            h, r, a = it.get("hours_q"), it.get("rate"), it.get("amount")
            if not all(isinstance(v, int) for v in (h, r, a)):
                terms.append(z3.BoolVal(False))
                continue
            terms.append(_eq(h, E))
            terms.append(_eq(r, _RATE))
            terms.append(_I(a) * 4 == _I(h) * _I(r))
            terms.append(_eq(a * 4, E * _RATE))
            terms.append(z3.BoolVal(e.get("date") == qend))
    inv.append(("quarterly true-up billed correctly", z3.And(terms) if terms else z3.BoolVal(True)))

    # recognition
    line_by_id = {}
    for r in recs:
        line_by_id[r.get("id")] = r
    keys = {}
    struct_bad = 0
    net = {}
    cnt = {}
    period_bad = 0
    for r in recs:
        src = r.get("source", {})
        src = src if isinstance(src, dict) else {}
        t = src.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            struct_bad += 1
            continue
        if t == "retainer_fee":
            k = ("r", src.get("month"))
            if r.get("period") != src.get("month"):
                period_bad += 1
        elif t == "true_up":
            k = ("t", src.get("quarter_end"))
            lastm = None
            for q in _QUARTERS:
                if q[2] == src.get("quarter_end"):
                    lastm = _MONTHS[q[1] - 1]
            if r.get("period") != lastm:
                period_bad += 1
        elif t == "reversal":
            tgt = line_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or tgt is r or not isinstance(reason, str) or not reason.strip() or amt >= 0:
                struct_bad += 1
                continue
            ts = tgt.get("source", {})
            ts = ts if isinstance(ts, dict) else {}
            if ts.get("type") == "retainer_fee":
                k = ("r", ts.get("month"))
            elif ts.get("type") == "true_up":
                k = ("t", ts.get("quarter_end"))
            else:
                struct_bad += 1
                continue
            net[k] = net.get(k, 0) + amt
            continue
        else:
            struct_bad += 1
            continue
        net[k] = net.get(k, 0) + amt
        cnt[k] = cnt.get(k, 0) + 1
    inv.append(("recognition lines valid, supported, in correct period",
                z3.And(_eq(struct_bad, 0), _eq(period_bad, 0))))

    terms = []
    for k in list(net.keys()):
        if k[0] == "r" and k[1] not in _MONTHS:
            terms.append(z3.BoolVal(False))
        if k[0] == "t" and k[1] not in qends:
            terms.append(z3.BoolVal(False))
    for m in _MONTHS:
        due = m <= as_m
        k = ("r", m)
        terms.append(_eq(cnt.get(k, 0), 1 if due else 0))
        terms.append(_eq(net.get(k, 0), _FEE if due else 0))
    inv.append(("retainer revenue recognised once per month at fee", z3.And(terms)))

    terms = []
    for qi, q in enumerate(_QUARTERS):
        qend = q[2]
        E = overs[qi]
        k = ("t", qend)
        due = qend <= as_of
        exp = (E * _RATE // 4) if due else 0
        terms.append(_eq(cnt.get(k, 0), 1 if (due and E > 0) else 0))
        terms.append(_eq(net.get(k, 0), exp))
    inv.append(("true-up revenue recognised in quarter's final month at overage", z3.And(terms)))

    # within term
    ok = _TERM_START <= as_of or (not rb and not tb and not recs)
    inv.append(("posting within term", z3.BoolVal(bool(ok))))

    return {"invariants": inv, "unknown": []}
