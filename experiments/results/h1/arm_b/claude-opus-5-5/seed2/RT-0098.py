import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Ironbridge / Larkspur
# ---------------------------------------------------------------------------
PROVIDER = "Ironbridge Professional Services, LLC"
CLIENT = "Larkspur Medical Devices, Inc."
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2027, 3, 31)
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09",
               "2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2027-03"]
RETAINER_FEE = 680000          # $6,800 in cents per month
INCLUDED_Q = 120               # 30 hours per month, in quarter-hours
OVERAGE_RATE = 26500           # $265 per hour, in cents
QUARTERS = {                   # Contract Quarter end -> months in it
    "2026-06-30": ["2026-04", "2026-05", "2026-06"],
    "2026-09-30": ["2026-07", "2026-08", "2026-09"],
    "2026-12-31": ["2026-10", "2026-11", "2026-12"],
    "2027-03-31": ["2027-01", "2027-02", "2027-03"],
}
# No change orders are part of this contract.


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pdate(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _month_end(period):
    try:
        y, m = int(period[:4]), int(period[5:7])
        if len(period) != 7 or period[4] != "-":
            return None
        return datetime.date(y, m, calendar.monthrange(y, m)[1]).isoformat()
    except Exception:
        return None


def _list(d, k):
    if not isinstance(d, dict):
        return []
    v = d.get(k)
    return v if isinstance(v, list) else []


def _iv(x):
    return z3.IntVal(x)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of_s = action.get("as_of")
    as_of = _pdate(as_of_s)
    inv.append(("valid as_of date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_s = as_of.isoformat()
    as_of_period = as_of_s[:7]
    is_month_end = (_month_end(as_of_period) == as_of_s)

    # ------------------------------------------------------------------
    # Hours used per month: approved, billable time, dated in the Term
    # and on or before as_of.
    # ------------------------------------------------------------------
    used = defaultdict(int)
    seen_tc = set()
    for tc in _list(history, "timecards"):
        try:
            if not isinstance(tc, dict):
                continue
            tid = tc.get("id")
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = _pdate(tc.get("week_start"))
            hrs = tc.get("hours_q")
            if ws is None or not isinstance(hrs, list):
                continue
            for i, h in enumerate(hrs[:7]):
                if not _is_int(h) or h <= 0:
                    continue
                d = ws + datetime.timedelta(days=i)
                if TERM_START <= d <= TERM_END and d <= as_of:
                    used[d.isoformat()[:7]] += h
        except Exception:
            continue

    def overage_q(qe):
        return sum(max(0, used[m] - INCLUDED_Q) for m in QUARTERS.get(qe, []))

    def overage_amt(qe):
        return overage_q(qe) * OVERAGE_RATE // 4

    # ------------------------------------------------------------------
    # Billing
    # ------------------------------------------------------------------
    allowed_items = []
    retainer_bill = []
    trueup_bill = []
    event_meta = []
    be_ids = []
    ret_count = defaultdict(int)
    tu_count = defaultdict(int)

    for be in _list(ledger, "billing_events"):
        if not isinstance(be, dict):
            continue
        be_ids.append(be.get("id"))
        for it in be.get("items") if isinstance(be.get("items"), list) else []:
            if isinstance(it, dict) and it.get("category") == "Miscellaneous Adjustment":
                if it.get("component") == "retainer_fee":
                    ret_count[it.get("month")] += 1
                elif it.get("component") == "true_up":
                    tu_count[it.get("quarter_end")] += 1

    post_be_ids = []
    for be in _list(post, "billing_events"):
        if not isinstance(be, dict):
            event_meta.append(z3.BoolVal(False))
            continue
        bid = be.get("id")
        event_meta.append(z3.BoolVal(isinstance(bid, str) and bid != ""))
        post_be_ids.append(bid)
        bdate = be.get("date")
        event_meta.append(z3.BoolVal(bdate == as_of_s))
        items = be.get("items")
        if not isinstance(items, list) or len(items) == 0:
            event_meta.append(z3.BoolVal(False))
            continue
        for it in items:
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                allowed_items.append(z3.BoolVal(False))
                continue
            comp = it.get("component")
            amt = it.get("amount")
            if comp == "retainer_fee":
                allowed_items.append(z3.BoolVal(True))
                mon = it.get("month")
                ret_count[mon] += 1
                ok_month = isinstance(mon, str) and mon in TERM_MONTHS
                retainer_bill.append(z3.BoolVal(ok_month))
                retainer_bill.append(z3.BoolVal(ok_month and mon == as_of_period))
                retainer_bill.append(z3.BoolVal(ok_month and bdate == _month_end(mon)))
                retainer_bill.append(_iv(amt) == _iv(RETAINER_FEE) if _is_int(amt)
                                     else z3.BoolVal(False))
            elif comp == "true_up":
                allowed_items.append(z3.BoolVal(True))
                qe = it.get("quarter_end")
                tu_count[qe] += 1
                ok_q = isinstance(qe, str) and qe in QUARTERS
                trueup_bill.append(z3.BoolVal(ok_q))
                trueup_bill.append(z3.BoolVal(ok_q and qe == as_of_s and bdate == qe))
                hq = it.get("hours_q")
                rate = it.get("rate")
                if ok_q and _is_int(hq) and _is_int(rate) and _is_int(amt):
                    exp_q = overage_q(qe)
                    trueup_bill.append(_iv(rate) == _iv(OVERAGE_RATE))
                    trueup_bill.append(_iv(hq) == _iv(exp_q))
                    trueup_bill.append(_iv(amt) * 4 == _iv(hq) * _iv(rate))
                    trueup_bill.append(_iv(amt) == _iv(exp_q * OVERAGE_RATE // 4))
                else:
                    trueup_bill.append(z3.BoolVal(False))
            else:
                allowed_items.append(z3.BoolVal(False))

    all_be = be_ids + post_be_ids
    uniq_be = all(post_be_ids.count(b) == 1 and b not in be_ids for b in post_be_ids)

    inv.append(("billing events well formed and dated as_of", z3.And(event_meta + [z3.BoolVal(True)])))
    inv.append(("unique billing event ids", z3.BoolVal(uniq_be)))
    inv.append(("only retainer_fee and true_up items allowed", z3.And(allowed_items + [z3.BoolVal(True)])))
    inv.append(("retainer fee billed $6,800 for current term month", z3.And(retainer_bill + [z3.BoolVal(True)])))
    inv.append(("true-up billed at $265/h on overage at quarter end", z3.And(trueup_bill + [z3.BoolVal(True)])))
    inv.append(("retainer fee billed at most once per month",
                z3.And([_iv(c) <= 1 for c in ret_count.values()] + [z3.BoolVal(True)])))
    inv.append(("true-up billed at most once per quarter",
                z3.And([_iv(c) <= 1 for c in tu_count.values()] + [z3.BoolVal(True)])))

    bill_complete = []
    if is_month_end and as_of_period in TERM_MONTHS:
        bill_complete.append(_iv(ret_count.get(as_of_period, 0)) == 1)
    if as_of_s in QUARTERS and overage_q(as_of_s) > 0:
        bill_complete.append(_iv(tu_count.get(as_of_s, 0)) == 1)
    inv.append(("current period billing complete", z3.And(bill_complete + [z3.BoolVal(True)])))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    lines = {}
    order = []
    for ln in _list(ledger, "recognition"):
        if isinstance(ln, dict) and ln.get("id") not in lines:
            lines[ln.get("id")] = ln
            order.append(ln)

    def key_of(ln, depth=0):
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            return ("R", src.get("month"))
        if t == "true_up":
            return ("T", src.get("quarter_end"))
        if t == "reversal" and depth < 5:
            tgt = lines.get(src.get("reverses"))
            if isinstance(tgt, dict):
                return key_of(tgt, depth + 1)
            return ("X", None)
        return ("X", str(t))

    def entitlement(key):
        if key[0] == "R" and key[1] in TERM_MONTHS:
            return RETAINER_FEE
        if key[0] == "T" and key[1] in QUARTERS:
            return overage_amt(key[1])
        return 0

    rec_checks = []
    rev_checks = []
    touched = set()
    rev_targets = defaultdict(int)
    for ln in order:
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if src.get("type") == "reversal":
            rev_targets[src.get("reverses")] += 1

    post_lines = []
    for ln in _list(post, "recognition"):
        if not isinstance(ln, dict):
            rec_checks.append(z3.BoolVal(False))
            continue
        lid = ln.get("id")
        rec_checks.append(z3.BoolVal(isinstance(lid, str) and lid != "" and lid not in lines))
        if lid in lines:
            continue
        lines[lid] = ln
        post_lines.append(ln)
        amt = ln.get("amount")
        period = ln.get("period")
        rec_checks.append(z3.BoolVal(period == as_of_period))
        if not _is_int(amt):
            rec_checks.append(z3.BoolVal(False))
            continue
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        t = src.get("type")
        if t == "retainer_fee":
            mon = src.get("month")
            rec_checks.append(z3.BoolVal(mon in TERM_MONTHS and mon == period))
            rec_checks.append(_iv(amt) == _iv(RETAINER_FEE))
        elif t == "true_up":
            qe = src.get("quarter_end")
            ok_q = isinstance(qe, str) and qe in QUARTERS
            rec_checks.append(z3.BoolVal(ok_q and qe[:7] == period))
            rec_checks.append(_iv(amt) == _iv(overage_amt(qe) if ok_q else -1))
        elif t == "reversal":
            tid = src.get("reverses")
            tgt = lines.get(tid) if tid != lid else None
            reason = src.get("reason")
            ok = (isinstance(tgt, dict) and _is_int(tgt.get("amount"))
                  and isinstance(tgt.get("source"), dict)
                  and tgt["source"].get("type") != "reversal"
                  and isinstance(reason, str) and reason.strip() != "")
            rev_checks.append(z3.BoolVal(ok))
            if ok:
                rev_checks.append(_iv(amt) == -_iv(tgt["amount"]))
                rev_checks.append(_iv(tgt["amount"]) > 0)
            rev_targets[tid] += 1
        else:
            rec_checks.append(z3.BoolVal(False))
        touched.add(key_of(ln))

    rev_checks.append(z3.And([_iv(c) <= 1 for c in rev_targets.values()] + [z3.BoolVal(True)]))

    net = defaultdict(int)
    for ln in lines.values():
        a = ln.get("amount")
        if _is_int(a):
            net[key_of(ln)] += a

    net_checks = []
    for k in touched:
        net_checks.append(_iv(net[k]) == _iv(entitlement(k)))
    rec_complete = []
    if is_month_end and as_of_period in TERM_MONTHS:
        rec_complete.append(_iv(net[("R", as_of_period)]) == _iv(RETAINER_FEE))
    if as_of_s in QUARTERS:
        rec_complete.append(_iv(net[("T", as_of_s)]) == _iv(overage_amt(as_of_s)))

    inv.append(("recognition lines valid: amount, period, source", z3.And(rec_checks + [z3.BoolVal(True)])))
    inv.append(("reversals explicit, exact and not repeated", z3.And(rev_checks + [z3.BoolVal(True)])))
    inv.append(("net revenue per month/quarter equals entitlement", z3.And(net_checks + [z3.BoolVal(True)])))
    inv.append(("current period revenue recognised", z3.And(rec_complete + [z3.BoolVal(True)])))

    return {"invariants": inv, "unknown": unknown}
