import z3
import datetime

MILESTONES = {"M1": 1600000, "M2": 4800000, "M3": 3200000, "M4": 3235000}
HOLDBACK = 2265000
SUPPORT_START = datetime.date(2026, 11, 2)
RATES = {"Consultant": 18500, "QA Analyst": 13500}
NTE = 12500000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _le(a, b):
    return z3.IntVal(int(a)) <= z3.IntVal(int(b))


def _ok(c):
    return z3.BoolVal(bool(c))


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = action.get("as_of", "")
    asd = _d(as_of) or datetime.date(1900, 1, 1)
    month = str(as_of)[:7]
    post = action.get("post") or {}

    L_be = list(ledger.get("billing_events") or [])
    P_be = list(post.get("billing_events") or [])
    L_rc = list(ledger.get("recognition") or [])
    P_rc = list(post.get("recognition") or [])
    events = L_be + P_be
    recs = L_rc + P_rc

    # approvals
    appr = {}
    for a in history.get("approvals") or []:
        dt = _d(a.get("actual_date", ""))
        m = a.get("milestone")
        if dt and dt <= asd and m in MILESTONES:
            appr[m] = min(dt, appr.get(m, dt))
    all_acc = all(m in appr for m in MILESTONES)

    roles = {a.get("id"): a.get("role") for a in history.get("assignments") or []}
    tcs = {}
    for t in history.get("timecards") or []:
        tcs[t.get("id")] = t

    def elig(tc, lo=None, hi=None):
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            return 0
        ws = _d(tc.get("week_start", ""))
        if not ws:
            return 0
        tot = 0
        hrs = tc.get("hours_q") or []
        for i in range(min(7, len(hrs))):
            day = ws + datetime.timedelta(days=i)
            if day < SUPPORT_START or day > asd:
                continue
            if lo and day < lo:
                continue
            if hi and day > hi:
                continue
            h = _int(hrs[i])
            tot += h if h and h > 0 else 0
        return tot

    def rate_of(tc):
        return RATES.get(roles.get(tc.get("assignment")), 0)

    bad = []  # structural problems
    # ids / dates
    ids = [e.get("id") for e in events]
    if len(ids) != len(set(ids)):
        bad.append("duplicate billing event id")
    rids = [r.get("id") for r in recs]
    if len(rids) != len(set(rids)):
        bad.append("duplicate recognition id")
    for e in P_be:
        if e.get("date") != as_of:
            bad.append("billing event not dated at as_of")

    ms_billed = {m: 0 for m in MILESTONES}
    hb_billed = 0
    tc_amt_total = 0
    ev_tc_amt = {}
    ranges = {}
    for e in events:
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None or amt <= 0:
                bad.append("non-positive or malformed amount")
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m in ms_billed:
                    ms_billed[m] += amt
                else:
                    bad.append("unknown milestone")
            elif cat == "Miscellaneous Adjustment":
                if it.get("component") == "holdback_release":
                    hb_billed += amt
                else:
                    bad.append("component not allowed: %s" % it.get("component"))
            elif cat == "Timecard":
                tc = tcs.get(it.get("timecard"))
                lo, hi = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
                h, r = _int(it.get("hours_q")), _int(it.get("rate"))
                ws = _d(tc.get("week_start", "")) if tc else None
                if not tc or not lo or not hi or ws is None or h is None or r is None:
                    bad.append("timecard item unsupported")
                    continue
                we = ws + datetime.timedelta(days=6)
                if lo > hi or lo < ws or hi > we or hi > asd:
                    bad.append("timecard item dates invalid")
                    continue
                if h <= 0 or h > elig(tc, lo, hi):
                    bad.append("timecard hours exceed eligible hours")
                if r != rate_of(tc) or rate_of(tc) == 0:
                    bad.append("wrong rate")
                if amt * 4 != h * r:
                    bad.append("amount != hours*rate")
                for (a, b) in ranges.get(it.get("timecard"), []):
                    if not (hi < a or lo > b):
                        bad.append("overlapping billed range")
                ranges.setdefault(it.get("timecard"), []).append((lo, hi))
                tc_amt_total += amt
                ev_tc_amt[e.get("id")] = ev_tc_amt.get(e.get("id"), 0) + amt
            else:
                bad.append("category not allowed")

    elig_amt = 0
    for tc in tcs.values():
        ws = _d(tc.get("week_start", ""))
        if ws and ws <= asd:
            elig_amt += elig(tc) * rate_of(tc) // 4

    # recognition
    by_id = {r.get("id"): r for r in recs}
    net = {}

    def key_of(r):
        s = r.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            return ("milestone", s.get("milestone"))
        if t == "holdback":
            return ("holdback",)
        if t == "timecard":
            return ("timecard", s.get("billing_event"))
        return None

    for r in recs:
        amt = _int(r.get("amount"))
        s = r.get("source") or {}
        t = s.get("type")
        if amt is None:
            bad.append("malformed recognition amount")
            continue
        if t == "reversal":
            tgt = by_id.get(s.get("reverses"))
            reason = s.get("reason")
            if (not tgt or amt >= 0 or not isinstance(reason, str) or not reason.strip()
                    or key_of(tgt) is None):
                bad.append("unsupported reversal")
                continue
            if -amt > _int(tgt.get("amount") or 0) if _int(tgt.get("amount")) is not None else True:
                bad.append("reversal exceeds original")
            k = key_of(tgt)
        elif t in ("milestone", "holdback", "timecard"):
            if amt <= 0:
                bad.append("non-positive recognition")
            k = key_of(r)
        else:
            bad.append("recognition source not allowed")
            continue
        net[k] = net.get(k, 0) + amt
    for r in P_rc:
        if r.get("period") != month:
            bad.append("recognition period not as_of month")

    inv = []
    inv.append(("structure valid", _ok(not bad)))
    for m, amt in MILESTONES.items():
        inv.append(("milestone %s billed iff accepted" % m,
                    _eq(ms_billed[m], amt if m in appr else 0)))
        inv.append(("milestone %s revenue iff accepted" % m,
                    _eq(net.get(("milestone", m), 0), amt if m in appr else 0)))
    inv.append(("milestone revenue key valid",
                _ok(all(k[1] in MILESTONES for k in net if k[0] == "milestone"))))
    inv.append(("holdback billed only on final acceptance",
                _eq(hb_billed, HOLDBACK if all_acc else 0)))
    inv.append(("holdback revenue only on final acceptance",
                _eq(net.get(("holdback",), 0), HOLDBACK if all_acc else 0)))
    inv.append(("hourly fees within not-to-exceed", _le(tc_amt_total, NTE)))
    inv.append(("all eligible hours billed up to cap",
                _eq(tc_amt_total, min(NTE, elig_amt))))
    tk = [k for k in net if k[0] == "timecard"]
    ok_tc = all(k[1] in ev_tc_amt for k in tk if net[k] != 0)
    inv.append(("timecard revenue references invoice", _ok(ok_tc)))
    inv.append(("timecard revenue equals invoiced",
                _ok(all(net.get(("timecard", e), 0) == a for e, a in ev_tc_amt.items()))))
    total_rev = sum(net.values())
    inv.append(("cumulative revenue within price",
                _le(total_rev, sum(MILESTONES.values()) + HOLDBACK + NTE)))
    return {"invariants": inv, "unknown": []}
