import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---------------------------------------------------------------------------
# Contract constants (Retainer Services Agreement, Change Orders 1 and 2)
# All money in integer cents; hours in integer quarter-hours (_q).
# ---------------------------------------------------------------------------
TERM_START = "2026-02-01"
TERM_END = "2026-07-31"
TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]

# (quarter start month, months in quarter, quarter end date)
QUARTERS = [
    ("2026-02", ["2026-02", "2026-03", "2026-04"], "2026-04-30"),
    ("2026-05", ["2026-05", "2026-06", "2026-07"], "2026-07-31"),
]

INCLUDED_Q = 320                 # 80 hours included per month
CAP_BEFORE_Q = 160               # carry-forward cap 40 hours (before CO1)
CAP_FROM_Q = 320                 # carry-forward cap 80 hours (CO1, from 2026-05-01)
CAP_CHANGE_MONTH = "2026-05"

FEE_BEFORE = 1760000             # $17,600 monthly fee
FEE_FROM = 1880000               # $18,800 from 2026-06-01 (CO2)
FEE_CHANGE_MONTH = "2026-06"

RATE_BEFORE = 22500              # $225 per hour overage
RATE_FROM = 24000                # $240 per hour from 2026-06-01 (CO2)
RATE_CHANGE_DATE = "2026-06-01"

ALLOWED_BILLING_CATEGORY = "Miscellaneous Adjustment"
ALLOWED_COMPONENTS = {"retainer_fee", "true_up"}
ALLOWED_SOURCES = {"retainer_fee", "true_up", "reversal"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _parse_day(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _mk(d):
    return "%04d-%02d" % (d.year, d.month)


def _month_end(mk):
    y = int(mk[:4])
    m = int(mk[5:7])
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def _fee(mk):
    return FEE_BEFORE if mk < FEE_CHANGE_MONTH else FEE_FROM


def _cap(mk):
    return CAP_BEFORE_Q if mk < CAP_CHANGE_MONTH else CAP_FROM_Q


def _rate(end):
    return RATE_BEFORE if end < RATE_CHANGE_DATE else RATE_FROM


def _toint(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, str):
        s = x.strip()
        body = s[1:] if s[:1] == "-" else s
        if body.isdigit():
            return int(s)
    return None


def _as_list(x):
    return x if isinstance(x, list) else []


def _c(b):
    return z3.BoolVal(bool(b))


def _all(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def _zsum(vals):
    tot = z3.IntVal(0)
    for v in vals:
        tot = tot + z3.IntVal(int(v))
    return tot


def _is_comp(b, comp):
    it = b["it"]
    return it.get("category") == ALLOWED_BILLING_CATEGORY and it.get("component") == comp


def _gather(ledger, action):
    lg = ledger if isinstance(ledger, dict) else {}
    post = action.get("post") if isinstance(action, dict) else None
    post = post if isinstance(post, dict) else {}
    events = []
    lines = []
    for src, container in (("L", lg), ("P", post)):
        for ev in _as_list(container.get("billing_events")):
            events.append((src, ev if isinstance(ev, dict) else None))
        for ln in _as_list(container.get("recognition")):
            lines.append((src, ln if isinstance(ln, dict) else None))
    return events, lines


def _sim(history, as_of):
    """Daily approved billable hours per term month, carry-forward simulation,
    and months holding billable time that is not yet approved."""
    daily = {m: 0 for m in TERM_MONTHS}
    pending = set()
    seen = set()
    tcs = history.get("timecards") if isinstance(history, dict) else None
    for idx, tc in enumerate(_as_list(tcs)):
        if not isinstance(tc, dict):
            continue
        key = tc.get("id") if isinstance(tc.get("id"), str) else ("anon", idx)
        if key in seen:
            continue
        seen.add(key)
        if tc.get("billable") is not True:
            continue
        ws = _parse_day(tc.get("week_start"))
        if ws is None:
            continue
        status = tc.get("status")
        for i, h in enumerate(_as_list(tc.get("hours_q"))[:7]):
            hv = _toint(h)
            if hv is None:
                continue
            day = ws + datetime.timedelta(days=i)
            if day.isoformat() > as_of:
                continue
            mk = _mk(day)
            if mk not in daily:
                continue
            if status == "Approved":
                daily[mk] += hv
            elif status in ("Submitted", "Saved") and hv > 0:
                pending.add(mk)
    over = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        used = daily[m]
        over[m] = max(0, used - avail)
        close = max(0, avail - used)
        carry = min(close, _cap(m))
    return daily, over, pending


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    action = action if isinstance(action, dict) else {}
    asd = _parse_day(action.get("as_of"))
    if asd is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))],
                "unknown": ["as_of missing or invalid"]}
    as_of_s = asd.isoformat()
    as_of_m = _mk(asd)
    history = history if isinstance(history, dict) else {}

    daily, over, pending = _sim(history, as_of_s)
    events, lines = _gather(ledger, action)

    # Flatten billing items.
    bills = []
    for src, ev in events:
        if ev is None:
            continue
        for it in _as_list(ev.get("items")):
            bills.append({"src": src, "eid": ev.get("id"), "date": ev.get("date"),
                          "it": it if isinstance(it, dict) else {}})
    has_none_item = any(
        (not isinstance(it, dict))
        for src, ev in events if ev is not None
        for it in _as_list(ev.get("items")))

    rec_all = [ln for _, ln in lines if ln is not None]
    has_none_line = any(ln is None for _, ln in lines)
    by_id = {}
    for ln in rec_all:
        rid = ln.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = ln

    def rec_key(ln, depth=0):
        src = ln.get("source")
        if not isinstance(src, dict):
            return None
        t = src.get("type")
        if t == "retainer_fee":
            v = src.get("month")
            return ("R", v) if isinstance(v, str) else None
        if t == "true_up":
            v = src.get("quarter_end")
            return ("T", v) if isinstance(v, str) else None
        if t == "reversal" and depth == 0:
            rid = src.get("reverses")
            orig = by_id.get(rid) if isinstance(rid, str) else None
            if orig is not None and orig is not ln:
                return rec_key(orig, 1)
        return None

    def reversal_valid(ln):
        src = ln.get("source")
        if not isinstance(src, dict):
            return False
        rid = src.get("reverses")
        orig = by_id.get(rid) if isinstance(rid, str) else None
        if orig is None or orig is ln:
            return False
        osrc = orig.get("source")
        if not isinstance(osrc, dict) or osrc.get("type") not in ("retainer_fee", "true_up"):
            return False
        amt = _toint(ln.get("amount"))
        oamt = _toint(orig.get("amount"))
        if amt is None or oamt is None or amt != -oamt:
            return False
        reason = src.get("reason")
        return isinstance(reason, str) and reason.strip() != ""

    reversed_ids = set()
    for ln in rec_all:
        src = ln.get("source")
        if isinstance(src, dict) and src.get("type") == "reversal" and reversal_valid(ln):
            reversed_ids.add(src.get("reverses"))

    ends = set(q[2] for q in QUARTERS)

    # 1. Entry kinds and references allowed by this contract.
    allowed = []
    allowed.append(_c(not has_none_item and not has_none_line))
    for b in bills:
        it = b["it"]
        ok = it.get("category") == ALLOWED_BILLING_CATEGORY and _toint(it.get("amount")) is not None
        comp = it.get("component")
        if ok and comp == "retainer_fee":
            ok = it.get("month") in TERM_MONTHS
        elif ok and comp == "true_up":
            ok = (it.get("quarter_end") in ends and _toint(it.get("hours_q")) is not None
                  and _toint(it.get("rate")) is not None)
        else:
            ok = False
        allowed.append(_c(ok))
    for ln in rec_all:
        src = ln.get("source")
        if not isinstance(src, dict) or _toint(ln.get("amount")) is None:
            allowed.append(_c(False))
            continue
        t = src.get("type")
        if t == "retainer_fee":
            ok = src.get("month") in TERM_MONTHS
        elif t == "true_up":
            ok = src.get("quarter_end") in ends
        elif t == "reversal":
            ok = reversal_valid(ln)
        else:
            ok = False
        allowed.append(_c(ok))
    inv.append(("entry kinds and references allowed by contract", _all(allowed)))

    # 2. Well-formed records and unique ids.
    wf = []
    wf.append(_c(all(ev is not None and _parse_day(ev.get("date")) is not None
                     for _, ev in events)))
    bill_ids = [repr(ev.get("id")) for _, ev in events if ev is not None]
    wf.append(_c(len(bill_ids) == len(set(bill_ids))))
    rec_ids = [repr(ln.get("id")) for ln in rec_all]
    wf.append(_c(len(rec_ids) == len(set(rec_ids))))
    wf.append(_c(all(isinstance(ln.get("period"), str) and
                     _parse_day(ln.get("period") + "-01") is not None for ln in rec_all)))
    wf.append(_c(all(_toint(b["it"].get("amount")) is not None for b in bills)))
    inv.append(("well-formed records with unique ids", _all(wf)))

    # 3. Nothing dated after as_of.
    dated = []
    for _, ev in events:
        if ev is None:
            dated.append(_c(False))
            continue
        d = _parse_day(ev.get("date"))
        dated.append(_c(d is not None and d.isoformat() <= as_of_s))
    for ln in rec_all:
        p = ln.get("period")
        dated.append(_c(isinstance(p, str) and p <= as_of_m))
    inv.append(("nothing dated after as_of", _all(dated)))

    # 4. Retainer billed once per month, on the last day, at contract fee.
    r_bill = []
    retainer_count = {}
    for m in TERM_MONTHS:
        mend = _month_end(m)
        c = 1 if mend <= as_of_s else 0
        items = [b for b in bills if _is_comp(b, "retainer_fee") and b["it"].get("month") == m]
        retainer_count[m] = c
        amts = [(_toint(b["it"].get("amount")) or 0) for b in items]
        r_bill.append(z3.IntVal(len(items)) == z3.IntVal(c))
        r_bill.append(_zsum(amts) == z3.IntVal(_fee(m) * c))
        for b in items:
            r_bill.append(_c(b["date"] == mend))
    inv.append(("retainer fee invoiced once per month on its last day at contract fee", _all(r_bill)))

    # 5. Retainer recognised in its earned month at contract fee.
    r_rec = []
    for m in TERM_MONTHS:
        c = retainer_count[m]
        ks = [ln for ln in rec_all if rec_key(ln) == ("R", m)]
        live = [ln for ln in ks
                if isinstance(ln.get("source"), dict) and ln["source"].get("type") == "retainer_fee"
                and ln.get("id") not in reversed_ids]
        amts = [(_toint(ln.get("amount")) or 0) for ln in ks]
        r_rec.append(z3.IntVal(len(live)) == z3.IntVal(c))
        r_rec.append(_zsum(amts) == z3.IntVal(_fee(m) * c))
        for ln in live:
            r_rec.append(_c(ln.get("period") == m))
    inv.append(("retainer revenue recognised in its month at contract fee", _all(r_rec)))

    # 6-8. True-up per quarter.
    not_before = []
    tu_bill = []
    tu_rec = []
    for (_qs, months, end) in QUARTERS:
        ended = end <= as_of_s
        if not ended:
            bl = [b for b in bills if _is_comp(b, "true_up") and b["it"].get("quarter_end") == end]
            rl = [ln for ln in rec_all if rec_key(ln) == ("T", end)]
            not_before.append(z3.IntVal(len(bl)) == z3.IntVal(0))
            not_before.append(z3.IntVal(len(rl)) == z3.IntVal(0))
            continue

        exp_h = sum(over[m] for m in months)
        exp_rate = _rate(end)
        exp_amt = exp_h * exp_rate // 4

        Lq = [b for b in bills if _is_comp(b, "true_up") and b["it"].get("quarter_end") == end and b["src"] == "L"]
        Pq = [b for b in bills if _is_comp(b, "true_up") and b["it"].get("quarter_end") == end and b["src"] == "P"]
        Qall = Lq + Pq

        if Lq:
            t_h = sum((_toint(b["it"].get("hours_q")) or 0) for b in Lq)
            t_amt = sum((_toint(b["it"].get("amount")) or 0) for b in Lq)
            if t_h != exp_h or t_amt != exp_amt:
                unknown.append("true-up for quarter ending %s was posted earlier and differs from "
                               "the timecard recalculation; correction needed" % end)
        else:
            t_h, t_amt = exp_h, exp_amt

        if Lq:
            cnt_ok = len(Qall) == len(Lq)
        elif t_h > 0:
            cnt_ok = len(Qall) == 1
        else:
            cnt_ok = len(Qall) <= 1
        tu_bill.append(_c(cnt_ok))
        tu_bill.append(_zsum([(_toint(b["it"].get("amount")) or 0) for b in Qall]) == z3.IntVal(t_amt))
        for b in Pq:
            it = b["it"]
            h = _toint(it.get("hours_q"))
            r = _toint(it.get("rate"))
            a = _toint(it.get("amount"))
            tu_bill.append(_c(b["date"] == end))
            tu_bill.append(_c(r == exp_rate))
            tu_bill.append(_c(h is not None and h == exp_h))
            tu_bill.append(_c(h is not None and r is not None and a is not None and h * r // 4 == a))

        if not Lq and any(m in pending for m in months):
            unknown.append("unapproved billable timecards exist in the quarter ending %s; "
                           "the true-up may change when they are approved" % end)

        rl_all = [ln for ln in rec_all if rec_key(ln) == ("T", end)]
        live = [ln for ln in rl_all
                if isinstance(ln.get("source"), dict) and ln["source"].get("type") == "true_up"
                and ln.get("id") not in reversed_ids]
        if t_h > 0:
            tu_rec.append(_c(len(live) == 1))
        else:
            tu_rec.append(_c(len(live) <= 1))
        tu_rec.append(_zsum([(_toint(ln.get("amount")) or 0) for ln in rl_all]) == z3.IntVal(t_amt))
        for ln in live:
            tu_rec.append(_c(ln.get("period") == months[-1]))

    inv.append(("true-up not billed or recognised before quarter end", _all(not_before)))
    inv.append(("true-up billed once at quarter end at contract rate", _all(tu_bill)))
    inv.append(("true-up recognised once in the quarter's final month", _all(tu_rec)))

    # Reversals need a person to confirm their support.
    if any(isinstance(ln.get("source"), dict) and ln["source"].get("type") == "reversal"
           for ln in rec_all):
        unknown.append("recognition reversal present; support and reason need review")

    return {"invariants": inv, "unknown": unknown}
