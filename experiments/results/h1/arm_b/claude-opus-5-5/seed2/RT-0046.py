import z3
import datetime
import calendar
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Fractional Solution Architecture
# Provider: Brightwater Advisory Partners, Inc.   Client: Wexford Hollow University
# Agreement date 2025-12-23. Term 2026-01-01 .. 2027-12-31.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2027, 12, 31)
TERM_MONTHS = [(2026, m) for m in range(1, 13)] + [(2027, m) for m in range(1, 13)]
TERM_MONTH_SET = set(TERM_MONTHS)

# Monthly fee in cents:
#   2026-01..2026-09: $25,600 (original agreement)
#   2026-10..2026-12: $19,200 (Change Order No. 1, effective 2026-10-01)
#   2027-01..2027-12: $19,200 * 1.03 = $19,776 (annual adjustment on 2027-01-01,
#                     applied to the fee then in effect, rounded to whole dollar)
FEE_ORIGINAL = 2560000
FEE_CO1 = 1920000
FEE_YEAR2 = int(round(19200 * 103 / 100.0)) * 100   # 1,977,600 cents

# Included hours per month in quarter-hours
INCLUDED_ORIGINAL_Q = 160 * 4    # 640
INCLUDED_CO1_Q = 120 * 4         # 480 (CO1 effective 2026-10-01)

# Carry-forward cap in quarter-hours
CAP_ORIGINAL_Q = 40 * 4          # 160
CAP_CO2_Q = 60 * 4               # 240 (CO2 effective 2027-11-01)

# Overage rate: $175/hour, in cents per hour
OVERAGE_RATE = 17500

CO1_EFFECTIVE = (2026, 10)
YEAR2_START = (2027, 1)
CO2_EFFECTIVE = (2027, 11)


def _last_day(y, m):
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


# Contract Quarters: successive three-month periods from term start
QUARTERS = []
for _i in range(0, 24, 3):
    _ms = TERM_MONTHS[_i:_i + 3]
    QUARTERS.append((_last_day(*_ms[-1]), _ms))
QUARTER_ENDS = set(q for q, _ in QUARTERS)


def fee_for(ym):
    if ym not in TERM_MONTH_SET:
        return 0
    if ym < CO1_EFFECTIVE:
        return FEE_ORIGINAL
    if ym < YEAR2_START:
        return FEE_CO1
    return FEE_YEAR2


def included_for(ym):
    return INCLUDED_ORIGINAL_Q if ym < CO1_EFFECTIVE else INCLUDED_CO1_Q


def cap_for(ym):
    return CAP_ORIGINAL_Q if ym < CO2_EFFECTIVE else CAP_CO2_Q


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _int(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    return None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10])) if s[4] == '-' and s[7] == '-' else None
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != '-':
        return None
    try:
        y, m = int(s[:4]), int(s[5:])
    except Exception:
        return None
    if 1 <= m <= 12:
        return (y, m)
    return None


def _mstr(ym):
    return "%04d-%02d" % ym


def _zsum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    if len(vals) == 1:
        return vals[0]
    return z3.Sum(vals)


def _zand(exprs):
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(exprs)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


# ---------------------------------------------------------------------------
def _check(history, ledger, action):
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}
    cur = (as_of.year, as_of.month)
    inv.append(("action posted at month end",
                z3.IntVal(as_of.day) == z3.IntVal(calendar.monthrange(as_of.year, as_of.month)[1])))

    post = _dict(action.get("post"))
    led_be = _list(ledger.get("billing_events"))
    led_rt = _list(ledger.get("recognition"))
    post_be = _list(post.get("billing_events"))
    post_rt = _list(post.get("recognition"))

    # ---------------- id uniqueness ----------------
    led_be_ids = set(_dict(e).get("id") for e in led_be)
    led_rt_ids = set(_dict(r).get("id") for r in led_rt)
    seen = set()
    ok_ids = True
    for e in post_be:
        i = _dict(e).get("id")
        if i is None or i in led_be_ids or i in seen:
            ok_ids = False
        seen.add(i)
    seen = set()
    for r in post_rt:
        i = _dict(r).get("id")
        if i is None or i in led_rt_ids or i in seen:
            ok_ids = False
        seen.add(i)
    inv.append(("posted ids are unique and new", z3.BoolVal(ok_ids)))

    # ---------------- billing ----------------
    ret_bill = defaultdict(list)
    tu_hours = defaultdict(list)
    tu_amt = defaultdict(list)
    bill_allowed = []
    bill_date = []
    ret_fmt = []
    tu_fmt = []

    for posted, events in ((False, led_be), (True, post_be)):
        for e in events:
            if not isinstance(e, dict):
                if posted:
                    bill_allowed.append(z3.BoolVal(False))
                continue
            ev_date = _date(e.get("date"))
            if posted:
                bill_date.append(z3.BoolVal(ev_date is not None and ev_date == as_of))
            items = e.get("items")
            if not isinstance(items, list):
                if posted:
                    bill_allowed.append(z3.BoolVal(False))
                continue
            for it in items:
                if not isinstance(it, dict):
                    if posted:
                        bill_allowed.append(z3.BoolVal(False))
                    continue
                cat = it.get("category")
                comp = it.get("component")
                if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                    m = _month(it.get("month"))
                    amt = _int(it.get("amount"))
                    if m is not None and amt is not None:
                        ret_bill[m].append(amt)
                    if posted:
                        ok = (m is not None and amt is not None and m in TERM_MONTH_SET
                              and ev_date is not None and ev_date == _last_day(*m))
                        ret_fmt.append(z3.BoolVal(ok))
                elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                    qe = _date(it.get("quarter_end"))
                    h = _int(it.get("hours_q"))
                    r = _int(it.get("rate"))
                    a = _int(it.get("amount"))
                    if qe is not None and h is not None and a is not None:
                        tu_hours[qe].append(h)
                        tu_amt[qe].append(a)
                    if posted:
                        if qe is None or h is None or r is None or a is None:
                            tu_fmt.append(z3.BoolVal(False))
                        else:
                            tu_fmt.append(z3.And(
                                z3.BoolVal(qe in QUARTER_ENDS),
                                z3.BoolVal(ev_date is not None and ev_date == qe),
                                z3.IntVal(r) == z3.IntVal(OVERAGE_RATE),
                                z3.IntVal(h) >= z3.IntVal(0),
                                z3.IntVal(a) * 4 == z3.IntVal(h) * z3.IntVal(r)))
                else:
                    if posted:
                        bill_allowed.append(z3.BoolVal(False))

    inv.append(("only retainer_fee and true_up billing items allowed", _zand(bill_allowed)))
    inv.append(("billing events dated on the posting date", _zand(bill_date)))
    inv.append(("retainer billed on last day of its term month", _zand(ret_fmt)))
    inv.append(("true-up billed at quarter end at $175/hour", _zand(tu_fmt)))

    # ---------------- recognition ----------------
    all_rt = {}
    for r in led_rt + post_rt:
        if isinstance(r, dict) and r.get("id") is not None and r.get("id") not in all_rt:
            all_rt[r.get("id")] = r

    def _key(line):
        src = _dict(line.get("source"))
        t = src.get("type")
        if t == "retainer_fee":
            m = _month(src.get("month"))
            return ("R", m) if m is not None else None
        if t == "true_up":
            qe = _date(src.get("quarter_end"))
            return ("T", qe) if qe is not None else None
        return None

    rev_count = defaultdict(int)
    for r in led_rt + post_rt:
        if isinstance(r, dict):
            src = _dict(r.get("source"))
            if src.get("type") == "reversal":
                rev_count[src.get("reverses")] += 1

    rec_R = defaultdict(list)
    rec_T = defaultdict(list)
    rec_allowed = []
    rec_fmt = []
    rev_fmt = []
    cur_str = _mstr(cur)

    for posted, lines in ((False, led_rt), (True, post_rt)):
        for r in lines:
            if not isinstance(r, dict):
                if posted:
                    rec_allowed.append(z3.BoolVal(False))
                continue
            src = _dict(r.get("source"))
            t = src.get("type")
            amt = _int(r.get("amount"))
            period = _month(r.get("period"))
            if t in ("retainer_fee", "true_up"):
                k = _key(r)
                if k is not None and amt is not None:
                    (rec_R if k[0] == "R" else rec_T)[k[1]].append(amt)
                if posted:
                    ok = (amt is not None and period is not None and period == cur and k is not None)
                    if ok and k[0] == "R":
                        ok = k[1] == period and k[1] in TERM_MONTH_SET
                    elif ok and k[0] == "T":
                        ok = k[1] in QUARTER_ENDS and (k[1].year, k[1].month) == period
                    rec_fmt.append(z3.BoolVal(ok))
            elif t == "reversal":
                orig = all_rt.get(src.get("reverses"))
                k = _key(orig) if isinstance(orig, dict) else None
                o_amt = _int(orig.get("amount")) if isinstance(orig, dict) else None
                if k is not None and amt is not None:
                    (rec_R if k[0] == "R" else rec_T)[k[1]].append(amt)
                if posted:
                    reason = src.get("reason")
                    if (k is None or o_amt is None or amt is None or period is None
                            or period != cur or not isinstance(reason, str) or not reason.strip()
                            or rev_count[src.get("reverses")] != 1):
                        rev_fmt.append(z3.BoolVal(False))
                    else:
                        rev_fmt.append(z3.IntVal(amt) == -z3.IntVal(o_amt))
            else:
                if posted:
                    rec_allowed.append(z3.BoolVal(False))

    inv.append(("only retainer_fee, true_up and reversal recognition allowed", _zand(rec_allowed)))
    inv.append(("recognition in the posting month and the month earned", _zand(rec_fmt)))
    inv.append(("reversals are explicit, supported and exact", _zand(rev_fmt)))

    # ---------------- usage and overage ----------------
    assignments = set(_dict(a).get("id") for a in _list(history.get("assignments")))
    used = defaultdict(int)
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            used[(d.year, d.month)] += h

    overage = {}
    for qe, months in QUARTERS:
        carry = 0
        tot = 0
        for m in months:
            avail = included_for(m) + carry
            u = used[m]
            tot += max(0, u - avail)
            carry = min(cap_for(m), max(0, avail - u))
        overage[qe] = tot

    # ---------------- cumulative per-month / per-quarter checks ----------------
    for m in TERM_MONTHS:
        exp = fee_for(m) if m <= cur else 0
        inv.append(("retainer billed exactly once for " + _mstr(m),
                    _zsum(ret_bill[m]) == z3.IntVal(exp)))
        inv.append(("retainer recognised exactly once for " + _mstr(m),
                    _zsum(rec_R[m]) == z3.IntVal(exp)))

    for qe, _ in QUARTERS:
        if qe <= as_of:
            eh = overage[qe]
        else:
            eh = 0
        ea = eh * OVERAGE_RATE // 4
        tag = qe.isoformat()
        inv.append(("true-up hours billed for quarter ending " + tag,
                    _zsum(tu_hours[qe]) == z3.IntVal(eh)))
        inv.append(("true-up amount billed for quarter ending " + tag,
                    _zsum(tu_amt[qe]) == z3.IntVal(ea)))
        inv.append(("true-up recognised for quarter ending " + tag,
                    _zsum(rec_T[qe]) == z3.IntVal(ea)))

    # Nothing billed or recognised for keys outside the term / quarter set
    stray_bill = [k for k in ret_bill if k not in TERM_MONTH_SET and any(ret_bill[k])]
    stray_bill += [k for k in tu_amt if k not in QUARTER_ENDS and (any(tu_amt[k]) or any(tu_hours[k]))]
    stray_rec = [k for k in rec_R if k not in TERM_MONTH_SET and any(rec_R[k])]
    stray_rec += [k for k in rec_T if k not in QUARTER_ENDS and any(rec_T[k])]
    inv.append(("no amounts outside the term", z3.BoolVal(not stray_bill and not stray_rec)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs well formed", z3.BoolVal(False))], "unknown": []}
