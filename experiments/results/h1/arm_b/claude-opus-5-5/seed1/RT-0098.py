import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Revenue Operations Advisory
# Provider: Ironbridge Professional Services, LLC
# Client:   Larkspur Medical Devices, Inc.   Agreement date: 2026-03-02
# No change orders are recorded for this contract.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
MONTHLY_FEE = 680000            # $6,800.00 in cents
INCLUDED_Q = 30 * 4             # 30 hours per calendar month, in quarter-hours
OVERAGE_RATE = 26500            # $265 per hour, in cents
ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")


def _term_months():
    out = []
    y, m = TERM_START.year, TERM_START.month
    while (y, m) <= (TERM_END.year, TERM_END.month):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


TERM_MONTHS = _term_months()


def _month_end(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _quarters():
    qs = []
    for i in range(0, len(TERM_MONTHS), 3):
        months = TERM_MONTHS[i:i + 3]
        qs.append((_month_end(months[-1]).isoformat(), months))
    return qs


QUARTERS = _quarters()                 # [(quarter_end 'YYYY-MM-DD', [months])]
QUARTER_ENDS = {qe: ms for qe, ms in QUARTERS}


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _S(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _all(conds):
    conds = [c for c in conds]
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


T = z3.BoolVal(True)
F = z3.BoolVal(False)


def _eq(a, b):
    if a is None or b is None:
        return F
    return z3.IntVal(a) == z3.IntVal(b)


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well_formed_input", F)], "unknown": []}


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _date(action.get("as_of"))
    inv = []

    if as_of is None:
        return {"invariants": [("valid_as_of", F)], "unknown": []}
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)
    as_of_is_month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]

    old_events = [e for e in _list(ledger.get("billing_events")) if isinstance(e, dict)]
    new_events_raw = _list(post.get("billing_events"))
    old_lines = [l for l in _list(ledger.get("recognition")) if isinstance(l, dict)]
    new_lines_raw = _list(post.get("recognition"))

    wellformed = []
    new_events = []
    for e in new_events_raw:
        if isinstance(e, dict) and isinstance(e.get("items", []), list):
            new_events.append(e)
        else:
            wellformed.append(F)
    new_lines = []
    for l in new_lines_raw:
        if isinstance(l, dict) and isinstance(l.get("source"), dict) and _int(l.get("amount")) is not None:
            new_lines.append(l)
        else:
            wellformed.append(F)
    inv.append(("well_formed_postings", _all(wellformed)))

    # ------------------------------------------------------------------
    # Hours used per month: Approved, billable timecards, work dated within
    # the Term and on or before as_of. Duplicate timecard ids counted once.
    # ------------------------------------------------------------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        for i, h in enumerate(_list(tc.get("hours_q"))[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used["%04d-%02d" % (d.year, d.month)] += h

    def overage_q(qe):
        return sum(max(0, used[m] - INCLUDED_Q) for m in QUARTER_ENDS[qe])

    # ------------------------------------------------------------------
    # Unique ids
    # ------------------------------------------------------------------
    be_ids = [e.get("id") for e in old_events + new_events]
    rt_ids = [l.get("id") for l in old_lines + new_lines]
    uniq = (len(be_ids) == len(set(map(repr, be_ids)))
            and len(rt_ids) == len(set(map(repr, rt_ids)))
            and all(i is not None for i in be_ids + rt_ids))
    inv.append(("unique_posting_ids", T if uniq else F))

    # ------------------------------------------------------------------
    # New billing events: dated on as_of (a month end), only allowed items
    # ------------------------------------------------------------------
    date_conds = []
    allowed_conds = []
    retainer_item_conds = []
    trueup_item_conds = []
    for e in new_events:
        ed = _date(e.get("date"))
        date_conds.append(T if (ed is not None and ed == as_of and as_of_is_month_end) else F)
        for it in _list(e.get("items")):
            if not isinstance(it, dict):
                allowed_conds.append(F)
                continue
            ok = (it.get("category") == "Miscellaneous Adjustment"
                  and it.get("component") in ALLOWED_COMPONENTS)
            allowed_conds.append(T if ok else F)
            if not ok:
                continue
            amt = _int(it.get("amount"))
            if it.get("component") == "retainer_fee":
                mo = it.get("month")
                if not isinstance(mo, str) or mo not in TERM_MONTHS or ed is None:
                    retainer_item_conds.append(F)
                    continue
                retainer_item_conds.append(_all([
                    _eq(amt, MONTHLY_FEE),
                    T if _month_end(mo) == ed else F,
                ]))
            else:
                qe = it.get("quarter_end")
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                if not isinstance(qe, str) or qe not in QUARTER_ENDS or ed is None \
                        or hq is None or rate is None or amt is None:
                    trueup_item_conds.append(F)
                    continue
                trueup_item_conds.append(_all([
                    T if _date(qe) == ed else F,
                    z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE),
                    z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(OVERAGE_RATE),
                    z3.IntVal(hq) == z3.IntVal(overage_q(qe)),
                ]))
    inv.append(("billing_event_dated_at_month_end_as_of", _all(date_conds)))
    inv.append(("only_retainer_and_true_up_billing", _all(allowed_conds)))
    inv.append(("retainer_fee_amount_and_month", _all(retainer_item_conds)))
    inv.append(("true_up_hours_rate_amount", _all(trueup_item_conds)))

    # ------------------------------------------------------------------
    # Combined billing: retainer once per term month, all due months billed
    # ------------------------------------------------------------------
    ret_billed = {}
    tu_billed = {}
    tu_hours = {}
    for e in old_events + new_events:
        for it in _list(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            if it.get("component") == "retainer_fee":
                mo = it.get("month")
                if isinstance(mo, str):
                    ret_billed.setdefault(mo, []).append(amt)
            elif it.get("component") == "true_up":
                qe = it.get("quarter_end")
                if isinstance(qe, str):
                    tu_billed.setdefault(qe, []).append(amt)
                    h = _int(it.get("hours_q"))
                    tu_hours.setdefault(qe, []).append(h if h is not None else 0)

    once = []
    for mo, amts in ret_billed.items():
        once.append(z3.IntVal(len(amts)) <= z3.IntVal(1))
        if mo not in TERM_MONTHS:
            once.append(F)
    inv.append(("retainer_billed_at_most_once_per_month", _all(once)))

    due_months = [m for m in TERM_MONTHS if _month_end(m) <= as_of]
    complete = []
    for m in due_months:
        complete.append(_S(ret_billed.get(m, [])) == z3.IntVal(MONTHLY_FEE))
    inv.append(("retainer_billed_every_month_to_date", _all(complete)))

    tu_once = []
    for qe, amts in tu_billed.items():
        tu_once.append(z3.IntVal(len(amts)) <= z3.IntVal(1))
        if qe not in QUARTER_ENDS:
            tu_once.append(F)
    inv.append(("true_up_billed_at_most_once_per_quarter", _all(tu_once)))

    tu_complete = []
    if as_of.isoformat() in QUARTER_ENDS:
        qe = as_of.isoformat()
        tu_complete.append(_S(tu_hours.get(qe, [])) == z3.IntVal(overage_q(qe)))
    inv.append(("quarter_overage_billed_at_quarter_end", _all(tu_complete)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    all_lines = old_lines + new_lines
    by_id = {}
    for l in all_lines:
        lid = l.get("id")
        if lid is not None and repr(lid) not in by_id:
            by_id[repr(lid)] = l

    def key_of(line, depth=0):
        src = _dict(line.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            return ("R", src.get("month"))
        if t == "true_up":
            return ("T", src.get("quarter_end"))
        if t == "reversal" and depth == 0:
            tgt = by_id.get(repr(src.get("reverses")))
            if tgt is not None:
                return key_of(tgt, 1)
        return ("X", None)

    src_conds = []
    period_conds = []
    line_conds = []
    rev_conds = []
    for l in new_lines:
        src = _dict(l.get("source"))
        t = src.get("type")
        amt = _int(l.get("amount"))
        period_conds.append(T if l.get("period") == as_of_period and as_of_is_month_end else F)
        src_conds.append(T if t in ALLOWED_SOURCES else F)
        if t == "retainer_fee":
            mo = src.get("month")
            line_conds.append(_all([
                T if (isinstance(mo, str) and mo in TERM_MONTHS and l.get("period") == mo) else F,
                _eq(amt, MONTHLY_FEE),
            ]))
        elif t == "true_up":
            qe = src.get("quarter_end")
            ok = (isinstance(qe, str) and qe in QUARTER_ENDS
                  and _date(qe) <= as_of and l.get("period") == qe[:7])
            line_conds.append(T if ok else F)
        elif t == "reversal":
            tgt = by_id.get(repr(src.get("reverses")))
            reason = src.get("reason")
            if tgt is None or _dict(tgt.get("source")).get("type") == "reversal" \
                    or _int(tgt.get("amount")) is None or amt is None \
                    or not (isinstance(reason, str) and reason.strip()):
                rev_conds.append(F)
            else:
                rev_conds.append(z3.IntVal(amt) == -z3.IntVal(_int(tgt.get("amount"))))
                rev_conds.append(z3.IntVal(amt) < z3.IntVal(0))
    # no line reversed more than once
    rev_count = {}
    for l in all_lines:
        src = _dict(l.get("source"))
        if src.get("type") == "reversal":
            k = repr(src.get("reverses"))
            rev_count[k] = rev_count.get(k, 0) + 1
    for k, c in rev_count.items():
        rev_conds.append(z3.IntVal(c) <= z3.IntVal(1))

    inv.append(("recognition_source_allowed", _all(src_conds)))
    inv.append(("recognition_in_as_of_period", _all(period_conds)))
    inv.append(("recognition_line_terms", _all(line_conds)))
    inv.append(("reversal_explicit_and_supported", _all(rev_conds)))

    rec_net = {}
    for l in all_lines:
        amt = _int(l.get("amount"))
        if amt is None:
            continue
        rec_net.setdefault(key_of(l), []).append(amt)

    ret_rec = []
    for m in TERM_MONTHS:
        target = MONTHLY_FEE if _month_end(m) <= as_of else 0
        ret_rec.append(_S(rec_net.get(("R", m), [])) == z3.IntVal(target))
    for k, amts in rec_net.items():
        if k[0] == "R" and k[1] not in TERM_MONTHS:
            ret_rec.append(_S(amts) == z3.IntVal(0))
    inv.append(("retainer_revenue_earned_each_month", _all(ret_rec)))

    tu_rec = []
    tu_keys = set(qe for qe in tu_billed) | set(k[1] for k in rec_net if k[0] == "T")
    for qe in tu_keys:
        tu_rec.append(_S(rec_net.get(("T", qe), [])) == _S(tu_billed.get(qe, [])))
    inv.append(("true_up_revenue_matches_billing", _all(tu_rec)))

    new_x = [l for l in new_lines if key_of(l)[0] == "X"]
    inv.append(("no_revenue_without_contract_basis", T if not new_x else F))

    return {"invariants": inv, "unknown": []}
