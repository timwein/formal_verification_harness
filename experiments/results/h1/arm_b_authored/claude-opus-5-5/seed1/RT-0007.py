import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Managed Analytics Support
# Halcyon Wharf Partners, LLC (Provider) / Tidewater Plains Credit Union (Client)
# Agreement Date 2025-12-05. No change orders.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2026, 6, 30)
TERM_MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
RETAINER_FEE = 1680000          # $16,800 per calendar month (cents)
INCLUDED_Q = 320                # 80 hours per month, in quarter-hours
CARRY_CAP_Q = 160               # 40 hours cap on Carry-Forward Balance
OVERAGE_RATE = 25000            # $250 per hour (cents)
QUARTERS = {                    # Contract Quarter end -> months in the quarter
    "2026-03-31": ["2026-01", "2026-02", "2026-03"],
    "2026-06-30": ["2026-04", "2026-05", "2026-06"],
}
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _pd(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _eq(a, b):
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _zsum(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _month_end(m):
    try:
        y, mo = int(m[:4]), int(m[5:7])
        return datetime.date(y, mo, calendar.monthrange(y, mo)[1])
    except Exception:
        return None


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    asm = as_of.strftime("%Y-%m")
    as_of_s = as_of.isoformat()

    # ---------------- hours used per month (approved, billable, dated <= as_of)
    used = {m: 0 for m in TERM_MONTHS}
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pd(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(_list(tc.get("hours_q"))[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used[d.strftime("%Y-%m")] += h

    # ---------------- carry-forward and overage per month
    monthly_over = {}
    cf = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + cf
        u = used[m]
        if u > avail:
            monthly_over[m] = u - avail
            cf = 0
        else:
            monthly_over[m] = 0
            cf = min(CARRY_CAP_Q, avail - u)
    q_over = {qe: sum(monthly_over[m] for m in ms) for qe, ms in QUARTERS.items()}
    q_amt = {qe: q_over[qe] * OVERAGE_RATE // 4 for qe in QUARTERS}

    # ---------------- billing events
    old_be = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_be = [_dict(e) for e in _list(post.get("billing_events"))]
    old_be_ids = set(str(e.get("id")) for e in old_be)

    seen = set()
    for idx, ev in enumerate(new_be):
        eid = str(ev.get("id"))
        tag = "%s#%d" % (eid, idx)
        inv.append(("billing event id is new and unique [%s]" % tag,
                    T if (eid not in old_be_ids and eid not in seen) else F))
        seen.add(eid)
        ed = _pd(ev.get("date"))
        inv.append(("billing event dated on posting date [%s]" % tag,
                    T if (ed is not None and ed == as_of) else F))
        for j, it in enumerate(_list(ev.get("items"))):
            it = _dict(it)
            itag = "%s item %d" % (tag, j)
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ALLOWED_COMPONENTS:
                inv.append(("billing item kind allowed by contract [%s]" % itag, F))
                continue
            amt = _int(it.get("amount"))
            if comp == "retainer_fee":
                m = it.get("month")
                if not isinstance(m, str) or m not in TERM_MONTHS:
                    inv.append(("retainer fee month within Term [%s]" % itag, F))
                    continue
                me = _month_end(m)
                inv.append(("retainer fee invoiced on last day of its month [%s]" % itag,
                            T if (ed is not None and ed == me) else F))
                inv.append(("retainer fee amount equals $16,800 [%s]" % itag,
                            _eq(amt, RETAINER_FEE)))
            else:
                qe = it.get("quarter_end")
                if not isinstance(qe, str) or qe not in QUARTERS:
                    inv.append(("true-up quarter is a Contract Quarter [%s]" % itag, F))
                    continue
                inv.append(("true-up invoiced on last day of Contract Quarter [%s]" % itag,
                            T if (ed is not None and ed.isoformat() == qe) else F))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                inv.append(("true-up rate equals $250/hour [%s]" % itag, _eq(rate, OVERAGE_RATE)))
                inv.append(("true-up hours equal quarter overage [%s]" % itag, _eq(hq, q_over[qe])))
                inv.append(("true-up amount equals overage at rate [%s]" % itag, _eq(amt, q_amt[qe])))
                if amt is None or hq is None or rate is None:
                    inv.append(("true-up amount = hours x rate [%s]" % itag, F))
                else:
                    inv.append(("true-up amount = hours x rate [%s]" % itag,
                                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)))

    # combined billing items
    ret_bill = {m: [] for m in TERM_MONTHS}
    tu_bill = {qe: [] for qe in QUARTERS}
    for ev in old_be + new_be:
        for it in _list(ev.get("items")):
            it = _dict(it)
            if it.get("category") != "Miscellaneous Adjustment":
                continue
            if it.get("component") == "retainer_fee" and it.get("month") in ret_bill:
                ret_bill[it.get("month")].append(_int(it.get("amount")))
            elif it.get("component") == "true_up" and it.get("quarter_end") in tu_bill:
                tu_bill[it.get("quarter_end")].append(_int(it.get("amount")))

    for m in TERM_MONTHS:
        expected = 1 if m <= asm else 0
        inv.append(("retainer fee billed exactly once for each month to date [%s]" % m,
                    z3.IntVal(len(ret_bill[m])) == z3.IntVal(expected)))
    for qe in QUARTERS:
        n = len(tu_bill[qe])
        inv.append(("true-up billed at most once per quarter [%s]" % qe,
                    z3.IntVal(n) <= z3.IntVal(1)))
        if qe > as_of_s:
            inv.append(("no true-up billed before quarter end [%s]" % qe,
                        z3.IntVal(n) == z3.IntVal(0)))
        elif q_over[qe] > 0:
            inv.append(("true-up billed for quarter with overage [%s]" % qe,
                        z3.IntVal(n) == z3.IntVal(1)))

    # ---------------- recognition
    old_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    old_rec_ids = set(str(r.get("id")) for r in old_rec)
    all_rec = old_rec + new_rec
    by_id = {}
    for r in all_rec:
        by_id.setdefault(str(r.get("id")), r)

    seen = set()
    for idx, r in enumerate(new_rec):
        rid = str(r.get("id"))
        tag = "%s#%d" % (rid, idx)
        inv.append(("recognition id is new and unique [%s]" % tag,
                    T if (rid not in old_rec_ids and rid not in seen) else F))
        seen.add(rid)
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        period = r.get("period")
        inv.append(("recognition posted in the current period [%s]" % tag,
                    T if period == asm else F))
        if st not in ALLOWED_REC_TYPES:
            inv.append(("recognition source allowed by contract [%s]" % tag, F))
            continue
        if st == "retainer_fee":
            m = src.get("month")
            if not isinstance(m, str) or m not in TERM_MONTHS:
                inv.append(("retainer revenue month within Term [%s]" % tag, F))
                continue
            inv.append(("retainer revenue earned in its month [%s]" % tag,
                        T if period == m else F))
            inv.append(("retainer revenue equals $16,800 [%s]" % tag, _eq(amt, RETAINER_FEE)))
        elif st == "true_up":
            qe = src.get("quarter_end")
            if not isinstance(qe, str) or qe not in QUARTERS:
                inv.append(("true-up revenue quarter is a Contract Quarter [%s]" % tag, F))
                continue
            inv.append(("true-up revenue earned in final month of quarter [%s]" % tag,
                        T if period == qe[:7] else F))
            inv.append(("true-up revenue equals quarter overage amount [%s]" % tag,
                        _eq(amt, q_amt[qe])))
        else:
            tgt_id = src.get("reverses")
            tgt = by_id.get(str(tgt_id)) if tgt_id is not None else None
            ok_tgt = (tgt is not None and str(tgt_id) != rid and
                      _dict(tgt.get("source")).get("type") in ("retainer_fee", "true_up"))
            inv.append(("reversal references an existing revenue line [%s]" % tag,
                        T if ok_tgt else F))
            reason = src.get("reason")
            inv.append(("reversal states a reason [%s]" % tag,
                        T if (isinstance(reason, str) and reason.strip()) else F))
            if amt is None:
                inv.append(("reversal amount is negative [%s]" % tag, F))
            else:
                inv.append(("reversal amount is negative [%s]" % tag, z3.IntVal(amt) < z3.IntVal(0)))

    # combined nets
    ret_rec = {m: [] for m in TERM_MONTHS}
    tu_rec = {qe: [] for qe in QUARTERS}
    rev_of = {}
    for r in all_rec:
        src = _dict(r.get("source"))
        st = src.get("type")
        amt = _int(r.get("amount"))
        if st == "reversal":
            tid = str(src.get("reverses"))
            rev_of.setdefault(tid, []).append(amt)
            tgt = by_id.get(tid)
            if tgt is None:
                continue
            tsrc = _dict(tgt.get("source"))
            if tsrc.get("type") == "retainer_fee" and tsrc.get("month") in ret_rec:
                ret_rec[tsrc.get("month")].append(amt)
            elif tsrc.get("type") == "true_up" and tsrc.get("quarter_end") in tu_rec:
                tu_rec[tsrc.get("quarter_end")].append(amt)
        elif st == "retainer_fee" and src.get("month") in ret_rec:
            ret_rec[src.get("month")].append(amt)
        elif st == "true_up" and src.get("quarter_end") in tu_rec:
            tu_rec[src.get("quarter_end")].append(amt)

    for tid, amts in rev_of.items():
        tgt = by_id.get(tid)
        tamt = _int(tgt.get("amount")) if tgt is not None else None
        if tamt is None:
            continue
        inv.append(("reversals do not exceed reversed line [%s]" % tid,
                    _zsum(amts) + z3.IntVal(tamt) >= z3.IntVal(0)))

    for m in TERM_MONTHS:
        expected = RETAINER_FEE if m <= asm else 0
        inv.append(("net retainer revenue for month equals fee earned to date [%s]" % m,
                    _zsum(ret_rec[m]) == z3.IntVal(expected)))
    for qe in QUARTERS:
        net = _zsum(tu_rec[qe])
        if qe > as_of_s:
            inv.append(("no true-up revenue before quarter end [%s]" % qe,
                        net == z3.IntVal(0)))
        else:
            inv.append(("net true-up revenue equals true-up billed [%s]" % qe,
                        net == _zsum(tu_bill[qe])))
            inv.append(("net true-up revenue within enforceable overage [%s]" % qe,
                        net <= z3.IntVal(q_amt[qe])))
            if q_over[qe] > 0:
                inv.append(("true-up revenue recognised for quarter with overage [%s]" % qe,
                            net == z3.IntVal(q_amt[qe])))

    return {"invariants": inv, "unknown": unknown}
