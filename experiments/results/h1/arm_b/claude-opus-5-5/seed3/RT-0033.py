import z3
import datetime
from collections import defaultdict

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Managed Analytics Support
# Meridian Ridge Solutions, LLC -> Coppermine Logistics, Inc. (June 23, 2026)
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 7, 1)
TERM_END = datetime.date(2026, 12, 31)
MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]

BASE_FEE = 1200000            # $12,000 per month
BASE_INCLUDED_Q = 320         # 80 hours per month
CO1_EFFECTIVE = datetime.date(2026, 11, 1)   # Change Order No. 1
CO1_FEE = 1800000             # $18,000 per month
CO1_INCLUDED_Q = 480          # 120 hours per month

CARRY_CAP_Q = 80              # carried-forward balance never exceeds 20 hours
OVERAGE_RATE = 16000          # $160 per hour

# Contract Quarters: successive three-month periods from the start of the Term
QUARTERS = {
    "2026-09-30": ["2026-07", "2026-08", "2026-09"],
    "2026-12-31": ["2026-10", "2026-11", "2026-12"],
}
QUARTER_FINAL_MONTH = {"2026-09-30": "2026-09", "2026-12-31": "2026-12"}


def _first_of(m):
    return datetime.date(int(m[0:4]), int(m[5:7]), 1)


def _fee(m):
    return CO1_FEE if _first_of(m) >= CO1_EFFECTIVE else BASE_FEE


def _included(m):
    return CO1_INCLUDED_Q if _first_of(m) >= CO1_EFFECTIVE else BASE_INCLUDED_Q


FEE = {m: _fee(m) for m in MONTHS}
INCLUDED_Q = {m: _included(m) for m in MONTHS}


def _ival(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _dnum(d):
    return d.year * 10000 + d.month * 100 + d.day


def _pperiod(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[0:4])
        mo = int(s[5:7])
    except Exception:
        return None
    if mo < 1 or mo > 12:
        return None
    return y * 100 + mo


def _mkey(d):
    return "%04d-%02d" % (d.year, d.month)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    I = z3.IntVal
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pdate(action.get("as_of"))
    add("action as_of is a valid date", as_of is not None)
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_ym = as_of.year * 100 + as_of.month

    # ---------------- hours used per month (approved, billable, dated <= as_of)
    used = {m: 0 for m in MONTHS}
    tcs = {}
    for idx, tc in enumerate(_list(history.get("timecards"))):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        key = tid if isinstance(tid, str) else ("__anon__", idx)
        tcs[key] = tc
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            h = _ival(h)
            if h is None or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                used[_mkey(d)] += h

    # ---------------- monthly overage with capped carry-forward
    over = {}
    carry = 0
    for m in MONTHS:
        avail = INCLUDED_Q[m] + carry
        u = used[m]
        if u > avail:
            over[m] = u - avail
            carry = 0
        else:
            over[m] = 0
            carry = min(CARRY_CAP_Q, avail - u)
    q_over_q = {qe: sum(over[m] for m in ms) for qe, ms in QUARTERS.items()}
    q_over_amt = {qe: q_over_q[qe] * OVERAGE_RATE // 4 for qe in QUARTERS}

    # ---------------- billing events
    events = [e for e in _list(ledger.get("billing_events"))] + \
             [e for e in _list(post.get("billing_events"))]
    be_id_count = defaultdict(int)
    ret_count = defaultdict(int)
    tu_count = defaultdict(int)

    for n, ev in enumerate(events):
        if not isinstance(ev, dict):
            add("billing event #%d is well formed" % n, False)
            continue
        eid = ev.get("id")
        lab = str(eid)
        if isinstance(eid, str):
            be_id_count[eid] += 1
        else:
            add("billing event #%d has a valid id" % n, False)
        edate = _pdate(ev.get("date"))
        if edate is None:
            add("%s: billing event date is valid" % lab, False)
            edn = 0
        else:
            edn = _dnum(edate)
            add("%s: billing event not dated after as_of" % lab,
                I(edn) <= I(_dnum(as_of)))
        items = ev.get("items")
        if not isinstance(items, list):
            add("%s: billing event items are a list" % lab, False)
            continue
        for k, it in enumerate(items):
            il = "%s item %d" % (lab, k)
            if not isinstance(it, dict):
                add("%s: item is well formed" % il, False)
                continue
            cat = it.get("category")
            comp = it.get("component")
            amt = _ival(it.get("amount"))
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                m = it.get("month")
                if not isinstance(m, str) or m not in FEE:
                    add("%s: retainer fee month within the Term" % il, False)
                    continue
                ret_count[m] += 1
                add("%s: retainer fee for %s invoiced on first day of month" % (il, m),
                    I(edn) == I(_dnum(_first_of(m))))
                if amt is None:
                    add("%s: retainer fee amount is an integer" % il, False)
                else:
                    add("%s: retainer fee for %s equals monthly fee" % (il, m),
                        I(amt) == I(FEE[m]))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                qe = it.get("quarter_end")
                if not isinstance(qe, str) or qe not in QUARTERS:
                    add("%s: true-up quarter_end is a Contract Quarter end" % il, False)
                    continue
                tu_count[qe] += 1
                add("%s: true-up invoiced on last day of quarter %s" % (il, qe),
                    I(edn) == I(_dnum(_pdate(qe))))
                rate = _ival(it.get("rate"))
                hrs = _ival(it.get("hours_q"))
                if rate is None or hrs is None or amt is None:
                    add("%s: true-up fields are integers" % il, False)
                    continue
                add("%s: true-up rate is $160/hour" % il, I(rate) == I(OVERAGE_RATE))
                add("%s: true-up hours equal quarter overage" % il,
                    I(hrs) == I(q_over_q[qe]))
                add("%s: true-up amount equals hours x rate" % il,
                    I(amt) * 4 == I(hrs) * I(rate))
                add("%s: true-up amount equals contractual overage" % il,
                    I(amt) == I(q_over_amt[qe]))
            else:
                add("%s: billing item kind (%s/%s) not permitted by contract"
                    % (il, str(cat), str(comp)), False)

    for eid, c in be_id_count.items():
        add("billing event id %s is unique" % eid, I(c) <= 1)
    for m in MONTHS:
        add("retainer fee for %s billed at most once" % m, I(ret_count[m]) <= 1)
        if _first_of(m) <= as_of:
            add("retainer fee for %s billed" % m, I(ret_count[m]) == 1)
    for qe in QUARTERS:
        add("true-up for quarter ending %s billed at most once" % qe, I(tu_count[qe]) <= 1)
        if _pdate(qe) <= as_of and q_over_q[qe] > 0:
            add("true-up for quarter ending %s billed" % qe, I(tu_count[qe]) == 1)

    # ---------------- recognition
    lines = [l for l in _list(ledger.get("recognition"))] + \
            [l for l in _list(post.get("recognition"))]
    by_id = {}
    rl_id_count = defaultdict(int)
    reversed_by = defaultdict(int)
    for ln in lines:
        if not isinstance(ln, dict):
            continue
        lid = ln.get("id")
        if isinstance(lid, str):
            rl_id_count[lid] += 1
            if lid not in by_id:
                by_id[lid] = ln
        src = _dict(ln.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                reversed_by[t] += 1

    ret_rec = defaultdict(int)
    tu_rec = defaultdict(int)
    for n, ln in enumerate(lines):
        if not isinstance(ln, dict):
            add("recognition line #%d is well formed" % n, False)
            continue
        lid = ln.get("id")
        lab = str(lid)
        if not isinstance(lid, str):
            add("recognition line #%d has a valid id" % n, False)
        per = _pperiod(ln.get("period"))
        if per is None:
            add("%s: recognition period is valid" % lab, False)
            per = 0
        else:
            add("%s: recognition period not after as_of month" % lab,
                I(per) <= I(as_of_ym))
        amt = _ival(ln.get("amount"))
        if amt is None:
            add("%s: recognition amount is an integer" % lab, False)
            continue
        src = _dict(ln.get("source"))
        st = src.get("type")
        is_reversed = isinstance(lid, str) and reversed_by[lid] > 0
        if st == "retainer_fee":
            m = src.get("month")
            if not isinstance(m, str) or m not in FEE:
                add("%s: retainer fee month within the Term" % lab, False)
                continue
            if not is_reversed:
                ret_rec[m] += 1
                add("%s: retainer fee earned in its month %s" % (lab, m),
                    I(per) == I(_pperiod(m)))
                add("%s: retainer revenue for %s equals monthly fee" % (lab, m),
                    I(amt) == I(FEE[m]))
        elif st == "true_up":
            qe = src.get("quarter_end")
            if not isinstance(qe, str) or qe not in QUARTERS:
                add("%s: true-up quarter_end is a Contract Quarter end" % lab, False)
                continue
            if not is_reversed:
                tu_rec[qe] += 1
                add("%s: true-up quarter %s has ended by as_of" % (lab, qe),
                    I(_dnum(_pdate(qe))) <= I(_dnum(as_of)))
                add("%s: true-up earned in final month of quarter" % lab,
                    I(per) == I(_pperiod(QUARTER_FINAL_MONTH[qe])))
                add("%s: true-up revenue equals contractual overage" % lab,
                    I(amt) == I(q_over_amt[qe]))
        elif st == "reversal":
            t = src.get("reverses")
            tgt = by_id.get(t) if isinstance(t, str) else None
            if tgt is None or t == lid:
                add("%s: reversal references an existing line" % lab, False)
                continue
            tsrc = _dict(tgt.get("source"))
            if tsrc.get("type") == "reversal":
                add("%s: reversal does not reverse a reversal" % lab, False)
                continue
            tamt = _ival(tgt.get("amount"))
            if tamt is None:
                add("%s: reversed line amount is an integer" % lab, False)
                continue
            add("%s: reversal amount negates reversed line" % lab, I(amt) == I(-tamt))
            add("%s: line %s reversed only once" % (lab, t), I(reversed_by[t]) == 1)
            reason = src.get("reason")
            add("%s: reversal states a reason" % lab,
                isinstance(reason, str) and reason.strip() != "")
            tper = _pperiod(tgt.get("period"))
            if tper is not None:
                add("%s: reversal not dated before reversed line" % lab,
                    I(per) >= I(tper))
        else:
            add("%s: recognition source type (%s) not permitted by contract"
                % (lab, str(st)), False)

    for lid, c in rl_id_count.items():
        add("recognition line id %s is unique" % lid, I(c) <= 1)
    for m in MONTHS:
        add("retainer revenue for %s recognised at most once" % m, I(ret_rec[m]) <= 1)
        if _first_of(m) <= as_of:
            add("retainer revenue for %s recognised" % m, I(ret_rec[m]) == 1)
    for qe in QUARTERS:
        add("true-up revenue for quarter ending %s recognised at most once" % qe,
            I(tu_rec[qe]) <= 1)
        if _pdate(qe) <= as_of and q_over_q[qe] > 0:
            add("true-up revenue for quarter ending %s recognised" % qe,
                I(tu_rec[qe]) == 1)

    return {"invariants": inv, "unknown": []}
