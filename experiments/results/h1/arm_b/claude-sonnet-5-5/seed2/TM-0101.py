import z3
import datetime as _dt

TERM_START = _dt.date(2026, 5, 18)
TERM_END = _dt.date(2027, 2, 9)
RATES = {"Senior Consultant": 20500, "Developer": 19500, "Business Analyst": 15000,
         "QA Analyst": 13000, "Project Coordinator": 13000}
NTE = 110200000


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(d):
    nxt = _dt.date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return nxt - _dt.timedelta(days=1)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of", ""))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    all_be = old_be + new_be
    all_rec = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    roles = {a.get("id"): a.get("role") for a in history.get("assignments", [])}
    cards = {t.get("id"): t for t in history.get("timecards", [])}

    bad_cat = True
    bad_rate = True
    bad_amt = True
    bad_range = True
    bad_hours = True
    bad_card = True
    bad_dup = True
    bad_date = True
    cover = {}
    amounts = []
    be_total = {}

    for be in all_be:
        bd = _d(be.get("date", ""))
        if bd is None or bd > as_of or bd != _month_end(bd):
            bad_date = False
        for it in be.get("items") or []:
            if it.get("category") != "Timecard":
                bad_cat = False
                continue
            amt = it.get("amount", 0)
            hq = it.get("hours_q", 0)
            rate = it.get("rate", 0)
            amounts.append(z3.IntVal(amt))
            be_total[be.get("id")] = be_total.get(be.get("id"), 0) + amt
            if amt * 4 != hq * rate:
                bad_amt = False
            tc = cards.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if tc is None or wf is None or wt is None:
                bad_card = False
                continue
            if tc.get("status") != "Approved" or not tc.get("billable"):
                bad_card = False
            role = roles.get(tc.get("assignment"))
            if role not in RATES or RATES[role] != rate:
                bad_rate = False
            if wf > wt or wf < TERM_START or wt > TERM_END or wt > as_of or (wt > bd if bd else True):
                bad_range = False
                continue
            ws = _d(tc.get("week_start", ""))
            hrs = tc.get("hours_q") or [0] * 7
            if ws is None or len(hrs) != 7:
                bad_card = False
                continue
            tot = 0
            d = wf
            while d <= wt:
                i = (d - ws).days
                if i < 0 or i > 6:
                    bad_range = False
                else:
                    tot += hrs[i]
                    k = (tc.get("id"), d)
                    cover[k] = cover.get(k, 0) + 1
                d += _dt.timedelta(days=1)
            if tot != hq:
                bad_hours = False
    for v in cover.values():
        if v > 1:
            bad_dup = False
    ids = [b.get("id") for b in all_be]
    if len(ids) != len(set(ids)):
        bad_dup = False

    # eligibility / completeness
    elig_total = 0
    missing = False
    for tc in cards.values():
        if tc.get("status") != "Approved" or not tc.get("billable"):
            continue
        role = roles.get(tc.get("assignment"))
        ws = _d(tc.get("week_start", ""))
        hrs = tc.get("hours_q") or [0] * 7
        if ws is None or len(hrs) != 7 or role not in RATES:
            continue
        for i in range(7):
            d = ws + _dt.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of and hrs[i] > 0:
                elig_total += hrs[i] * RATES[role] // 4
                if (tc.get("id"), d) not in cover:
                    missing = True
    complete = True
    if elig_total <= NTE and missing:
        complete = False

    # recognition
    rec_ok = True
    rec_sum = {}
    rids = [r.get("id") for r in all_rec]
    if len(rids) != len(set(rids)):
        rec_ok = False
    be_dates = {b.get("id"): _d(b.get("date", "")) for b in all_be}
    for r in all_rec:
        s = r.get("source") or {}
        if s.get("type") != "timecard":
            rec_ok = False
            continue
        b = s.get("billing_event")
        if b not in be_dates or be_dates[b] is None:
            rec_ok = False
            continue
        if r.get("period") != be_dates[b].strftime("%Y-%m"):
            rec_ok = False
        rec_sum[b] = rec_sum.get(b, 0) + r.get("amount", 0)
    for b, t in be_total.items():
        if rec_sum.get(b, 0) != t:
            rec_ok = False
    for b in rec_sum:
        if b not in be_total:
            rec_ok = False

    inv = [
        ("only timecard items", z3.BoolVal(bad_cat)),
        ("billing date is month end", z3.BoolVal(bad_date)),
        ("timecard approved and billable", z3.BoolVal(bad_card)),
        ("rate matches role", z3.BoolVal(bad_rate)),
        ("amount equals hours times rate", z3.BoolVal(bad_amt)),
        ("work within term and as_of", z3.BoolVal(bad_range)),
        ("hours match timecard", z3.BoolVal(bad_hours)),
        ("no duplicate billing", z3.BoolVal(bad_dup)),
        ("all eligible hours billed", z3.BoolVal(complete)),
        ("not-to-exceed cap", z3.Sum(amounts + [z3.IntVal(0)]) <= z3.IntVal(NTE)),
        ("recognition equals billing", z3.BoolVal(rec_ok)),
    ]
    return {"invariants": inv, "unknown": []}
