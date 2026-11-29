import z3
import datetime
import calendar

FEE = 680000
INCLUDED_Q = 120
RATE = 26500
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _eom(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _months():
    out = []
    y, m = 2026, 4
    for _ in range(12):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    unknown = []
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    months = _months()
    mstr = ["%04d-%02d" % ym for ym in months]
    mend = {"%04d-%02d" % ym: _eom(*ym) for ym in months}
    quarters = []  # (quarter_end date, [month strs])
    for i in range(0, 12, 3):
        quarters.append((mend[mstr[i + 2]], mstr[i:i + 3]))
    qend_str = {q[0].isoformat(): q for q in quarters}

    # hours used per month
    used = {s: 0 for s in mstr}
    asg = {a.get("id"): a for a in (history.get("assignments") or [])}
    pending = set()
    for tc in history.get("timecards") or []:
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        st = tc.get("status")
        if not tc.get("billable", False):
            continue
        if st not in ("Approved", "Submitted"):
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            day = ws + datetime.timedelta(days=i)
            if day > as_of:
                continue
            k = "%04d-%02d" % (day.year, day.month)
            if k in used and isinstance(h, int):
                if st == "Approved":
                    used[k] += h
                elif h:
                    pending.add(k)
    overage = {s: max(0, used[s] - INCLUDED_Q) for s in mstr}
    q_over = {}
    for qe, ms in quarters:
        q_over[qe.isoformat()] = sum(overage[s] for s in ms)
        if qe <= as_of and any(s in pending for s in ms):
            unknown.append("submitted but unapproved timecards in quarter ending %s" % qe.isoformat())

    # collect
    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    bad_kind = 0
    ret_items = {s: [] for s in mstr}
    tu_items = {k: [] for k in qend_str}
    ids = []
    for ev in events:
        ids.append(("E", ev.get("id")))
        edate = ev.get("date")
        for it in ev.get("items") or []:
            if it.get("category") != "Miscellaneous Adjustment":
                bad_kind += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee" and it.get("month") in ret_items:
                ret_items[it["month"]].append((edate, it))
            elif comp == "true_up" and it.get("quarter_end") in tu_items:
                tu_items[it["quarter_end"]].append((edate, it))
            else:
                bad_kind += 1

    inv = []
    inv.append(("allowed billing kinds only", z3.IntVal(bad_kind) == 0))

    bad_ret = 0
    for s in mstr:
        due = 1 if mend[s] <= as_of else 0
        lst = ret_items[s]
        if len(lst) != due:
            bad_ret += 1
        for edate, it in lst:
            if it.get("amount") != FEE:
                bad_ret += 1
            if edate != mend[s].isoformat():
                bad_ret += 1
    inv.append(("retainer fee billed once per month at fee", z3.IntVal(bad_ret) == 0))

    bad_tu = 0
    for qe, ms in quarters:
        k = qe.isoformat()
        due = qe <= as_of
        lst = tu_items[k]
        exp_h = q_over[k] if due else 0
        if len(lst) > 1 or (not due and lst):
            bad_tu += 1
        hsum = 0
        asum = 0
        for edate, it in lst:
            h = it.get("hours_q")
            a = it.get("amount")
            if not isinstance(h, int) or not isinstance(a, int) or it.get("rate") != RATE:
                bad_tu += 1
                continue
            hsum += h
            asum += a
            if a != h * RATE // 4:
                bad_tu += 1
            if edate != k:
                bad_tu += 1
        if hsum != exp_h or asum != exp_h * RATE // 4:
            bad_tu += 1
    inv.append(("true-up hours, rate, amount and date", z3.IntVal(bad_tu) == 0))

    # recognition
    keyof = {}
    net = {}
    bad_rec = 0
    for r in recs:
        ids.append(("R", r.get("id")))
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            bad_rec += 1
            continue
        key = None
        if t == "retainer_fee" and src.get("month") in mend:
            key = ("r", src["month"])
            if r.get("period") != src["month"]:
                bad_rec += 1
        elif t == "true_up" and src.get("quarter_end") in qend_str:
            qe = qend_str[src["quarter_end"]]
            key = ("t", src["quarter_end"])
            if r.get("period") != qe[1][2]:
                bad_rec += 1
        elif t == "reversal":
            key = ("rev", src.get("reverses"))
            if not src.get("reason"):
                bad_rec += 1
            if amt > 0:
                bad_rec += 1
        else:
            bad_rec += 1
            continue
        if key[0] != "rev":
            keyof[r.get("id")] = key
            if amt < 0:
                bad_rec += 1
        net.setdefault(key, 0)
        net[key] += amt
    for key in list(net.keys()):
        if key[0] == "rev":
            amt = net.pop(key)
            orig = keyof.get(key[1])
            if orig is None:
                bad_rec += 1
            else:
                net[orig] = net.get(orig, 0) + amt
    inv.append(("allowed recognition lines well formed", z3.IntVal(bad_rec) == 0))

    bad_net = 0
    for s in mstr:
        exp = FEE if mend[s] <= as_of else 0
        if net.get(("r", s), 0) != exp:
            bad_net += 1
    for qe, ms in quarters:
        k = qe.isoformat()
        exp = q_over[k] * RATE // 4 if qe <= as_of else 0
        if net.get(("t", k), 0) != exp:
            bad_net += 1
    inv.append(("recognised revenue equals earned amounts", z3.IntVal(bad_net) == 0))

    dup = len(ids) - len(set(ids))
    inv.append(("no duplicate ids", z3.IntVal(dup) == 0))

    return {"invariants": inv, "unknown": unknown}
