import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Ironbridge / Larkspur
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09",
               "2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2027-03"]
MONTHLY_FEE = 680000          # $6,800 in cents
INCLUDED_Q = 120              # 30 hours per month, in quarter-hours; no carry-forward
OVERAGE_RATE = 26500          # $265 per hour, in cents
QUARTERS = {
    "2026-06-30": ["2026-04", "2026-05", "2026-06"],
    "2026-09-30": ["2026-07", "2026-08", "2026-09"],
    "2026-12-31": ["2026-10", "2026-11", "2026-12"],
    "2027-03-31": ["2027-01", "2027-02", "2027-03"],
}
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")
CHANGE_ORDERS = []            # none in this contract


def _s(x):
    return x if isinstance(x, str) else None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _d(x):
    if not isinstance(x, str) or len(x) != 10:
        return None
    try:
        return datetime.date.fromisoformat(x)
    except Exception:
        return None


def _month_end(ym):
    try:
        y, m = int(ym[0:4]), int(ym[5:7])
        return datetime.date(y, m, calendar.monthrange(y, m)[1])
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _iv(x):
    v = _i(x)
    return z3.IntVal(v if v is not None else 0)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        inv.append(("action as_of is a valid date", F))
        return {"invariants": inv, "unknown": unknown}
    cur_month = as_of.strftime("%Y-%m")
    cur_month_closed = (_month_end(cur_month) == as_of)

    # ------------------------------------------------------------------
    # Hours used per month (approved, billable time, dated on/before as_of)
    # ------------------------------------------------------------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = _s(tc.get("id"))
        if tid is not None:
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        for k, h in enumerate(_list(tc.get("hours_q"))[:7]):
            hv = _i(h)
            if hv is None or hv <= 0:
                continue
            day = ws + datetime.timedelta(days=k)
            if day > as_of or day < TERM_START or day > TERM_END:
                continue
            used[day.strftime("%Y-%m")] += hv

    def month_over(m):
        u = z3.IntVal(used[m])
        return z3.If(u > z3.IntVal(INCLUDED_Q), u - z3.IntVal(INCLUDED_Q), z3.IntVal(0))

    ov_q = {qe: z3.Sum([month_over(m) for m in ms]) for qe, ms in QUARTERS.items()}

    # ------------------------------------------------------------------
    # Billing
    # ------------------------------------------------------------------
    old_events = [e for e in _list(ledger.get("billing_events"))]
    new_events = [e for e in _list(post.get("billing_events"))]

    # unique billing event ids
    old_ids = set()
    for e in old_events:
        if isinstance(e, dict) and _s(e.get("id")) is not None:
            old_ids.add(e["id"])
    new_seen = set()
    for e in new_events:
        eid = _s(e.get("id")) if isinstance(e, dict) else None
        ok = eid is not None and eid not in old_ids and eid not in new_seen
        if eid is not None:
            new_seen.add(eid)
        inv.append(("billing event id present and unique: %s" % eid, z3.BoolVal(ok)))

    # counts across full ledger
    ret_bill_count = {m: 0 for m in TERM_MONTHS}
    tu_bill_count = {q: 0 for q in QUARTERS}
    tu_bill_hours = {q: [] for q in QUARTERS}
    for e in old_events + new_events:
        if not isinstance(e, dict):
            continue
        for it in _list(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            comp = it.get("component")
            if comp == "retainer_fee" and it.get("month") in ret_bill_count:
                ret_bill_count[it["month"]] += 1
            elif comp == "true_up" and it.get("quarter_end") in tu_bill_count:
                tu_bill_count[it["quarter_end"]] += 1
                tu_bill_hours[it["quarter_end"]].append(_iv(it.get("hours_q")))

    touched_ret_months = set()
    touched_tu_quarters = set()
    for e in new_events:
        if not isinstance(e, dict):
            inv.append(("billing event is a record", F))
            continue
        eid = e.get("id")
        ed = _d(e.get("date"))
        inv.append(("billing event %s dated on or before as_of %s" % (eid, as_of.isoformat()),
                    z3.BoolVal(ed is not None and ed <= as_of)))
        items = e.get("items")
        if not isinstance(items, list) or not items:
            inv.append(("billing event %s has items" % eid, F))
            continue
        for it in items:
            if not isinstance(it, dict):
                inv.append(("billing item is a record", F))
                continue
            cat = it.get("category")
            comp = it.get("component")
            allowed = (cat == "Miscellaneous Adjustment" and comp in ALLOWED_COMPONENTS)
            inv.append(("billing item type allowed by contract (%s/%s)" % (cat, comp),
                        z3.BoolVal(allowed)))
            if not allowed:
                continue
            amt = _i(it.get("amount"))
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in TERM_MONTHS or amt is None:
                    inv.append(("retainer fee billed for a term month with an amount", F))
                    continue
                touched_ret_months.add(m)
                me = _month_end(m)
                inv.append(("retainer fee %s amount is 6800.00" % m,
                            z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
                inv.append(("retainer fee %s invoiced on last day of month" % m,
                            z3.BoolVal(ed is not None and ed == me)))
            else:
                qe = it.get("quarter_end")
                hq = _i(it.get("hours_q"))
                rt = _i(it.get("rate"))
                if qe not in QUARTERS or amt is None or hq is None or rt is None:
                    inv.append(("true-up item has a valid quarter end, hours, rate, amount", F))
                    continue
                touched_tu_quarters.add(qe)
                inv.append(("true-up %s invoiced on last day of Contract Quarter" % qe,
                            z3.BoolVal(ed is not None and ed.isoformat() == qe)))
                inv.append(("true-up %s rate is 265.00/hour" % qe,
                            z3.IntVal(rt) == z3.IntVal(OVERAGE_RATE)))
                inv.append(("true-up %s hours equal quarter overage" % qe,
                            z3.IntVal(hq) == ov_q[qe]))
                inv.append(("true-up %s amount equals hours x rate" % qe,
                            z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rt)))

    for m in sorted(touched_ret_months):
        inv.append(("retainer fee %s billed only once" % m,
                    z3.IntVal(ret_bill_count[m]) == z3.IntVal(1)))
    for qe in sorted(touched_tu_quarters):
        inv.append(("true-up %s billed only once" % qe,
                    z3.IntVal(tu_bill_count[qe]) <= z3.IntVal(1)))

    # completeness of billing for the month being closed
    if cur_month_closed and cur_month in TERM_MONTHS:
        inv.append(("retainer fee for %s invoiced" % cur_month,
                    z3.IntVal(ret_bill_count[cur_month]) == z3.IntVal(1)))
    cur_qe = as_of.isoformat()
    if cur_qe in QUARTERS:
        hs = tu_bill_hours[cur_qe]
        billed = z3.Sum(hs) if hs else z3.IntVal(0)
        inv.append(("quarter %s overage invoiced in full" % cur_qe, billed == ov_q[cur_qe]))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    old_rec = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    new_rec_raw = _list(post.get("recognition"))
    new_rec = [r for r in new_rec_raw if isinstance(r, dict)]
    if len(new_rec) != len(new_rec_raw):
        inv.append(("recognition lines are records", F))
    all_rec = old_rec + new_rec

    by_id = {}
    for r in all_rec:
        rid = _s(r.get("id"))
        if rid is not None and rid not in by_id:
            by_id[rid] = r

    old_rids = set(_s(r.get("id")) for r in old_rec if _s(r.get("id")) is not None)
    seen_r = set()
    for r in new_rec:
        rid = _s(r.get("id"))
        ok = rid is not None and rid not in old_rids and rid not in seen_r
        if rid is not None:
            seen_r.add(rid)
        inv.append(("recognition id present and unique: %s" % rid, z3.BoolVal(ok)))

    def rtype(r):
        return _dict(r.get("source")).get("type")

    def base_of(r):
        """Return the non-reversal line a line refers to (itself or its target)."""
        if rtype(r) == "reversal":
            t = by_id.get(_dict(r.get("source")).get("reverses"))
            if t is None or rtype(t) == "reversal":
                return None
            return t
        return r

    ret_net = {m: [] for m in TERM_MONTHS}
    tu_net = {q: [] for q in QUARTERS}
    rev_of = {}
    for r in all_rec:
        b = base_of(r)
        if b is None:
            continue
        src = _dict(b.get("source"))
        a = _iv(r.get("amount"))
        if rtype(b) == "retainer_fee" and src.get("month") in ret_net:
            ret_net[src["month"]].append(a)
        elif rtype(b) == "true_up" and src.get("quarter_end") in tu_net:
            tu_net[src["quarter_end"]].append(a)
        if rtype(r) == "reversal":
            rev_of.setdefault(_s(b.get("id")), []).append(a)

    touched_rm = set()
    touched_rq = set()
    for r in new_rec:
        rid = r.get("id")
        t = rtype(r)
        src = _dict(r.get("source"))
        amt = _i(r.get("amount"))
        inv.append(("recognition source type allowed by contract (%s)" % t,
                    z3.BoolVal(t in ALLOWED_REC_TYPES)))
        inv.append(("recognition %s period is the posting month %s" % (rid, cur_month),
                    z3.BoolVal(r.get("period") == cur_month and cur_month_closed)))
        if t not in ALLOWED_REC_TYPES:
            continue
        if amt is None:
            inv.append(("recognition %s has an integer amount" % rid, F))
            continue
        if t == "retainer_fee":
            m = src.get("month")
            if m not in TERM_MONTHS:
                inv.append(("retainer revenue for a term month", F))
                continue
            touched_rm.add(m)
            inv.append(("retainer revenue %s recognised in its own month" % m,
                        z3.BoolVal(r.get("period") == m)))
            inv.append(("retainer revenue %s amount is 6800.00" % m,
                        z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in QUARTERS:
                inv.append(("true-up revenue for a Contract Quarter end", F))
                continue
            touched_rq.add(qe)
            inv.append(("true-up revenue %s recognised at quarter end" % qe,
                        z3.BoolVal(r.get("period") == qe[:7])))
            inv.append(("true-up revenue %s equals overage x 265.00" % qe,
                        z3.IntVal(amt) * 4 == ov_q[qe] * z3.IntVal(OVERAGE_RATE)))
        else:
            tgt = by_id.get(src.get("reverses"))
            reason = _s(src.get("reason"))
            ok = (tgt is not None and rtype(tgt) in ("retainer_fee", "true_up")
                  and reason is not None and reason.strip() != "")
            inv.append(("reversal %s references an existing line and states a reason" % rid,
                        z3.BoolVal(ok)))
            inv.append(("reversal %s amount is negative" % rid, z3.IntVal(amt) < 0))
            if not ok:
                continue
            tamt = _iv(tgt.get("amount"))
            revs = rev_of.get(_s(tgt.get("id")), [])
            inv.append(("reversal %s does not exceed the reversed line" % rid,
                        tamt + z3.Sum(revs) >= 0))
            tsrc = _dict(tgt.get("source"))
            if rtype(tgt) == "retainer_fee" and tsrc.get("month") in TERM_MONTHS:
                touched_rm.add(tsrc["month"])
            if rtype(tgt) == "true_up" and tsrc.get("quarter_end") in QUARTERS:
                touched_rq.add(tsrc["quarter_end"])

    if cur_month_closed and cur_month in TERM_MONTHS:
        touched_rm.add(cur_month)
    if cur_qe in QUARTERS:
        touched_rq.add(cur_qe)

    for m in sorted(touched_rm):
        vals = ret_net[m]
        net = z3.Sum(vals) if vals else z3.IntVal(0)
        if _month_end(m) <= as_of:
            inv.append(("net retainer revenue for %s is exactly 6800.00" % m,
                        net == z3.IntVal(MONTHLY_FEE)))
        else:
            inv.append(("no retainer revenue for future month %s" % m, net == z3.IntVal(0)))
    for qe in sorted(touched_rq):
        vals = tu_net[qe]
        net = z3.Sum(vals) if vals else z3.IntVal(0)
        if _d(qe) <= as_of:
            inv.append(("net true-up revenue for %s equals overage x 265.00" % qe,
                        net * 4 == ov_q[qe] * z3.IntVal(OVERAGE_RATE)))
        else:
            inv.append(("no true-up revenue before quarter end %s" % qe, net == z3.IntVal(0)))

    # cumulative revenue cannot exceed transaction price
    total = z3.Sum([_iv(r.get("amount")) for r in all_rec]) if all_rec else z3.IntVal(0)
    cap4 = z3.IntVal(4 * MONTHLY_FEE * len(TERM_MONTHS)) + \
        z3.Sum([ov_q[q] for q in QUARTERS]) * z3.IntVal(OVERAGE_RATE)
    inv.append(("cumulative revenue within transaction price", total * 4 <= cap4))

    if not inv:
        inv.append(("nothing to check", T))
    return {"invariants": inv, "unknown": unknown}
