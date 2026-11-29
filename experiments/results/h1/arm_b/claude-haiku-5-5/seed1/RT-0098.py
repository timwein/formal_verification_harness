import z3
import datetime
import calendar

# ---- Contract figures (Retainer Services Agreement, Ironbridge / Larkspur) ----
RETAINER_FEE = 680000          # $6,800 per month, in cents
INCLUDED_Q = 120               # 30 hours per month, in quarter-hours (no carry-forward)
TRUEUP_RATE = 26500            # $265 per hour, in cents per hour
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
# No Change Orders are recorded in the history supplied, so only base terms apply.


def _months():
    out = []
    y, m = 2026, 4
    for _ in range(12):
        out.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


MONTHS = _months()
QUARTERS = [MONTHS[3 * k:3 * k + 3] for k in range(4)]


def _last_day(ym):
    y, m = ym
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


QEND = [_last_day(q[-1]) for q in QUARTERS]


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ym(s):
    if not isinstance(s, str):
        return None
    try:
        d = datetime.date.fromisoformat(s + "-01")
    except Exception:
        return None
    return (d.year, d.month)


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _and(xs):
    return z3.And(xs) if xs else z3.BoolVal(True)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action date is valid", z3.BoolVal(False))], "unknown": []}
    as_of_ym = (as_of.year, as_of.month)
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    # ---- Usage from approved, billable timecards, split by calendar day ----
    usage = {m: 0 for m in MONTHS}
    pending_hours_entries = 0
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        hrs = _lst(tc.get("hours_q"))
        billable = tc.get("billable") is True
        approved = billable and tc.get("status") == "Approved"
        pending = billable and tc.get("status") in ("Saved", "Submitted")
        for i, h in enumerate(hrs[:7]):
            h = _int(h)
            if h is None:
                continue
            d = ws + datetime.timedelta(days=i)
            if not (TERM_START <= d <= TERM_END and d <= as_of):
                continue
            if approved:
                usage[(d.year, d.month)] += h
            elif pending and h > 0:
                pending_hours_entries += 1

    # Monthly overage (no carry-forward), quarterly totals
    quarter_hours = []
    for k in range(4):
        total = 0
        for m in QUARTERS[k]:
            total += max(0, usage[m] - INCLUDED_Q)
        quarter_hours.append(total)

    # ---- Parse billing events ----
    bills = _lst(ledger.get("billing_events")) + _lst(post.get("billing_events"))
    struct_problems = []
    date_problems = []
    ret_bills = {m: [] for m in MONTHS}
    tu_bills = {k: [] for k in range(4)}
    for ev in bills:
        if not isinstance(ev, dict):
            struct_problems.append("billing event not an object")
            continue
        d = _date(ev.get("date"))
        if d is None or d > as_of:
            date_problems.append("billing event date missing or after as_of")
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                struct_problems.append("billing item not an object")
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                struct_problems.append("unsupported billing category")
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                m = _ym(it.get("month"))
                if m not in ret_bills:
                    struct_problems.append("retainer item for month outside term")
                    continue
                ret_bills[m].append((d, _int(it.get("amount"))))
            elif comp == "true_up":
                qe = _date(it.get("quarter_end"))
                if qe is None or qe not in QEND:
                    struct_problems.append("true-up quarter_end is not a contract quarter end")
                    continue
                k = QEND.index(qe)
                tu_bills[k].append((d, _int(it.get("hours_q")),
                                    _int(it.get("rate")), _int(it.get("amount"))))
            else:
                struct_problems.append("unsupported billing component")

    # ---- Parse recognition lines ----
    rec_struct_problems = []
    period_problems = []
    by_id = {}
    id_counts = {}
    reversals = []
    group = {}
    for ln in _lst(ledger.get("recognition")) + _lst(post.get("recognition")):
        if not isinstance(ln, dict):
            rec_struct_problems.append("recognition line not an object")
            continue
        rid = ln.get("id")
        id_counts[rid] = id_counts.get(rid, 0) + 1
        per = _ym(ln.get("period"))
        amt = _int(ln.get("amount"))
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        stype = src.get("type")
        if per is None or per > as_of_ym:
            period_problems.append("recognition period missing or after as_of month")
        if amt is None:
            rec_struct_problems.append("recognition amount not an integer")
        if stype == "reversal":
            reversals.append({"id": rid, "amount": amt, "reverses": src.get("reverses"),
                              "reason": src.get("reason"), "period": per})
            if rid is not None:
                by_id.setdefault(rid, {"key": None, "amount": amt, "rev": True})
            continue
        key = None
        if stype == "retainer_fee":
            m = _ym(src.get("month"))
            if m not in ret_bills or per != m:
                rec_struct_problems.append("retainer recognition month mismatch")
            else:
                key = ("R", m)
        elif stype == "true_up":
            qe = _date(src.get("quarter_end"))
            if qe is None or qe not in QEND:
                rec_struct_problems.append("true-up recognition quarter_end invalid")
            else:
                k = QEND.index(qe)
                if per != QUARTERS[k][-1]:
                    rec_struct_problems.append("true-up recognised outside final month")
                else:
                    key = ("T", k)
        else:
            rec_struct_problems.append("unsupported recognition source")
        if rid is not None:
            by_id[rid] = {"key": key, "amount": amt, "rev": False}
        if key is not None and amt is not None:
            group[key] = group.get(key, 0) + amt

    rev_problems = []
    for rid, c in id_counts.items():
        if c > 1:
            rev_problems.append("duplicate recognition line id")
    rev_targets = {}
    for r in reversals:
        tgt = by_id.get(r["reverses"]) if r["reverses"] is not None else None
        if tgt is None or tgt["rev"]:
            rev_problems.append("reversal does not reverse an existing original line")
            continue
        if r["amount"] is None or tgt["amount"] is None or r["amount"] != -tgt["amount"]:
            rev_problems.append("reversal amount is not the negative of the reversed line")
        reason = r["reason"]
        if not (isinstance(reason, str) and reason.strip()):
            rev_problems.append("reversal has no reason")
        rev_targets[r["reverses"]] = rev_targets.get(r["reverses"], 0) + 1
        if rev_targets[r["reverses"]] > 1:
            rev_problems.append("line reversed more than once")
        if tgt["key"] is not None and r["amount"] is not None:
            group[tgt["key"]] = group.get(tgt["key"], 0) + r["amount"]

    # ---- Build invariants ----
    invariants = []

    invariants.append(("billing and recognition entries are contract items",
                       z3.BoolVal(not struct_problems and not rec_struct_problems)))
    invariants.append(("billing dates not after as_of", z3.BoolVal(not date_problems)))
    invariants.append(("recognition periods not after as_of month",
                       z3.BoolVal(not period_problems)))

    # Retainer billing: one fee per month, invoiced on month end, none early
    ret_count = []
    ret_amt = []
    for m in MONTHS:
        due = _last_day(m) <= as_of
        entries = ret_bills[m]
        ret_count.append(z3.IntVal(len(entries)) == z3.IntVal(1 if due else 0))
        for (d, amt) in entries:
            if amt is None or d is None:
                ret_amt.append(z3.BoolVal(False))
            else:
                ret_amt.append(z3.And(z3.IntVal(amt) == z3.IntVal(RETAINER_FEE),
                                      z3.BoolVal(d == _last_day(m))))
    invariants.append(("retainer billed once per due month, none early", _and(ret_count)))
    invariants.append(("retainer invoice amount and date", _and(ret_amt)))

    # True-up billing: once per completed quarter, from approved overage hours
    tu_ok = []
    for k in range(4):
        qe = QEND[k]
        due = qe <= as_of
        hours = quarter_hours[k]
        entries = tu_bills[k]
        count = z3.IntVal(len(entries))

        def entry_ok(e, hours=hours, qe=qe):
            d, hq, rate, amt = e
            if d is None or hq is None or rate is None or amt is None:
                return z3.BoolVal(False)
            return z3.And(
                z3.IntVal(hq) == z3.IntVal(hours),
                z3.IntVal(rate) == z3.IntVal(TRUEUP_RATE),
                z3.IntVal(amt) == z3.IntVal(hours) * z3.IntVal(TRUEUP_RATE) / z3.IntVal(4),
                z3.BoolVal(d == qe),
            )

        if not due:
            tu_ok.append(count == z3.IntVal(0))
        elif hours > 0:
            exprs = [count == z3.IntVal(1)]
            if entries:
                exprs.append(entry_ok(entries[0]))
            else:
                exprs.append(z3.BoolVal(False))
            tu_ok.append(z3.And(exprs))
        else:
            e0 = entry_ok(entries[0]) if entries else z3.BoolVal(False)
            tu_ok.append(z3.Or(count == z3.IntVal(0),
                               z3.And(count == z3.IntVal(1), e0)))
    invariants.append(("true-up billed once per completed quarter, correct", _and(tu_ok)))

    # Recognition net per group (reversals counted against their originals)
    ret_net = []
    for m in MONTHS:
        due = _last_day(m) <= as_of
        expected = RETAINER_FEE if due else 0
        ret_net.append(z3.IntVal(group.get(("R", m), 0)) == z3.IntVal(expected))
    invariants.append(("retainer recognised per month, net", _and(ret_net)))

    tu_net = []
    for k in range(4):
        due = QEND[k] <= as_of
        hours = quarter_hours[k]
        expected_expr = (z3.IntVal(hours) * z3.IntVal(TRUEUP_RATE) / z3.IntVal(4)
                         if due else z3.IntVal(0))
        tu_net.append(z3.IntVal(group.get(("T", k), 0)) == expected_expr)
    invariants.append(("true-up recognised per quarter in final month, net", _and(tu_net)))

    invariants.append(("reversals explicit, matched and not repeated",
                       z3.BoolVal(not rev_problems)))

    unknown = []
    if pending_hours_entries > 0:
        unknown.append("billable timecards Saved or Submitted but not Approved fall in the "
                       "term through as_of; the contract does not decide whether such hours "
                       "count as used toward the monthly allowance or overage")

    return {"invariants": invariants, "unknown": unknown}
