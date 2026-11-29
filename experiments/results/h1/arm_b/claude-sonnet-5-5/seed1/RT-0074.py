import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    RETAINER = 460000
    INCL_Q = 80
    CAP_Q = 80
    RATE = 26500
    TERM_MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
    QUARTERS = [
        (["2025-08", "2025-09", "2025-10"], "2025-10-31"),
        (["2025-11", "2025-12", "2026-01"], "2026-01-31"),
        (["2026-02"], "2026-02-28"),
    ]

    def pd(s):
        try:
            return datetime.date.fromisoformat(str(s))
        except Exception:
            return None

    as_of = pd(action.get("as_of")) or datetime.date(1900, 1, 1)
    post = action.get("post") or {}
    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    def month_start(m):
        return pd(m + "-01")

    # ---- expected usage and overage
    cards = {}
    for tc in (history.get("timecards") or []):
        cards.setdefault(tc.get("id"), tc)
    assigns = {a.get("id"): a for a in (history.get("assignments") or [])}
    daily = {}
    for tc in cards.values():
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        ws = pd(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(tc.get("hours_q") or []):
            d = ws + datetime.timedelta(days=i)
            if d <= as_of and isinstance(h, int):
                daily[d] = daily.get(d, 0) + h

    expected_over = {}
    B = 0
    for months, qe in QUARTERS:
        start = month_start(months[0])
        end = pd(qe)
        used = sum(h for d, h in daily.items() if start <= d <= end)
        avail = B + INCL_Q * len(months)
        expected_over[qe] = max(0, used - avail)
        B = min(CAP_Q, max(0, avail - used))

    # ---- billing items
    bad_items = 0
    ret = {m: [] for m in TERM_MONTHS}
    tu = {qe: [] for _, qe in QUARTERS}
    future_events = 0
    for ev in events:
        edate = pd(ev.get("date"))
        if edate is None or edate > as_of:
            future_events += 1
        for it in (ev.get("items") or []):
            comp = it.get("component")
            if it.get("category") == "Miscellaneous Adjustment" and comp == "retainer_fee" and it.get("month") in ret:
                ret[it["month"]].append((it.get("amount"), ev.get("date")))
            elif it.get("category") == "Miscellaneous Adjustment" and comp == "true_up" and it.get("quarter_end") in tu:
                tu[it["quarter_end"]].append((it, ev.get("date")))
            else:
                bad_items += 1

    inv = []
    inv.append(("no disallowed billing items", z3.IntVal(bad_items) == 0))
    inv.append(("no billing dated after as_of", z3.IntVal(future_events) == 0))

    ret_ok = []
    for m in TERM_MONTHS:
        due = month_start(m) <= as_of
        lst = ret[m]
        exp_n = 1 if due else 0
        ok = z3.IntVal(len(lst)) == exp_n
        for amt, dt in lst:
            a = amt if isinstance(amt, int) else -1
            ok = z3.And(ok, z3.IntVal(a) == RETAINER, z3.BoolVal(dt == m + "-01"))
        ret_ok.append(ok)
    inv.append(("retainer billing correct", z3.And(*ret_ok)))

    tu_ok = []
    for _, qe in QUARTERS:
        due = pd(qe) <= as_of
        over = expected_over[qe] if due else 0
        lst = tu[qe]
        ok = z3.IntVal(len(lst)) == (1 if over > 0 else 0)
        for it, dt in lst:
            h = it.get("hours_q")
            r = it.get("rate")
            a = it.get("amount")
            h = h if isinstance(h, int) else -1
            r = r if isinstance(r, int) else -1
            a = a if isinstance(a, int) else -1
            ok = z3.And(ok, z3.IntVal(h) == over, z3.IntVal(r) == RATE,
                        z3.IntVal(a) * 4 == z3.IntVal(over) * RATE,
                        z3.BoolVal(dt == qe))
        tu_ok.append(ok)
    inv.append(("true-up billing correct", z3.And(*tu_ok)))

    # ---- recognition
    by_id = {}
    for r in recs:
        if r.get("id") is not None:
            by_id.setdefault(r.get("id"), r)
    bad_rec = 0
    net = {}
    period_bad = 0
    rev_bad = 0
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        amt = amt if isinstance(amt, int) else 0
        if t == "retainer_fee" and src.get("month") in ret:
            key = ("r", src.get("month"))
            if r.get("period") != src.get("month"):
                period_bad += 1
            net[key] = net.get(key, 0) + amt
        elif t == "true_up" and src.get("quarter_end") in tu:
            qe = src.get("quarter_end")
            key = ("t", qe)
            if r.get("period") != qe[:7]:
                period_bad += 1
            net[key] = net.get(key, 0) + amt
        elif t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            ts = (tgt or {}).get("source") or {}
            if (tgt is None or not reason or ts.get("type") == "reversal"
                    or amt != -(tgt.get("amount") if isinstance(tgt.get("amount"), int) else 0)):
                rev_bad += 1
                continue
            if ts.get("type") == "retainer_fee" and ts.get("month") in ret:
                key = ("r", ts.get("month"))
            elif ts.get("type") == "true_up" and ts.get("quarter_end") in tu:
                key = ("t", ts.get("quarter_end"))
            else:
                rev_bad += 1
                continue
            net[key] = net.get(key, 0) + amt
        else:
            bad_rec += 1

    inv.append(("no disallowed recognition lines", z3.IntVal(bad_rec) == 0))
    inv.append(("reversals explicit and supported", z3.IntVal(rev_bad) == 0))
    inv.append(("recognition in correct period", z3.IntVal(period_bad) == 0))

    rr = []
    for m in TERM_MONTHS:
        due = month_start(m) <= as_of
        rr.append(z3.IntVal(net.get(("r", m), 0)) == (RETAINER if due else 0))
    inv.append(("retainer revenue correct", z3.And(*rr)))

    tr = []
    for _, qe in QUARTERS:
        due = pd(qe) <= as_of
        over = expected_over[qe] if due else 0
        tr.append(z3.IntVal(net.get(("t", qe), 0)) * 4 == z3.IntVal(over) * RATE)
    inv.append(("true-up revenue correct", z3.And(*tr)))

    return {"invariants": inv, "unknown": []}
