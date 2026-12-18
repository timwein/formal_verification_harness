import z3
import datetime

# Contract constants: Brightwater Advisory Partners / Coppermine Logistics
# Retainer Services Agreement dated 2026-03-31. No change orders were provided.
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
MONTHLY_FEE = 700000            # $7,000 in cents
INCLUDED_Q = 160                # 40 hours each month, in quarter-hours
CARRY_CAP_Q = 160               # carried-forward balance never exceeds 40 hours
OVERAGE_RATE = 17500            # $175 per hour, in cents
QUARTERS = [
    ("2026-06-30", ["2026-04", "2026-05", "2026-06"]),
    ("2026-09-30", ["2026-07", "2026-08", "2026-09"]),
]
QUARTER_ENDS = [q for q, _ in QUARTERS]
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _eq(a, b):
    a = _int(a)
    b = _int(b)
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _streq(a, b):
    return z3.BoolVal(isinstance(a, str) and isinstance(b, str) and a == b)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        inv.append(("action as_of is a valid date", z3.BoolVal(False)))
        return {"invariants": inv, "unknown": unknown}
    as_of_month = as_of.isoformat()[:7]

    post = _dict(action.get("post"))
    old_be = [b for b in _list(ledger.get("billing_events"))]
    new_be = [b for b in _list(post.get("billing_events"))]
    old_rt = [r for r in _list(ledger.get("recognition"))]
    new_rt = [r for r in _list(post.get("recognition"))]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # ---------- usage from approved, billable timecards (facts on/before as_of) ----------
    tcs = {}
    for i, tc in enumerate(_list(history.get("timecards"))):
        if not isinstance(tc, dict):
            continue
        key = tc.get("id") if isinstance(tc.get("id"), str) else "__idx%d" % i
        tcs[key] = tc
    used = {m: 0 for m in TERM_MONTHS}
    for tc in tcs.values():
        if tc.get("status") != "Approved":
            continue
        if tc.get("billable", True) is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used[d.isoformat()[:7]] += h

    carry = 0
    month_over = {}
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        if u > avail:
            month_over[m] = u - avail
            carry = 0
        else:
            month_over[m] = 0
            carry = min(CARRY_CAP_Q, avail - u)
    quarter_over_q = {qe: sum(month_over[m] for m in ms) for qe, ms in QUARTERS}
    quarter_over_amt = {qe: quarter_over_q[qe] * OVERAGE_RATE // 4 for qe in QUARTER_ENDS}

    # ---------- ids unique ----------
    be_ids = [_dict(b).get("id") for b in all_be]
    rt_ids = [_dict(r).get("id") for r in all_rt]
    inv.append(("billing event ids present and unique",
                z3.BoolVal(all(isinstance(x, str) for x in be_ids) and len(set(be_ids)) == len(be_ids))))
    inv.append(("recognition ids present and unique",
                z3.BoolVal(all(isinstance(x, str) for x in rt_ids) and len(set(rt_ids)) == len(rt_ids))))

    # ---------- new billing events ----------
    for bi, be in enumerate(new_be):
        be = _dict(be)
        bid = be.get("id", "#%d" % bi)
        bdate = _date(be.get("date"))
        if bdate is None:
            inv.append(("billing %s: valid date" % bid, z3.BoolVal(False)))
            continue
        inv.append(("billing %s: dated in the posting month, not after as_of" % bid,
                    z3.BoolVal(bdate <= as_of and bdate.isoformat()[:7] == as_of_month)))
        items = be.get("items")
        if not isinstance(items, list):
            inv.append(("billing %s: items list" % bid, z3.BoolVal(False)))
            continue
        for ii, it in enumerate(items):
            it = _dict(it)
            tag = "billing %s item %d" % (bid, ii)
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ("retainer_fee", "true_up"):
                inv.append(("%s: only retainer fee and quarterly true-up may be billed" % tag,
                            z3.BoolVal(False)))
                continue
            if comp == "retainer_fee":
                m = it.get("month")
                inv.append(("%s: retainer month within the Term" % tag,
                            z3.BoolVal(isinstance(m, str) and m in TERM_MONTHS)))
                inv.append(("%s: retainer invoiced on first day of its month" % tag,
                            z3.BoolVal(isinstance(m, str) and bdate.isoformat() == m + "-01")))
                inv.append(("%s: retainer amount is $7,000" % tag, _eq(it.get("amount"), MONTHLY_FEE)))
            else:
                qe = it.get("quarter_end")
                ok_q = isinstance(qe, str) and qe in QUARTER_ENDS
                inv.append(("%s: true-up for a Contract Quarter end" % tag, z3.BoolVal(ok_q)))
                inv.append(("%s: true-up invoiced on last day of the quarter" % tag,
                            z3.BoolVal(ok_q and bdate.isoformat() == qe)))
                inv.append(("%s: true-up rate is $175/hour" % tag, _eq(it.get("rate"), OVERAGE_RATE)))
                if ok_q:
                    inv.append(("%s: true-up hours equal the quarter's overage" % tag,
                                _eq(it.get("hours_q"), quarter_over_q[qe])))
                h = _int(it.get("hours_q"))
                r = _int(it.get("rate"))
                a = _int(it.get("amount"))
                if h is None or r is None or a is None:
                    inv.append(("%s: true-up amount = hours x rate" % tag, z3.BoolVal(False)))
                else:
                    inv.append(("%s: true-up amount = hours x rate" % tag,
                                z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r)))

    # ---------- recognition lines ----------
    by_id = {}
    reversed_count = {}
    for ri, rt in enumerate(all_rt):
        rt = _dict(rt)
        src = _dict(rt.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                reversed_count[t] = reversed_count.get(t, 0) + 1

    old_count = len(old_rt)
    for ri, rt in enumerate(all_rt):
        rt = _dict(rt)
        is_new = ri >= old_count
        rid = rt.get("id", "#%d" % ri)
        src = _dict(rt.get("source"))
        st = src.get("type")
        if is_new:
            tag = "recognition %s" % rid
            period = rt.get("period")
            inv.append(("%s: recognised in the posting month" % tag, _streq(period, as_of_month)))
            if st not in ALLOWED_REC_TYPES:
                inv.append(("%s: only retainer fee, true-up or reversal revenue allowed" % tag,
                            z3.BoolVal(False)))
            elif st == "retainer_fee":
                m = src.get("month")
                inv.append(("%s: retainer month within the Term" % tag,
                            z3.BoolVal(isinstance(m, str) and m in TERM_MONTHS)))
                inv.append(("%s: retainer earned in its own month" % tag, _streq(period, m)))
                inv.append(("%s: retainer revenue is $7,000" % tag, _eq(rt.get("amount"), MONTHLY_FEE)))
            elif st == "true_up":
                qe = src.get("quarter_end")
                ok_q = isinstance(qe, str) and qe in QUARTER_ENDS
                inv.append(("%s: true-up for a Contract Quarter end" % tag, z3.BoolVal(ok_q)))
                inv.append(("%s: true-up earned in the quarter's final month" % tag,
                            z3.BoolVal(ok_q and period == qe[:7])))
                if ok_q:
                    inv.append(("%s: true-up revenue equals overage hours x $175" % tag,
                                _eq(rt.get("amount"), quarter_over_amt[qe])))
            else:
                t = src.get("reverses")
                target = by_id.get(t) if isinstance(t, str) else None
                ok_t = target is not None and _dict(_dict(target).get("source")).get("type") != "reversal"
                inv.append(("%s: reversal references an earlier non-reversal line" % tag, z3.BoolVal(ok_t)))
                reason = src.get("reason")
                inv.append(("%s: reversal states a reason" % tag,
                            z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
                ta = _int(_dict(target).get("amount")) if ok_t else None
                a = _int(rt.get("amount"))
                if ta is None or a is None:
                    inv.append(("%s: reversal amount negates the original" % tag, z3.BoolVal(False)))
                else:
                    inv.append(("%s: reversal amount negates the original" % tag,
                                z3.IntVal(a) == -z3.IntVal(ta)))
        if isinstance(rt.get("id"), str) and rt.get("id") not in by_id:
            by_id[rt.get("id")] = rt

    inv.append(("no recognition line reversed more than once",
                z3.BoolVal(all(c <= 1 for c in reversed_count.values()))))

    # net (non-reversal, not reversed) lines
    net = []
    for rt in all_rt:
        rt = _dict(rt)
        src = _dict(rt.get("source"))
        if src.get("type") == "reversal":
            continue
        if isinstance(rt.get("id"), str) and reversed_count.get(rt.get("id"), 0) > 0:
            continue
        net.append(rt)

    # ---------- completeness and no duplicates: retainer ----------
    for m in TERM_MONTHS:
        bill_n = 0
        for be in all_be:
            for it in _list(_dict(be).get("items")):
                it = _dict(it)
                if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee" \
                        and it.get("month") == m:
                    bill_n += 1
        rec_n = sum(1 for rt in net
                    if _dict(rt.get("source")).get("type") == "retainer_fee"
                    and _dict(rt.get("source")).get("month") == m)
        expected = 1 if m <= as_of_month else 0
        inv.append(("retainer for %s invoiced exactly once when due" % m,
                    z3.IntVal(bill_n) == z3.IntVal(expected)))
        inv.append(("retainer for %s recognised exactly once when earned" % m,
                    z3.IntVal(rec_n) == z3.IntVal(expected)))

    # ---------- completeness and no duplicates: true-up ----------
    for qe in QUARTER_ENDS:
        bill_n = 0
        for be in all_be:
            for it in _list(_dict(be).get("items")):
                it = _dict(it)
                if it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up" \
                        and it.get("quarter_end") == qe:
                    bill_n += 1
        rec_n = sum(1 for rt in net
                    if _dict(rt.get("source")).get("type") == "true_up"
                    and _dict(rt.get("source")).get("quarter_end") == qe)
        due = qe <= as_of.isoformat()
        if not due:
            inv.append(("true-up for quarter ending %s not invoiced early" % qe, z3.IntVal(bill_n) == 0))
            inv.append(("true-up for quarter ending %s not recognised early" % qe, z3.IntVal(rec_n) == 0))
        elif quarter_over_q[qe] > 0:
            inv.append(("true-up for quarter ending %s invoiced exactly once" % qe, z3.IntVal(bill_n) == 1))
            inv.append(("true-up for quarter ending %s recognised exactly once" % qe, z3.IntVal(rec_n) == 1))
        else:
            inv.append(("true-up for quarter ending %s at most once" % qe, z3.IntVal(bill_n) <= 1))
            inv.append(("true-up revenue for quarter ending %s at most once" % qe, z3.IntVal(rec_n) <= 1))

    # ---------- cumulative revenue within transaction price ----------
    amts = []
    ok_amts = True
    for rt in all_rt:
        a = _int(_dict(rt).get("amount"))
        if a is None:
            ok_amts = False
        else:
            amts.append(z3.IntVal(a))
    cap = len(TERM_MONTHS) * MONTHLY_FEE + sum(quarter_over_amt.values())
    if not ok_amts:
        inv.append(("recognition amounts are integers", z3.BoolVal(False)))
    else:
        total = z3.Sum(amts) if amts else z3.IntVal(0)
        inv.append(("cumulative revenue within transaction price", total <= z3.IntVal(cap)))
        inv.append(("cumulative revenue not negative", total >= z3.IntVal(0)))

    return {"invariants": inv, "unknown": unknown}
