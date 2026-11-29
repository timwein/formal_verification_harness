import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---------------------------------------------------------------------------
# Contract figures (Retainer Services Agreement, Exhibit A, Change Order No. 1)
# ---------------------------------------------------------------------------
COMMENCEMENT = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2028, 1, 31)
FEE_BASE = 560000                      # $5,600 per month (Item 1)
FEE_CO1 = 580000                       # $5,800 per month from 2027-02-01 (CO-1, s.2)
CO1_EFFECTIVE = datetime.date(2027, 2, 1)
INCLUDED_HOURS_PER_MONTH_Q = 160       # 40 hours (Item 2), in quarter-hours
INCLUDED_HOURS_PER_QUARTER_Q = 480     # 3 months x 160
CARRY_CAP_Q = 80                       # 20 hours (Item 3), in quarter-hours
OVERAGE_RATE = 16000                   # $160 per hour, cents (Item 4)
N_QUARTERS = 8
RETAINER_CATEGORY = "Miscellaneous Adjustment"
RETAINER_COMPONENT = "retainer_fee"
TRUEUP_COMPONENT = "true_up"
ALLOWED_REC_SOURCES = ("retainer_fee", "true_up", "reversal")

_T0 = 2026 * 12 + 1          # February 2026 (month index)
_T1 = 2028 * 12 + 0          # January 2028 (month index)
_CO1_MI = 2027 * 12 + 1      # February 2027


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _lst(x):
    return x if isinstance(x, list) else []


def _pdate(s):
    if not isinstance(s, str):
        return None
    try:
        d = datetime.date.fromisoformat(s)
    except Exception:
        return None
    return d if d.isoformat() == s else None


def _mstr(mi):
    return f"{mi // 12:04d}-{mi % 12 + 1:02d}"


def _pmonth(s):
    if not isinstance(s, str):
        return None
    try:
        y, m = s.split("-")
        mi = int(y) * 12 + int(m) - 1
    except Exception:
        return None
    return mi if _mstr(mi) == s else None


def _mi_of(d):
    return d.year * 12 + d.month - 1


def _fee(mi):
    return FEE_CO1 if mi >= _CO1_MI else FEE_BASE


def _quarter(k):
    s = _T0 + 3 * k
    e = s + 2
    y1, m1 = divmod(s, 12)
    y2, m2 = divmod(e, 12)
    first = datetime.date(y1, m1 + 1, 1)
    last = datetime.date(y2, m2 + 1, calendar.monthrange(y2, m2 + 1)[1])
    return s, e, first, last


def _quarter_index_for_end(qe):
    for k in range(N_QUARTERS):
        if _quarter(k)[3] == qe:
            return k
    return None


def _conj(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


def _used_days(history, as_of):
    usage = collections.defaultdict(int)
    for tc in _lst(history.get("timecards")):
        try:
            if not isinstance(tc, dict):
                continue
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = _pdate(tc.get("week_start"))
            hq = tc.get("hours_q")
            if ws is None or not isinstance(hq, list):
                continue
            for i, h in enumerate(hq):
                if not _is_int(h):
                    continue
                d = ws + datetime.timedelta(days=i)
                if d <= as_of:
                    usage[d] += h
        except Exception:
            continue
    return usage


def _quarter_model(usage, as_of):
    """Quarter-level true-up model for quarters that have ended by as_of."""
    out = {}
    carry = 0
    for k in range(N_QUARTERS):
        _, _, first, last = _quarter(k)
        if last > as_of:
            break
        used = sum(h for d, h in usage.items() if first <= d <= last)
        over = max(0, used - INCLUDED_HOURS_PER_QUARTER_Q - carry)
        carry_out = min(CARRY_CAP_Q, max(0, carry + INCLUDED_HOURS_PER_QUARTER_Q - used))
        out[k] = {"used": used, "over": over, "carry_in": carry}
        carry = carry_out
    return out


def _bill_kind(it):
    if not isinstance(it, dict):
        return None
    if it.get("category") != RETAINER_CATEGORY:
        return None
    comp = it.get("component")
    if comp in (RETAINER_COMPONENT, TRUEUP_COMPONENT):
        return comp
    return None


def _rec_kind(ln):
    if not isinstance(ln, dict):
        return None
    src = ln.get("source")
    if not isinstance(src, dict):
        return None
    t = src.get("type")
    return t if t in ALLOWED_REC_SOURCES else None


def _line_key(ln):
    kind = _rec_kind(ln)
    src = ln.get("source")
    if kind == RETAINER_COMPONENT:
        m = src.get("month")
        return ("R", m) if _pmonth(m) is not None else None
    if kind == TRUEUP_COMPONENT:
        qe = _pdate(src.get("quarter_end"))
        if qe is None or _quarter_index_for_end(qe) is None:
            return None
        return ("T", qe.isoformat())
    return None


def _zsum(vals):
    t = z3.IntVal(0)
    for v in vals:
        t = t + z3.IntVal(v)
    return t


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid", z3.BoolVal(False))], "unknown": []}
    as_of_mi = _mi_of(as_of)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    events = _lst(ledger.get("billing_events")) + _lst(post.get("billing_events"))
    recs = _lst(ledger.get("recognition")) + _lst(post.get("recognition"))

    usage = _used_days(history, as_of)
    qmodel = _quarter_model(usage, as_of)

    # ---- flatten billing items ------------------------------------------
    bad_kind = 0
    bill = []
    ev_ids = []
    for ev in events:
        if not isinstance(ev, dict):
            bad_kind += 1
            continue
        ev_ids.append(repr(ev.get("id")))
        evd = _pdate(ev.get("date"))
        for it in _lst(ev.get("items")):
            bill.append((evd, it))
            if _bill_kind(it) is None:
                bad_kind += 1

    for ln in recs:
        if _rec_kind(ln) is None:
            bad_kind += 1

    rec_ids = [repr(ln.get("id")) for ln in recs if isinstance(ln, dict)]

    def _dups(ids):
        c = collections.Counter(ids)
        return sum(v - 1 for v in c.values() if v > 1)

    invariants = []

    # 1. Only contract-permitted kinds of entry.
    invariants.append(("permitted_entry_kinds",
                       z3.BoolVal(bad_kind == 0)))

    # 2. No duplicated identifiers.
    invariants.append(("unique_billing_event_ids",
                       z3.BoolVal(_dups(ev_ids) == 0)))
    invariants.append(("unique_recognition_line_ids",
                       z3.BoolVal(_dups(rec_ids) == 0)))

    # ---- billing item expressions ----------------------------------------
    ret_items = [(evd, it) for evd, it in bill if _bill_kind(it) == RETAINER_COMPONENT]
    tu_items = [(evd, it) for evd, it in bill if _bill_kind(it) == TRUEUP_COMPONENT]

    def _ret_expr(evd, it):
        mi = _pmonth(it.get("month"))
        amt = it.get("amount")
        if mi is None or evd is None or not _is_int(amt):
            return z3.BoolVal(False)
        return z3.And(
            z3.IntVal(amt) == z3.IntVal(_fee(mi)),
            z3.BoolVal(_T0 <= mi <= _T1),
            z3.BoolVal(mi <= as_of_mi),
            z3.BoolVal(_mi_of(evd) == mi),
            z3.BoolVal(evd <= as_of),
        )

    def _tu_expr(evd, it):
        qe = _pdate(it.get("quarter_end"))
        hq = it.get("hours_q")
        rate = it.get("rate")
        amt = it.get("amount")
        if qe is None or evd is None or not (_is_int(hq) and _is_int(rate) and _is_int(amt)):
            return z3.BoolVal(False)
        k = _quarter_index_for_end(qe)
        if k is None:
            return z3.BoolVal(False)
        return z3.And(
            z3.IntVal(4) * z3.IntVal(amt) == z3.IntVal(hq) * z3.IntVal(rate),
            z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE),
            z3.BoolVal(hq >= 0),
            z3.BoolVal(qe <= as_of),
            z3.BoolVal(evd == qe),
        )

    # 4. Each permitted billing item is well formed.
    item_exprs = [_ret_expr(evd, it) for evd, it in ret_items] + \
                 [_tu_expr(evd, it) for evd, it in tu_items]
    invariants.append(("billing_items_well_formed", _conj(item_exprs)))

    # 5. Retainer billed exactly once per month at the fee in force.
    ret_month_exprs = []
    for mi in range(_T0, _T1 + 1):
        exp = _fee(mi) if mi <= as_of_mi else 0
        tot = z3.IntVal(0)
        for evd, it in ret_items:
            if _pmonth(it.get("month")) == mi and _is_int(it.get("amount")):
                tot = tot + z3.IntVal(it["amount"])
        ret_month_exprs.append(tot == z3.IntVal(exp))
    invariants.append(("retainer_billed_per_month", _conj(ret_month_exprs)))

    # 6. True-up billed once per quarter, equal to the quarter's overage.
    tu_exprs = []
    for k in range(N_QUARTERS):
        _, _, _, last = _quarter(k)
        over = qmodel[k]["over"] if k in qmodel else 0
        amt_tot = z3.IntVal(0)
        hrs_tot = z3.IntVal(0)
        for evd, it in tu_items:
            if _pdate(it.get("quarter_end")) == last:
                if _is_int(it.get("amount")):
                    amt_tot = amt_tot + z3.IntVal(it["amount"])
                if _is_int(it.get("hours_q")):
                    hrs_tot = hrs_tot + z3.IntVal(it["hours_q"])
        tu_exprs.append(z3.And(
            amt_tot == z3.IntVal(over * OVERAGE_RATE // 4),
            hrs_tot == z3.IntVal(over),
        ))
    invariants.append(("trueup_billed_per_quarter", _conj(tu_exprs)))

    # ---- recognition -----------------------------------------------------
    nonrev = [ln for ln in recs if _rec_kind(ln) in (RETAINER_COMPONENT, TRUEUP_COMPONENT)]
    rev = [ln for ln in recs if _rec_kind(ln) == "reversal"]
    byid = {}
    for ln in nonrev:
        byid[repr(ln.get("id"))] = ln

    # 7. Non-reversal lines well formed.
    rec_exprs = []
    for ln in nonrev:
        per = _pmonth(ln.get("period"))
        amt = ln.get("amount")
        key = _line_key(ln)
        if per is None or not _is_int(amt) or key is None:
            rec_exprs.append(z3.BoolVal(False))
            continue
        conds = [z3.BoolVal(per <= as_of_mi), z3.BoolVal(_T0 <= per <= _T1 + 0)]
        if _rec_kind(ln) == TRUEUP_COMPONENT:
            qe = _pdate(ln["source"].get("quarter_end"))
            conds.append(z3.BoolVal(_quarter_index_for_end(qe) is not None))
        rec_exprs.append(_conj(conds))
    invariants.append(("recognition_lines_well_formed", _conj(rec_exprs)))

    # 8. Reversals refer to existing lines, are negative, carry a reason,
    #    and never reverse more than the original.
    rev_exprs = []
    rev_by_ref = collections.defaultdict(list)
    for ln in rev:
        ref = repr(ln.get("reverses"))
        orig = byid.get(ref)
        amt = ln.get("amount")
        reason = ln.get("reason")
        per = _pmonth(ln.get("period"))
        if orig is None or not _is_int(amt) or not isinstance(reason, str) or not reason.strip() \
                or per is None:
            rev_exprs.append(z3.BoolVal(False))
            continue
        rev_by_ref[ref].append(amt)
        rev_exprs.append(z3.And(
            z3.IntVal(amt) < z3.IntVal(0),
            z3.BoolVal(per <= as_of_mi),
        ))
    for ref, amts in rev_by_ref.items():
        orig = byid[ref]
        oamt = orig.get("amount")
        if not _is_int(oamt):
            rev_exprs.append(z3.BoolVal(False))
            continue
        total = _zsum(amts)
        rev_exprs.append(z3.And(
            total >= z3.IntVal(-oamt),
            total <= z3.IntVal(0),
        ))
    invariants.append(("reversals_valid", _conj(rev_exprs)))

    # ---- net recognition per (key, period) ---------------------------------
    net = collections.defaultdict(int)
    for ln in nonrev:
        key = _line_key(ln)
        per = _pmonth(ln.get("period"))
        amt = ln.get("amount")
        if key is None or per is None or not _is_int(amt):
            continue
        net[(key, per)] += amt
    for ln in rev:
        orig = byid.get(repr(ln.get("reverses")))
        amt = ln.get("amount")
        if orig is None or not _is_int(amt):
            continue
        key = _line_key(orig)
        per = _pmonth(orig.get("period"))
        if key is None or per is None:
            continue
        net[(key, per)] += amt

    expected = {}
    for mi in range(_T0, _T1 + 1):
        expected[(("R", _mstr(mi)), mi)] = _fee(mi) if mi <= as_of_mi else 0
    for k in range(N_QUARTERS):
        _, e, _, last = _quarter(k)
        over = qmodel[k]["over"] if k in qmodel else 0
        expected[(("T", last.isoformat()), e)] = over * OVERAGE_RATE // 4

    # 9. Each earned amount is recognised exactly in its earning month.
    exp_exprs = [z3.IntVal(net.get(b, 0)) == z3.IntVal(v) for b, v in expected.items()]
    invariants.append(("recognition_expected_by_key_and_month", _conj(exp_exprs)))

    # 10. Nothing recognised outside an earned key/month (no early, late,
    #     duplicate, misplaced or unsupported revenue).
    unexp = [z3.IntVal(v) == z3.IntVal(0) for b, v in net.items() if b not in expected]
    invariants.append(("recognition_no_unearned_or_misplaced", _conj(unexp)))

    return {"invariants": invariants, "unknown": []}
