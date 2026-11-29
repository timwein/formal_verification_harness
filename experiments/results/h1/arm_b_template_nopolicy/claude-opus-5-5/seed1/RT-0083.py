import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Tessera Systems Integration / Pinecrest Mutual
# Retainer Services Agreement dated 2025-10-28 (no change orders on file)
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 11, 1)
TERM_END = datetime.date(2027, 4, 30)
TERM_MONTH_COUNT = 18
MONTHLY_FEE = 410000            # $4,100.00 in cents
INCLUDED_Q = 80                 # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 40                # 10 hours carry-forward cap, in quarter-hours
OVERAGE_RATE = 21500            # $215 per hour, in cents
CHANGE_ORDERS = []              # none


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _add_months(y, m, k):
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


TERM_MONTHS = []
QUARTERS = []  # list of (quarter_end_date, [months])
for _i in range(TERM_MONTH_COUNT):
    _y, _m = _add_months(TERM_START.year, TERM_START.month, _i)
    TERM_MONTHS.append("%04d-%02d" % (_y, _m))
for _q in range(0, TERM_MONTH_COUNT, 3):
    _ms = TERM_MONTHS[_q:_q + 3]
    _ly, _lm = int(_ms[-1][:4]), int(_ms[-1][5:7])
    _qe = datetime.date(_ly, _lm, calendar.monthrange(_ly, _lm)[1])
    if _qe > TERM_END:
        _qe = TERM_END
    QUARTERS.append((_qe, _ms))
QUARTER_END_STRS = [q[0].isoformat() for q in QUARTERS]


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _S(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def _lst(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    return v if isinstance(v, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}
    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    asm = _ym(as_of)
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    old_be = _lst(ledger, "billing_events")
    new_be = _lst(post, "billing_events")
    old_rec = _lst(ledger, "recognition")
    new_rec = _lst(post, "recognition")
    all_be = old_be + new_be
    all_rec = old_rec + new_rec

    # ------------------------------------------------------------------
    # Usage and overage computation from approved, billable timecards
    # ------------------------------------------------------------------
    usage = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _lst(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        key = tid if isinstance(tid, str) else id(tc)
        if key in seen_tc:
            continue
        seen_tc.add(key)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            if not _is_int(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            usage[_ym(d)] = usage.get(_ym(d), 0) + h

    month_over = {}
    carry = 0
    for m in TERM_MONTHS:
        if m > asm:
            break
        avail = INCLUDED_Q + carry
        used = usage.get(m, 0)
        month_over[m] = max(0, used - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used))

    elig_months = [m for m in TERM_MONTHS if m <= asm]
    elig_q = {}
    for qe, ms in QUARTERS:
        if qe <= as_of:
            elig_q[qe.isoformat()] = sum(month_over.get(m, 0) for m in ms)

    # ------------------------------------------------------------------
    # Unique ids
    # ------------------------------------------------------------------
    be_ids = [e.get("id") if isinstance(e, dict) else None for e in all_be]
    inv.append(("unique billing event ids", _all(
        [z3.BoolVal(isinstance(i, str))
         for i in be_ids] + [z3.IntVal(be_ids.count(i)) == z3.IntVal(1)
                             for i in set(x for x in be_ids if isinstance(x, str))])))
    rec_ids = [r.get("id") if isinstance(r, dict) else None for r in all_rec]
    inv.append(("unique recognition ids", _all(
        [z3.BoolVal(isinstance(i, str))
         for i in rec_ids] + [z3.IntVal(rec_ids.count(i)) == z3.IntVal(1)
                              for i in set(x for x in rec_ids if isinstance(x, str))])))

    # ------------------------------------------------------------------
    # New billing events: dates and permitted items
    # ------------------------------------------------------------------
    date_conds = []
    item_conds = []
    for e in new_be:
        if not isinstance(e, dict):
            date_conds.append(F)
            continue
        d = _pdate(e.get("date"))
        if d is None:
            date_conds.append(F)
        else:
            date_conds.append(z3.And(z3.BoolVal(_ym(d) == asm),
                                     z3.IntVal(d.toordinal()) <= z3.IntVal(as_of.toordinal())))
        items = e.get("items")
        if not isinstance(items, list):
            item_conds.append(F)
            continue
        for it in items:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                item_conds.append(F)
                continue
            comp = it.get("component")
            amt = it.get("amount")
            if not _is_int(amt):
                item_conds.append(F)
                continue
            if comp == "retainer_fee":
                mo = it.get("month")
                item_conds.append(z3.And(
                    z3.BoolVal(isinstance(mo, str) and mo in TERM_MONTHS and mo == asm),
                    z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
            elif comp == "true_up":
                qe = it.get("quarter_end")
                hq = it.get("hours_q")
                rate = it.get("rate")
                qd = _pdate(qe)
                if not (_is_int(hq) and _is_int(rate)) or qd is None:
                    item_conds.append(F)
                    continue
                item_conds.append(z3.And(
                    z3.BoolVal(qe in QUARTER_END_STRS and _ym(qd) == asm and qd <= as_of),
                    z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE),
                    z3.IntVal(hq) >= z3.IntVal(0),
                    z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)))
            else:
                item_conds.append(F)
    inv.append(("new billing events dated in posting month", _all(date_conds)))
    inv.append(("only retainer fee and true-up items, correct amounts and rates", _all(item_conds)))

    # ------------------------------------------------------------------
    # Billing completeness / duplicates across the whole ledger
    # ------------------------------------------------------------------
    ret_items = {}
    tu_items = {}
    for e in all_be:
        if not isinstance(e, dict) or not isinstance(e.get("items"), list):
            continue
        for it in e["items"]:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            amt = it.get("amount") if _is_int(it.get("amount")) else 0
            if it.get("component") == "retainer_fee":
                ret_items.setdefault(str(it.get("month")), []).append(amt)
            elif it.get("component") == "true_up":
                hq = it.get("hours_q") if _is_int(it.get("hours_q")) else 0
                tu_items.setdefault(str(it.get("quarter_end")), []).append((hq, amt))

    rb = []
    for m in elig_months:
        lst = ret_items.get(m, [])
        rb.append(z3.And(z3.IntVal(len(lst)) == z3.IntVal(1),
                         _S(lst) == z3.IntVal(MONTHLY_FEE)))
    for m, lst in ret_items.items():
        if m not in elig_months:
            rb.append(z3.IntVal(len(lst)) == z3.IntVal(0))
    inv.append(("retainer fee billed exactly once for each month to date", _all(rb)))

    tb = []
    for qe, oq in elig_q.items():
        lst = tu_items.get(qe, [])
        cnt = z3.IntVal(len(lst))
        tb.append(z3.And(
            cnt <= z3.IntVal(1),
            z3.Or(z3.IntVal(oq) == z3.IntVal(0), cnt == z3.IntVal(1)),
            _S([h for h, _ in lst]) == z3.IntVal(oq),
            _S([a for _, a in lst]) * 4 == z3.IntVal(oq) * z3.IntVal(OVERAGE_RATE)))
    for qe, lst in tu_items.items():
        if qe not in elig_q:
            tb.append(z3.IntVal(len(lst)) == z3.IntVal(0))
    inv.append(("quarterly true-up billed once at computed overage", _all(tb)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    by_id = {}
    for r in all_rec:
        if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] not in by_id:
            by_id[r["id"]] = r

    def key_of(r):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            return ("R", str(src.get("month")))
        if t == "true_up":
            return ("T", str(src.get("quarter_end")))
        return None

    new_conds = []
    for r in new_rec:
        if not isinstance(r, dict):
            new_conds.append(F)
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        amt = r.get("amount")
        per = r.get("period")
        if not _is_int(amt) or per != asm:
            new_conds.append(F)
            continue
        if t == "retainer_fee":
            mo = src.get("month")
            new_conds.append(z3.And(z3.BoolVal(mo == per and mo in TERM_MONTHS),
                                    z3.IntVal(amt) > z3.IntVal(0)))
        elif t == "true_up":
            qe = src.get("quarter_end")
            qd = _pdate(qe)
            new_conds.append(z3.And(
                z3.BoolVal(qe in QUARTER_END_STRS and qd is not None and _ym(qd) == per
                           and qd <= as_of),
                z3.IntVal(amt) >= z3.IntVal(0)))
        elif t == "reversal":
            new_conds.append(z3.BoolVal(True))  # checked below
        else:
            new_conds.append(F)
    inv.append(("new recognition lines are permitted types in posting period", _all(new_conds)))

    # Reversals
    rv_conds = []
    rev_targets = []
    for r in all_rec:
        if not isinstance(r, dict):
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") != "reversal":
            continue
        tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
        amt = r.get("amount")
        reason = src.get("reason")
        if tgt is None or not _is_int(amt) or not _is_int(tgt.get("amount")):
            rv_conds.append(F)
            continue
        tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
        rev_targets.append(tgt.get("id"))
        rv_conds.append(z3.And(
            z3.BoolVal(tsrc.get("type") != "reversal" and tgt is not r),
            z3.BoolVal(isinstance(reason, str) and reason.strip() != ""),
            z3.IntVal(amt) < z3.IntVal(0),
            z3.IntVal(amt) == -z3.IntVal(tgt["amount"])))
    for t in set(rev_targets):
        rv_conds.append(z3.IntVal(rev_targets.count(t)) <= z3.IntVal(1))
    inv.append(("reversals explicit, supported and exact", _all(rv_conds)))

    # Net recognition per key
    net = {}
    for r in all_rec:
        if not isinstance(r, dict) or not _is_int(r.get("amount")):
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "reversal":
            tgt = by_id.get(src.get("reverses")) if isinstance(src.get("reverses"), str) else None
            k = key_of(tgt) if isinstance(tgt, dict) else None
        else:
            k = key_of(r)
        if k is not None:
            net.setdefault(k, []).append(r["amount"])

    rr = []
    for m in elig_months:
        rr.append(_S(net.get(("R", m), [])) == z3.IntVal(MONTHLY_FEE))
    for k, lst in net.items():
        if k[0] == "R" and k[1] not in elig_months:
            rr.append(_S(lst) == z3.IntVal(0))
    inv.append(("retainer revenue recognised evenly, one fee per month to date", _all(rr)))

    tr = []
    for qe, oq in elig_q.items():
        tr.append(_S(net.get(("T", qe), [])) * 4 == z3.IntVal(oq) * z3.IntVal(OVERAGE_RATE))
    for k, lst in net.items():
        if k[0] == "T" and k[1] not in elig_q:
            tr.append(_S(lst) == z3.IntVal(0))
    inv.append(("true-up revenue equals computed quarterly overage", _all(tr)))

    # Recognition periods for all non-reversal lines must match their source period
    pc = []
    for r in all_rec:
        if not isinstance(r, dict):
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            pc.append(z3.BoolVal(r.get("period") == src.get("month")))
        elif t == "true_up":
            qd = _pdate(src.get("quarter_end"))
            pc.append(z3.BoolVal(qd is not None and r.get("period") == _ym(qd)))
    inv.append(("recognition in the period earned", _all(pc)))

    return {"invariants": inv, "unknown": unknown}
