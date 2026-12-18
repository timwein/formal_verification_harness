import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement (Meridian Ridge / Coppermine)
# ---------------------------------------------------------------------------
PROVIDER = "Meridian Ridge Solutions, LLC"
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2026, 7, 1)
TERM_END = datetime.date(2026, 12, 31)
TERM_MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]

BASE_FEE = 1200000          # $12,000 per month, in cents
BASE_INCLUDED_Q = 320       # 80 hours, in quarter-hours
CARRY_CAP_Q = 80            # 20 hours, in quarter-hours
OVERAGE_RATE = 16000        # $160 per hour, in cents

# Change Order No. 1, effective 2026-11-01
CO1_EFFECTIVE = datetime.date(2026, 11, 1)
CO1_FEE = 1800000           # $18,000 per month
CO1_INCLUDED_Q = 480        # 120 hours

QUARTERS = [
    ("2026-09-30", ["2026-07", "2026-08", "2026-09"]),
    ("2026-12-31", ["2026-10", "2026-11", "2026-12"]),
]
QUARTER_ENDS = [q for q, _ in QUARTERS]


def _month_first(m):
    try:
        y, mo = m.split("-")
        return datetime.date(int(y), int(mo), 1)
    except Exception:
        return None


def _fee(m):
    d = _month_first(m)
    return CO1_FEE if (d is not None and d >= CO1_EFFECTIVE) else BASE_FEE


def _included(m):
    d = _month_first(m)
    return CO1_INCLUDED_Q if (d is not None and d >= CO1_EFFECTIVE) else BASE_INCLUDED_Q


def _date(s):
    try:
        if not isinstance(s, str) or len(s) != 10:
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def B(name, cond):
        inv.append((name, z3.BoolVal(bool(cond))))

    def EQ(name, a, b):
        inv.append((name, z3.IntVal(int(a)) == z3.IntVal(int(b))))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    B("as_of is a valid date", as_of is not None)
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_month = _ym(as_of)

    # ------------------------------------------------------------------
    # Usage from approved billable timecards, dated on or before as_of
    # ------------------------------------------------------------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        hrs = _list(tc.get("hours_q"))
        for i, h in enumerate(hrs[:7]):
            h = _int(h)
            if h is None or h <= 0:
                continue
            day = ws + datetime.timedelta(days=i)
            if day > as_of:
                continue
            m = _ym(day)
            if m in used:
                used[m] += h

    overage = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = _included(m) + carry
        overage[m] = max(0, used[m] - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - used[m]))

    due_months = [m for m in TERM_MONTHS if _month_first(m) <= as_of]
    due_quarters = {}
    for qe, ms in QUARTERS:
        due_quarters[qe] = (_date(qe) <= as_of, sum(overage[m] for m in ms), ms)

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    old_events = [(_dict(e), False) for e in _list(ledger.get("billing_events"))]
    new_events = [(_dict(e), True) for e in _list(post.get("billing_events"))]
    all_events = old_events + new_events

    ev_ids = [e.get("id") for e, _ in all_events]
    B("billing event ids present and unique",
      all(isinstance(i, str) and i for i in ev_ids) and len(set(ev_ids)) == len(ev_ids))

    retainer_billed = {}   # month -> list of amounts
    trueup_billed = {}     # quarter_end -> list of hours_q
    for e, is_new in all_events:
        eid = str(e.get("id"))
        ed = _date(e.get("date"))
        B("billing event %s has valid date" % eid, ed is not None)
        if ed is None:
            continue
        B("billing event %s not dated after as_of" % eid, ed <= as_of)
        if is_new:
            B("new billing event %s dated in the as_of month" % eid, _ym(ed) == as_of_month)
        items = e.get("items")
        B("billing event %s items is a list" % eid, isinstance(items, list))
        for k, it in enumerate(_list(items)):
            it = _dict(it)
            tag = "%s item %d" % (eid, k)
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ("retainer_fee", "true_up"):
                B("%s: only retainer_fee and true_up billing allowed" % tag, False)
                continue
            amt = _int(it.get("amount"))
            if comp == "retainer_fee":
                m = it.get("month")
                ok_m = isinstance(m, str) and m in TERM_MONTHS
                B("%s: retainer month within Term" % tag, ok_m)
                if not ok_m:
                    continue
                B("%s: retainer invoiced on first day of month" % tag, ed == _month_first(m))
                B("%s: retainer amount is integer" % tag, amt is not None)
                if amt is not None:
                    EQ("%s: retainer fee for %s" % (tag, m), amt, _fee(m))
                retainer_billed.setdefault(m, []).append(amt if amt is not None else 0)
            else:
                qe = it.get("quarter_end")
                ok_q = isinstance(qe, str) and qe in QUARTER_ENDS
                B("%s: true-up quarter_end is a Contract Quarter end" % tag, ok_q)
                if not ok_q:
                    continue
                B("%s: true-up invoiced on last day of quarter" % tag, ed == _date(qe))
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                B("%s: true-up fields are integers" % tag,
                  hq is not None and rate is not None and amt is not None)
                if hq is None or rate is None or amt is None:
                    continue
                B("%s: true-up hours non-negative" % tag, hq >= 0)
                EQ("%s: true-up rate is $160/hour" % tag, rate, OVERAGE_RATE)
                inv.append(("%s: true-up amount = hours x rate" % tag,
                            z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(OVERAGE_RATE)))
                trueup_billed.setdefault(qe, []).append(hq)

    for m in TERM_MONTHS:
        lst = retainer_billed.get(m, [])
        if m in due_months:
            EQ("retainer for %s billed exactly once" % m, len(lst), 1)
        else:
            EQ("retainer for %s not billed before due" % m, len(lst), 0)

    for qe, (due, exp_h, _ms) in due_quarters.items():
        lst = trueup_billed.get(qe, [])
        B("true-up for %s billed at most once" % qe, len(lst) <= 1)
        if due:
            inv.append(("true-up hours billed for quarter ending %s equal overage" % qe,
                        z3.Sum([z3.IntVal(0)] + [z3.IntVal(h) for h in lst]) == z3.IntVal(exp_h)))
        else:
            EQ("no true-up billed before quarter ending %s" % qe, len(lst), 0)

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    old_lines = [(_dict(l), False) for l in _list(ledger.get("recognition"))]
    new_lines = [(_dict(l), True) for l in _list(post.get("recognition"))]
    all_lines = old_lines + new_lines

    line_ids = [l.get("id") for l, _ in all_lines]
    B("recognition line ids present and unique",
      all(isinstance(i, str) and i for i in line_ids) and len(set(line_ids)) == len(line_ids))
    by_id = {}
    for l, _ in all_lines:
        if isinstance(l.get("id"), str):
            by_id.setdefault(l.get("id"), l)

    def bucket_of(l):
        src = _dict(l.get("source"))
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in TERM_MONTHS:
            return ("R", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in QUARTER_ENDS:
            return ("T", src.get("quarter_end"))
        return None

    net = {}
    reversed_targets = []
    for l, is_new in all_lines:
        lid = str(l.get("id"))
        src = _dict(l.get("source"))
        t = src.get("type")
        amt = _int(l.get("amount"))
        period = l.get("period")
        pd = _month_first(period) if isinstance(period, str) and len(period) == 7 else None
        B("recognition %s has valid period" % lid, pd is not None)
        B("recognition %s amount is integer" % lid, amt is not None)
        if pd is None or amt is None:
            continue
        B("recognition %s period not after as_of month" % lid, period <= as_of_month)
        if is_new:
            B("new recognition %s is in the as_of month" % lid, period == as_of_month)

        if t == "retainer_fee":
            m = src.get("month")
            ok = m in TERM_MONTHS
            B("recognition %s retainer month within Term" % lid, ok)
            if not ok:
                continue
            B("recognition %s retainer earned in its month" % lid, period == m)
            EQ("recognition %s retainer amount for %s" % (lid, m), amt, _fee(m))
            net.setdefault(("R", m), []).append(amt)
        elif t == "true_up":
            qe = src.get("quarter_end")
            ok = qe in QUARTER_ENDS
            B("recognition %s true-up quarter_end valid" % lid, ok)
            if not ok:
                continue
            B("recognition %s true-up earned in final month of quarter" % lid, period == qe[:7])
            due, exp_h, _ms = due_quarters[qe]
            B("recognition %s true-up only after quarter end" % lid, due)
            B("recognition %s true-up amount non-negative" % lid, amt >= 0)
            if is_new:
                EQ("recognition %s true-up amount equals overage" % lid, amt, exp_h * OVERAGE_RATE // 4)
            net.setdefault(("T", qe), []).append(amt)
        elif t == "reversal":
            tgt = src.get("reverses")
            reason = src.get("reason")
            B("reversal %s has a reason" % lid, isinstance(reason, str) and reason.strip() != "")
            target = by_id.get(tgt) if isinstance(tgt, str) else None
            B("reversal %s references an existing line" % lid, target is not None and tgt != l.get("id"))
            if target is None:
                continue
            tsrc = _dict(target.get("source"))
            B("reversal %s does not reverse a reversal" % lid, tsrc.get("type") != "reversal")
            tamt = _int(target.get("amount"))
            B("reversal %s amount negative" % lid, amt < 0)
            if tamt is not None:
                EQ("reversal %s undoes exactly the reversed amount" % lid, amt, -tamt)
            reversed_targets.append(tgt)
            b = bucket_of(target)
            if b is not None:
                net.setdefault(b, []).append(amt)
        else:
            B("recognition %s: source type not allowed on this contract" % lid, False)

    B("no line reversed more than once", len(set(reversed_targets)) == len(reversed_targets))

    for m in TERM_MONTHS:
        vals = net.get(("R", m), [])
        exp = _fee(m) if m in due_months else 0
        inv.append(("net retainer revenue for %s" % m,
                    z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals]) == z3.IntVal(exp)))

    for qe, (due, exp_h, _ms) in due_quarters.items():
        vals = net.get(("T", qe), [])
        exp = exp_h * OVERAGE_RATE // 4 if due else 0
        inv.append(("net true-up revenue for quarter ending %s" % qe,
                    z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals]) == z3.IntVal(exp)))

    return {"invariants": inv, "unknown": unknown}
