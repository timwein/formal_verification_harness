import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Managed Analytics Support
# Provider: Halcyon Wharf Partners, LLC / Client: Tidewater Plains Credit Union
# Agreement date 2025-12-05. No change orders are recorded.
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Tidewater Plains Credit Union"
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2026, 6, 30)
TERM_MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]

RETAINER_FEE = 1680000          # $16,800 per month, in cents
INCLUDED_Q = 80 * 4             # 80 included hours per month, in quarter-hours
CARRY_CAP_Q = 40 * 4            # carry-forward balance never exceeds 40 hours
OVERAGE_RATE = 25000            # $250 per hour, in cents

# Contract Quarters: three months each from the start of the Term
QUARTERS = [
    ("2026-03-31", ["2026-01", "2026-02", "2026-03"]),
    ("2026-06-30", ["2026-04", "2026-05", "2026-06"]),
]
QUARTER_ENDS = [q for q, _ in QUARTERS]

CHANGE_ORDERS = []  # none


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(m):
    try:
        y, mo = int(m[0:4]), int(m[5:7])
        if len(m) != 7 or m[4] != "-":
            return None
        return datetime.date(y, mo, calendar.monthrange(y, mo)[1])
    except Exception:
        return None


def _all(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) <= z3.IntVal(b)


def _dord(d):
    return d.toordinal() if d is not None else None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    inv = []
    unknown = []

    as_of = _date(action.get("as_of"))
    inv.append(("as_of is a valid date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_month = as_of.strftime("%Y-%m")
    AS_OF = as_of.toordinal()

    old_bes = [b for b in _list(ledger.get("billing_events")) if isinstance(b, dict)]
    new_bes_raw = _list(post.get("billing_events"))
    new_bes = [b for b in new_bes_raw if isinstance(b, dict)]
    old_recs = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    new_recs_raw = _list(post.get("recognition"))
    new_recs = [r for r in new_recs_raw if isinstance(r, dict)]

    inv.append(("posted records are well formed",
                z3.BoolVal(len(new_bes) == len(new_bes_raw) and len(new_recs) == len(new_recs_raw))))

    # ---------------- hours used per month (approved, billable time) -------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable", True) is False:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            n = _num(h)
            if n is None or n <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            k = d.strftime("%Y-%m")
            if k in used:
                used[k] += n

    overage_m = {}
    bal = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + bal
        overage_m[m] = max(0, used[m] - avail)
        bal = min(CARRY_CAP_Q, max(0, avail - used[m]))
    overage_q = {qe: sum(overage_m[m] for m in ms) for qe, ms in QUARTERS}

    # ---------------- ID uniqueness -------------
    be_ids = [b.get("id") for b in old_bes + new_bes]
    inv.append(("billing event ids unique",
                z3.BoolVal(all(isinstance(i, str) for i in be_ids) and len(set(be_ids)) == len(be_ids))))
    rec_ids = [r.get("id") for r in old_recs + new_recs]
    inv.append(("recognition ids unique",
                z3.BoolVal(all(isinstance(i, str) for i in rec_ids) and len(set(rec_ids)) == len(rec_ids))))

    # ---------------- billing items validity (new posts) -------------
    kind_ok = []
    ret_ok = []
    tu_ok = []
    date_ok = []
    for be in new_bes:
        bd = _date(be.get("date"))
        date_ok.append(_le(_dord(bd), AS_OF))
        items = be.get("items")
        if not isinstance(items, list):
            kind_ok.append(z3.BoolVal(False))
            continue
        for it in items:
            if not isinstance(it, dict):
                kind_ok.append(z3.BoolVal(False))
                continue
            cat = it.get("category")
            comp = it.get("component")
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                m = it.get("month")
                me = _month_end(m) if isinstance(m, str) else None
                ret_ok.append(z3.BoolVal(m in TERM_MONTHS))
                ret_ok.append(_eq(_num(it.get("amount")), RETAINER_FEE))
                ret_ok.append(_eq(_dord(bd), _dord(me)))
                ret_ok.append(_le(_dord(me), AS_OF))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = it.get("quarter_end")
                qd = _date(qe)
                tu_ok.append(z3.BoolVal(qe in QUARTER_ENDS))
                tu_ok.append(_eq(_dord(bd), _dord(qd)))
                tu_ok.append(_le(_dord(qd), AS_OF))
                rate = _num(it.get("rate"))
                hq = _num(it.get("hours_q"))
                amt = _num(it.get("amount"))
                tu_ok.append(_eq(rate, OVERAGE_RATE))
                if hq is None or amt is None or rate is None:
                    tu_ok.append(z3.BoolVal(False))
                else:
                    tu_ok.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate))
                    tu_ok.append(z3.IntVal(hq) >= 0)
            else:
                kind_ok.append(z3.BoolVal(False))
    inv.append(("only retainer fee and true-up items may be billed", _all(kind_ok)))
    inv.append(("billing not dated after as_of", _all(date_ok)))
    inv.append(("retainer fee invoice: $16,800, term month, dated last day of month", _all(ret_ok)))
    inv.append(("true-up invoice: $250/hour, dated quarter end, amount = hours x rate", _all(tu_ok)))

    # ---------------- billing completeness / duplicates (combined) -------------
    ret_count = {m: 0 for m in TERM_MONTHS}
    tu_items = {qe: [] for qe in QUARTER_ENDS}
    for be in old_bes + new_bes:
        for it in _list(be.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            if it.get("component") == "retainer_fee" and it.get("month") in ret_count:
                ret_count[it.get("month")] += 1
            elif it.get("component") == "true_up" and it.get("quarter_end") in tu_items:
                tu_items[it.get("quarter_end")].append(it)

    rb = []
    for m in TERM_MONTHS:
        me = _month_end(m)
        expected = 1 if me.toordinal() <= AS_OF else 0
        rb.append(z3.IntVal(ret_count[m]) == z3.IntVal(expected))
    inv.append(("each term month's retainer fee invoiced exactly once by its month end", _all(rb)))

    tb = []
    for qe in QUARTER_ENDS:
        its = tu_items[qe]
        if _date(qe).toordinal() <= AS_OF:
            hrs = [_num(i.get("hours_q")) for i in its]
            amts = [_num(i.get("amount")) for i in its]
            if any(h is None for h in hrs) or any(a is None for a in amts):
                tb.append(z3.BoolVal(False))
                continue
            tb.append(z3.IntVal(len(its)) <= 1)
            tb.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(h) for h in hrs]) == z3.IntVal(overage_q[qe]))
            tb.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(a) for a in amts]) ==
                      z3.IntVal(overage_q[qe]) * OVERAGE_RATE / 4)
        else:
            tb.append(z3.IntVal(len(its)) == 0)
    inv.append(("quarterly true-up bills exactly the quarter's overage hours", _all(tb)))

    # ---------------- recognition -------------
    by_id = {}
    for r in old_recs + new_recs:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def key_of(r):
        src = _dict(r.get("source"))
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in TERM_MONTHS:
            return ("ret", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in QUARTER_ENDS:
            return ("tu", src.get("quarter_end"))
        return None

    rk_ok = []
    rr_ok = []
    rt_ok = []
    rv_ok = []
    rp_ok = []
    reversed_targets = []
    for r in old_recs + new_recs:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            reversed_targets.append(src.get("reverses"))

    post_ids = [r.get("id") for r in new_recs]
    for idx, r in enumerate(new_recs):
        src = _dict(r.get("source"))
        t = src.get("type")
        per = r.get("period")
        pe = _month_end(per) if isinstance(per, str) else None
        amt = _num(r.get("amount"))
        rp_ok.append(_le(_dord(pe), _dord(_month_end(as_of_month))))
        if t == "retainer_fee":
            m = src.get("month")
            rr_ok.append(z3.BoolVal(m in TERM_MONTHS and per == m))
            rr_ok.append(_eq(amt, RETAINER_FEE))
        elif t == "true_up":
            qe = src.get("quarter_end")
            qd = _date(qe)
            rt_ok.append(z3.BoolVal(qe in QUARTER_ENDS and isinstance(per, str) and qe[:7] == per))
            rt_ok.append(_le(_dord(qd), AS_OF))
            if amt is None:
                rt_ok.append(z3.BoolVal(False))
            else:
                rt_ok.append(z3.IntVal(amt) >= 0)
        elif t == "reversal":
            tid = src.get("reverses")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            ok = tgt is not None and tgt is not r and tid != r.get("id")
            if ok and tid in post_ids:
                ok = post_ids.index(tid) < idx
            if ok:
                ok = _dict(tgt.get("source")).get("type") != "reversal"
            ok = ok and reversed_targets.count(tid) == 1
            reason = src.get("reason")
            ok = ok and isinstance(reason, str) and reason.strip() != ""
            rv_ok.append(z3.BoolVal(ok))
            if ok:
                ta = _num(tgt.get("amount"))
                if amt is None or ta is None:
                    rv_ok.append(z3.BoolVal(False))
                else:
                    rv_ok.append(z3.IntVal(amt) == -z3.IntVal(ta))
                    rv_ok.append(z3.IntVal(amt) < 0)
        else:
            rk_ok.append(z3.BoolVal(False))
    inv.append(("only retainer fee, true-up and reversal revenue may be recognised", _all(rk_ok)))
    inv.append(("recognition not in a future period", _all(rp_ok)))
    inv.append(("retainer revenue $16,800 recognised in its own term month", _all(rr_ok)))
    inv.append(("true-up revenue recognised in quarter's final month, not before", _all(rt_ok)))
    inv.append(("reversal is explicit, supported, and undoes exactly one earlier line", _all(rv_ok)))

    # net recognised per obligation
    net = {}
    for r in old_recs + new_recs:
        src = _dict(r.get("source"))
        a = _num(r.get("amount"))
        if a is None:
            continue
        if src.get("type") == "reversal":
            tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            k = key_of(tgt) if tgt is not None else None
        else:
            k = key_of(r)
        if k is not None:
            net.setdefault(k, []).append(a)

    rn = []
    for m in TERM_MONTHS:
        exp = RETAINER_FEE if _month_end(m).toordinal() <= AS_OF else 0
        vals = net.get(("ret", m), [])
        rn.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals]) == z3.IntVal(exp))
    inv.append(("each term month's retainer fee recognised exactly once, in that month", _all(rn)))

    tn = []
    for qe in QUARTER_ENDS:
        exp = overage_q[qe] * OVERAGE_RATE // 4 if _date(qe).toordinal() <= AS_OF else 0
        vals = net.get(("tu", qe), [])
        tn.append(z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals]) == z3.IntVal(exp))
    inv.append(("quarter's overage revenue equals overage hours x $250", _all(tn)))

    return {"invariants": inv, "unknown": unknown}
