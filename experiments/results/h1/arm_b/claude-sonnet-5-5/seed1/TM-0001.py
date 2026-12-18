import z3
from datetime import date, timedelta
import calendar

TERM_START = date(2025, 9, 15)
TERM_END = date(2026, 7, 13)
RATES = {"Engagement Manager": 32000, "Solution Architect": 29000,
         "Developer": 20500, "Senior Consultant": 19500, "QA Analyst": 13500}
NTE = 173900000
THRESH_Q = 4240 * 4
DISC_PCT = 95


def _pd(s):
    try:
        return date.fromisoformat(str(s))
    except Exception:
        return None


def _disc(rate):
    return ((rate // 100) * DISC_PCT // 100) * 100


def _num(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _B(b):
    return z3.BoolVal(bool(b))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _pd(action.get("as_of"))
    unknown = []

    asg = {a.get("id"): a for a in history.get("assignments", []) or []}
    cards = {}
    for c in history.get("timecards", []) or []:
        cards[c.get("id")] = c

    def card_days(c):
        ws = _pd(c.get("week_start"))
        out = {}
        hs = c.get("hours_q") or []
        if ws is None:
            return out
        for i, h in enumerate(hs[:7]):
            if _num(h) is not None:
                out[ws + timedelta(days=i)] = h
        return out

    def card_rate(c):
        a = asg.get(c.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    old_events = list(ledger.get("billing_events", []) or [])
    new_events = list(post.get("billing_events", []) or [])
    old_rec = list(ledger.get("recognition", []) or [])
    new_rec = list(post.get("recognition", []) or [])
    events = [(e, False) for e in old_events] + [(e, True) for e in new_events]
    recs = old_rec + new_rec

    structure = []   # event-level checks
    item_ok = []
    dup_ok = []
    rate_ok = []
    amount_ok = []
    term_ok = []
    cat_ok = []

    month_end_ok = as_of is not None and as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    for e, isnew in events:
        d = _pd(e.get("date"))
        if isnew:
            structure.append(_B(d is not None and as_of is not None and d == as_of))
        else:
            structure.append(_B(d is not None and as_of is not None and d <= as_of))

    ids = [e.get("id") for e, _ in events]
    structure.append(_B(len(ids) == len(set(ids)) and all(i is not None for i in ids)))
    rids = [r.get("id") for r in recs]
    rec_unique = _B(len(rids) == len(set(rids)) and all(i is not None for i in rids))

    # collect timecard items
    flat = []
    for e, isnew in events:
        items = e.get("items") or []
        if isnew and len(items) == 0:
            structure.append(_B(False))
        for it in items:
            if it.get("category") == "Timecard":
                flat.append((_pd(e.get("date")), e, it))
            else:
                cat_ok.append(_B(False))
    flat.sort(key=lambda t: (t[0] or date.max, str(t[2].get("work_from")), str(t[2].get("timecard"))))

    cum = 0
    billed = {}
    total = 0
    for ed, e, it in flat:
        c = cards.get(it.get("timecard"))
        wf, wt = _pd(it.get("work_from")), _pd(it.get("work_to"))
        h, r, amt = _num(it.get("hours_q")), _num(it.get("rate")), _num(it.get("amount"))
        if c is None or wf is None or wt is None or h is None or r is None or amt is None or wf > wt:
            item_ok.append(_B(False))
            continue
        item_ok.append(_B(c.get("status") == "Approved" and c.get("billable") is True))
        days = card_days(c)
        base = card_rate(c)
        if base is None:
            rate_ok.append(_B(False))
            continue
        exp_h = 0
        in_term = True
        ndays = (wt - wf).days + 1
        for k in range(ndays):
            dd = wf + timedelta(days=k)
            if dd not in days:
                in_term = False
                continue
            q = days[dd]
            if not (TERM_START <= dd <= TERM_END) or (ed is not None and dd > ed) or (as_of is not None and dd > as_of):
                in_term = False
            if q > 0:
                exp_h += q
                billed[(c.get("id"), dd)] = billed.get((c.get("id"), dd), 0) + 1
        term_ok.append(_B(in_term))
        item_ok.append(z3.IntVal(h) == z3.IntVal(exp_h))
        dr = _disc(base)
        if cum >= THRESH_Q:
            exp_amt = h * dr // 4
            rate_ok.append(z3.IntVal(r) == z3.IntVal(dr))
        elif cum + h <= THRESH_Q:
            exp_amt = h * base // 4
            rate_ok.append(z3.IntVal(r) == z3.IntVal(base))
        else:
            fq = THRESH_Q - cum
            exp_amt = fq * base // 4 + (h - fq) * dr // 4
            rate_ok.append(_B(r in (base, dr)))
        amount_ok.append(z3.IntVal(amt) == z3.IntVal(exp_amt))
        cum += h
        total += amt
    dup_ok.append(_B(all(v == 1 for v in billed.values())))

    # NTE
    nte_ok = z3.IntVal(total) <= z3.IntVal(NTE)

    # completeness
    complete = True
    if as_of is not None:
        elig = []
        for cid, c in cards.items():
            if c.get("status") != "Approved" or c.get("billable") is not True:
                continue
            base = card_rate(c)
            if base is None:
                continue
            for dd, q in card_days(c).items():
                if q > 0 and TERM_START <= dd <= TERM_END and dd <= as_of:
                    elig.append((dd, str(cid), q, base))
        elig.sort(key=lambda t: (t[0], t[1]))
        cq = 0
        cost = 0
        for dd, cid, q, base in elig:
            dr = _disc(base)
            if cq >= THRESH_Q:
                cost += q * dr // 4
            elif cq + q <= THRESH_Q:
                cost += q * base // 4
            else:
                fq = THRESH_Q - cq
                cost += fq * base // 4 + (q - fq) * dr // 4
            cq += q
        if cost <= NTE:
            complete = all((cid, dd) in billed for dd, cid, q, base in elig)
    complete_inv = _B(complete)

    # recognition
    rec_ok = []
    ev_by_id = {e.get("id"): e for e, _ in events}
    for r in recs:
        s = r.get("source") or {}
        a = _num(r.get("amount"))
        if s.get("type") != "timecard" or a is None or a < 0:
            rec_ok.append(_B(False))
            continue
        e = ev_by_id.get(s.get("billing_event"))
        if e is None:
            rec_ok.append(_B(False))
            continue
        exp = 0
        for it in e.get("items") or []:
            if it.get("category") == "Timecard" and _num(it.get("amount")) is not None:
                exp += it["amount"]
        ed = _pd(e.get("date"))
        per_ok = ed is not None and r.get("period") == "%04d-%02d" % (ed.year, ed.month)
        rec_ok.append(z3.And(z3.IntVal(a) == z3.IntVal(exp), _B(per_ok)))
    # each event with time items has exactly one recognition line
    for e, _ in events:
        has = any(it.get("category") == "Timecard" for it in (e.get("items") or []))
        n = sum(1 for r in recs if (r.get("source") or {}).get("type") == "timecard"
                and (r.get("source") or {}).get("billing_event") == e.get("id"))
        rec_ok.append(_B(n == (1 if has else 0)))
    rec_total = 0
    for r in recs:
        if _num(r.get("amount")) is not None:
            rec_total += r["amount"]

    def allof(lst):
        return z3.And(lst) if lst else z3.BoolVal(True)

    invariants = [
        ("invoice dated at month end covering the month", z3.And(allof(structure), _B(month_end_ok))),
        ("only hourly timecard items allowed", allof(cat_ok)),
        ("timecard approved, billable, hours match", allof(item_ok)),
        ("work dates within term and not future", allof(term_ok)),
        ("no day invoiced twice", allof(dup_ok)),
        ("rate by role and volume discount", allof(rate_ok)),
        ("amount equals hours times rate", allof(amount_ok)),
        ("not-to-exceed cap", nte_ok),
        ("all approved billable hours invoiced", complete_inv),
        ("revenue equals invoiced fees, in invoice month", z3.And(allof(rec_ok), rec_unique)),
        ("cumulative revenue within cap and equals billing",
         z3.And(z3.IntVal(rec_total) <= z3.IntVal(NTE), z3.IntVal(rec_total) == z3.IntVal(total))),
    ]
    return {"invariants": invariants, "unknown": unknown}
