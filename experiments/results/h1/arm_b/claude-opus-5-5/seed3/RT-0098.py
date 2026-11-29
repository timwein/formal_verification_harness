import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Revenue Operations Advisory
# Provider: Ironbridge Professional Services, LLC
# Client: Larkspur Medical Devices, Inc.  Agreement date 2026-03-02
# No change orders on file.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
MONTHLY_FEE = 680000            # $6,800.00 in cents
INCLUDED_Q = 120                # 30 hours per month, in quarter-hours
CARRY_FORWARD = False           # unused hours expire monthly
OVERAGE_RATE = 26500            # $265 per hour, in cents

TERM_MONTHS = []
_y, _m = TERM_START.year, TERM_START.month
while (_y, _m) <= (TERM_END.year, TERM_END.month):
    TERM_MONTHS.append((_y, _m))
    _m += 1
    if _m > 12:
        _m = 1
        _y += 1

# Contract Quarters: successive three-month periods from the start of the Term
QUARTERS = []
for _i in range(0, len(TERM_MONTHS), 3):
    _ms = TERM_MONTHS[_i:_i + 3]
    _ly, _lm = _ms[-1]
    _qe = datetime.date(_ly, _lm, calendar.monthrange(_ly, _lm)[1])
    if _qe > TERM_END:
        _qe = TERM_END
    QUARTERS.append((_qe.isoformat(), _ms))
QUARTER_MONTHS = {qe: ms for qe, ms in QUARTERS}

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")


def _int(x):
    return x if type(x) is int else None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if not (1 <= m <= 12):
        return None
    return (y, m)


def _last_day(ym):
    y, m = ym
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _conj(lst):
    lst = [x for x in lst]
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(*[z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_m = (as_of.year, as_of.month)

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    old_events = [e for e in _lst(ledger, "billing_events") if isinstance(e, dict)]
    old_lines = [r for r in _lst(ledger, "recognition") if isinstance(r, dict)]
    raw_new_events = _lst(post, "billing_events")
    raw_new_lines = _lst(post, "recognition")
    wellformed = []
    new_events = []
    for e in raw_new_events:
        if isinstance(e, dict):
            new_events.append(e)
        else:
            wellformed.append(F)
    new_lines = []
    for r in raw_new_lines:
        if isinstance(r, dict):
            new_lines.append(r)
        else:
            wellformed.append(F)

    # ---------------- hours used per month (facts dated <= as_of) ----------
    used = defaultdict(int)
    seen_tc = set()
    for tc in _lst(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if isinstance(tid, str):
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved":
            continue
        if tc.get("billable", True) is False:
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
            if d > as_of:
                continue
            if TERM_START <= d <= TERM_END:
                used[(d.year, d.month)] += h

    def overage_q(qe):
        return sum(max(0, used[m] - INCLUDED_Q) for m in QUARTER_MONTHS.get(qe, []))

    # ---------------- unique ids ----------------
    old_be_ids = set(e.get("id") for e in old_events)
    old_rl_ids = set(r.get("id") for r in old_lines)
    ids_ok = []
    seen = set()
    for e in new_events:
        i = e.get("id")
        ids_ok.append(z3.BoolVal(isinstance(i, str) and i not in old_be_ids and i not in seen))
        seen.add(i)
    seen = set()
    for r in new_lines:
        i = r.get("id")
        ids_ok.append(z3.BoolVal(isinstance(i, str) and i not in old_rl_ids and i not in seen))
        seen.add(i)
    inv.append(("unique posting ids", _conj(ids_ok)))

    # ---------------- new billing items ----------------
    allowed = []
    ev_timing = []
    ret_amt = []
    ret_timing = []
    tu_hours = []
    tu_rate = []
    tu_amount = []
    tu_timing = []
    for e in new_events:
        ed = _date(e.get("date"))
        if ed is None:
            ev_timing.append(F)
        else:
            ev_timing.append(z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal()))
        items = e.get("items")
        if not isinstance(items, list):
            wellformed.append(F)
            continue
        for it in items:
            if not isinstance(it, dict):
                wellformed.append(F)
                continue
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ALLOWED_COMPONENTS:
                allowed.append(F)
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                wellformed.append(F)
                continue
            if comp == "retainer_fee":
                ym = _month(it.get("month"))
                ret_amt.append(z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE))
                if ym is None or ym not in TERM_MONTHS or ed is None:
                    ret_timing.append(F)
                else:
                    ret_timing.append(z3.IntVal(ed.toordinal()) ==
                                      z3.IntVal(_last_day(ym).toordinal()))
            else:
                qe = it.get("quarter_end")
                hq = _int(it.get("hours_q"))
                rt = _int(it.get("rate"))
                if not isinstance(qe, str) or qe not in QUARTER_MONTHS or ed is None:
                    tu_timing.append(F)
                    continue
                tu_timing.append(z3.IntVal(ed.toordinal()) ==
                                 z3.IntVal(_date(qe).toordinal()))
                if hq is None or rt is None:
                    wellformed.append(F)
                    continue
                ov = overage_q(qe)
                tu_hours.append(z3.IntVal(hq) == z3.IntVal(ov))
                tu_rate.append(z3.IntVal(rt) == z3.IntVal(OVERAGE_RATE))
                tu_amount.append(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rt))
    inv.append(("allowed billing items", _conj(allowed)))
    inv.append(("billing date not after as_of", _conj(ev_timing)))
    inv.append(("retainer fee amount 680000", _conj(ret_amt)))
    inv.append(("retainer invoiced last day of term month", _conj(ret_timing)))
    inv.append(("true-up hours equal quarter overage", _conj(tu_hours)))
    inv.append(("true-up rate 26500", _conj(tu_rate)))
    inv.append(("true-up amount = hours x rate", _conj(tu_amount)))
    inv.append(("true-up invoiced on quarter end", _conj(tu_timing)))

    # ---------------- combined billing totals ----------------
    billed_ret = defaultdict(list)
    billed_tu = defaultdict(list)
    for e in old_events + new_events:
        items = e.get("items")
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            if it.get("component") == "retainer_fee":
                ym = _month(it.get("month"))
                if ym is not None:
                    billed_ret[ym].append(amt)
            elif it.get("component") == "true_up":
                qe = it.get("quarter_end")
                if isinstance(qe, str):
                    billed_tu[qe].append(amt)
    dup = []
    for k, v in billed_ret.items():
        dup.append(z3.IntVal(len(v)) <= z3.IntVal(1))
    for k, v in billed_tu.items():
        dup.append(z3.IntVal(len(v)) <= z3.IntVal(1))
    inv.append(("no duplicate invoicing", _conj(dup)))

    # ---------------- new recognition lines ----------------
    all_lines = old_lines + new_lines
    by_id = {}
    for r in all_lines:
        i = r.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = r

    rec_allowed = []
    rec_period = []
    rec_amt = []
    rev_ok = []
    for r in new_lines:
        src = r.get("source")
        amt = _int(r.get("amount"))
        per = _month(r.get("period"))
        if not isinstance(src, dict) or amt is None or per is None:
            wellformed.append(F)
            continue
        st = src.get("type")
        if st not in ALLOWED_SOURCES:
            rec_allowed.append(F)
            continue
        rec_period.append(z3.IntVal(per[0] * 12 + per[1]) <= z3.IntVal(as_of_m[0] * 12 + as_of_m[1]))
        if st == "retainer_fee":
            ym = _month(src.get("month"))
            if ym is None or ym not in TERM_MONTHS:
                rec_period.append(F)
            else:
                rec_period.append(z3.IntVal(per[0] * 12 + per[1]) == z3.IntVal(ym[0] * 12 + ym[1]))
            rec_amt.append(z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE))
        elif st == "true_up":
            qe = src.get("quarter_end")
            if not isinstance(qe, str) or qe not in QUARTER_MONTHS:
                rec_period.append(F)
                continue
            qd = _date(qe)
            rec_period.append(z3.IntVal(per[0] * 12 + per[1]) == z3.IntVal(qd.year * 12 + qd.month))
            ov = overage_q(qe)
            rec_amt.append(z3.IntVal(amt) * 4 == z3.IntVal(ov) * z3.IntVal(OVERAGE_RATE))
        else:
            tgt_id = src.get("reverses")
            reason = src.get("reason")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if (tgt is None or tgt is r or not isinstance(reason, str) or not reason.strip()):
                rev_ok.append(F)
                continue
            tsrc = tgt.get("source")
            tamt = _int(tgt.get("amount"))
            tper = _month(tgt.get("period"))
            if (not isinstance(tsrc, dict) or tsrc.get("type") == "reversal"
                    or tamt is None or tper is None):
                rev_ok.append(F)
                continue
            rev_ok.append(z3.IntVal(amt) == -z3.IntVal(tamt))
            rev_ok.append(z3.IntVal(per[0] * 12 + per[1]) >= z3.IntVal(tper[0] * 12 + tper[1]))
    # no line reversed twice
    rev_count = defaultdict(int)
    for r in all_lines:
        s = r.get("source")
        if isinstance(s, dict) and s.get("type") == "reversal":
            rev_count[s.get("reverses")] += 1
    for k, c in rev_count.items():
        rev_ok.append(z3.IntVal(c) <= z3.IntVal(1))
    inv.append(("allowed recognition sources", _conj(rec_allowed)))
    inv.append(("recognition in earning period", _conj(rec_period)))
    inv.append(("recognition amount per contract", _conj(rec_amt)))
    inv.append(("reversal explicit and supported", _conj(rev_ok)))
    inv.append(("well-formed entries", _conj(wellformed)))

    # ---------------- combined net recognition ----------------
    rec_ret = defaultdict(list)
    rec_tu = defaultdict(list)
    for r in all_lines:
        s = r.get("source")
        amt = _int(r.get("amount"))
        if not isinstance(s, dict) or amt is None:
            continue
        base = s
        if s.get("type") == "reversal":
            t = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if t is None or not isinstance(t.get("source"), dict):
                continue
            base = t.get("source")
        if base.get("type") == "retainer_fee":
            ym = _month(base.get("month"))
            if ym is not None:
                rec_ret[ym].append(amt)
        elif base.get("type") == "true_up":
            qe = base.get("quarter_end")
            if isinstance(qe, str):
                rec_tu[qe].append(amt)

    match = []
    for k in set(billed_ret.keys()) | set(rec_ret.keys()):
        match.append(_sum(rec_ret.get(k, [])) == _sum(billed_ret.get(k, [])))
        match.append(_sum(rec_ret.get(k, [])) <= z3.IntVal(MONTHLY_FEE))
    for k in set(billed_tu.keys()) | set(rec_tu.keys()):
        match.append(_sum(rec_tu.get(k, [])) == _sum(billed_tu.get(k, [])))
    inv.append(("revenue equals billing per month/quarter", _conj(match)))

    # ---------------- completeness at this month end ----------------
    comp = []
    if as_of == _last_day(as_of_m) and as_of_m in TERM_MONTHS:
        comp.append(z3.IntVal(len(billed_ret.get(as_of_m, []))) == z3.IntVal(1))
        comp.append(_sum(rec_ret.get(as_of_m, [])) == z3.IntVal(MONTHLY_FEE))
    inv.append(("monthly retainer billed and recognised", _conj(comp)))

    comp_q = []
    qkey = as_of.isoformat()
    if qkey in QUARTER_MONTHS:
        ov = overage_q(qkey)
        if ov > 0:
            exp = ov * OVERAGE_RATE // 4
            comp_q.append(z3.IntVal(len(billed_tu.get(qkey, []))) == z3.IntVal(1))
            comp_q.append(_sum(billed_tu.get(qkey, [])) == z3.IntVal(exp))
            comp_q.append(_sum(rec_tu.get(qkey, [])) == z3.IntVal(exp))
    inv.append(("quarterly true-up billed and recognised", _conj(comp_q)))

    return {"invariants": inv, "unknown": unknown}
