import z3
import calendar
from datetime import datetime, date, timedelta

# ---- Contract figures (Statement of Work, Quote-to-Cash Process Redesign) ----
ROLE_RATES = {
    "Engagement Manager": 320,
    "Solution Architect": 290,
    "Developer": 205,
    "Senior Consultant": 195,
    "QA Analyst": 135,
}
TERM_START = date(2025, 9, 15)
TERM_END = date(2026, 7, 13)
NTE_DOLLARS = 1739000
NTE_CENTS = NTE_DOLLARS * 100
DISCOUNT_THRESHOLD_HOURS = 4240
DISCOUNT_THRESHOLD_Q = DISCOUNT_THRESHOLD_HOURS * 4
DISCOUNT_PERCENT = 5
CENTS_PER_QUARTER_HOUR_PER_DOLLAR = 25  # amount_cents = hours_q * rate_dollars * 100 / 4
ALLOWED_BILLING_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}
BILLABLE_STATUS = "Approved"

INVARIANT_NAMES = [
    "billing events well formed",
    "billing dated on action month-end",
    "billing items are approved billable timecards",
    "work dates within term and not after as_of",
    "invoiced hours match timecard and are not re-invoiced",
    "hourly rate matches role and volume discount",
    "invoiced amount equals hours times rate",
    "hourly billing within not-to-exceed",
    "no unsupported billing categories",
    "recognition lines well formed",
    "recognition sources allowed",
    "recognition period is action month",
    "timecard recognition equals billed time once",
    "reversals explicit and match a prior line",
    "recognised revenue not above billed",
]


def _pd(s):
    if isinstance(s, str):
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _ival(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _disc_rate(rate):
    return (rate * (100 - DISCOUNT_PERCENT)) // 100


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _list_of_dicts(container, key):
    v = container.get(key) if isinstance(container, dict) else None
    if isinstance(v, list):
        return [x for x in v if isinstance(x, dict)]
    return []


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _pd(action.get("as_of"))
    as_of_month = f"{as_of.year:04d}-{as_of.month:02d}" if as_of else None

    old_bes = _list_of_dicts(ledger, "billing_events")
    old_rec = _list_of_dicts(ledger, "recognition")
    new_bes = _list_of_dicts(post, "billing_events")
    new_rec = _list_of_dicts(post, "recognition")
    all_bes = old_bes + new_bes
    all_rec = old_rec + new_rec

    timecards = {}
    for t in _list_of_dicts(history, "timecards"):
        timecards.setdefault(t.get("id"), t)
    assignments = {}
    for a in _list_of_dicts(history, "assignments"):
        assignments.setdefault(a.get("id"), a)

    fails = {n: [] for n in INVARIANT_NAMES}
    zex = {n: [] for n in INVARIANT_NAMES}

    def fail(name, msg):
        fails[name].append(msg)

    if as_of is None:
        fail("billing dated on action month-end", "missing or invalid as_of")
    elif not _is_month_end(as_of):
        fail("billing dated on action month-end", "as_of is not a month end")

    # ---- Ledger history: invoiced days and hours before this action ----
    invoiced_days = set()
    billed_terms = [z3.IntVal(0)]
    h_cum = 0
    for be in old_bes:
        for it in be.get("items", []) if isinstance(be.get("items"), list) else []:
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            hq = it.get("hours_q")
            if isinstance(hq, list):
                for i, h in enumerate(hq):
                    hv = _ival(h)
                    if hv and hv > 0:
                        invoiced_days.add((it.get("timecard"), i))
                        h_cum += hv
            amt = _ival(it.get("amount"))
            billed_terms.append(z3.IntVal(amt if amt is not None else 0))

    # ---- New billing events ----
    seen_be_ids = set()
    for be in all_bes:
        bid = be.get("id")
        if bid in seen_be_ids:
            fail("billing events well formed", f"duplicate billing event id {bid}")
        seen_be_ids.add(bid)
    for be in new_bes:
        be_date = _pd(be.get("date"))
        if as_of is not None and be_date != as_of:
            fail("billing dated on action month-end", f"billing event {be.get('id')} not dated as_of")
        if be_date is None or not _is_month_end(be_date):
            fail("billing dated on action month-end", f"billing event {be.get('id')} not on month end")
        items = be.get("items")
        if not isinstance(items, list) or len(items) == 0:
            fail("billing events well formed", f"billing event {be.get('id')} has no items")
            continue
        for it in items:
            if not isinstance(it, dict):
                fail("no unsupported billing categories", "malformed billing item")
                continue
            cat = it.get("category")
            if cat not in ALLOWED_BILLING_CATEGORIES:
                fail("no unsupported billing categories", f"category {cat!r} not in this contract")
                continue
            tc = timecards.get(it.get("timecard"))
            if tc is None:
                fail("billing items are approved billable timecards", f"unknown timecard {it.get('timecard')}")
                continue
            if tc.get("status") != BILLABLE_STATUS or tc.get("billable") is not True:
                fail("billing items are approved billable timecards", f"timecard {tc.get('id')} not approved/billable")
            wf = _pd(it.get("work_from"))
            wt = _pd(it.get("work_to"))
            ws = _pd(tc.get("week_start"))
            if wf is None or wt is None or ws is None or wf > wt:
                fail("work dates within term and not after as_of", f"bad work range on {tc.get('id')}")
                continue
            if not (TERM_START <= wf and wt <= TERM_END):
                fail("work dates within term and not after as_of", f"work outside term on {tc.get('id')}")
            if as_of is not None and wt > as_of:
                fail("work dates within term and not after as_of", f"work after as_of on {tc.get('id')}")

            tch = tc.get("hours_q")
            ih = it.get("hours_q")
            if not (isinstance(tch, list) and isinstance(ih, list) and len(tch) == 7 and len(ih) == 7
                    and all(_ival(x) is not None for x in tch + ih)):
                fail("invoiced hours match timecard and are not re-invoiced", f"malformed hours on {tc.get('id')}")
                continue
            ok_hours = True
            for i in range(7):
                day = ws + timedelta(days=i)
                inr = wf <= day <= wt
                exp_h = tch[i] if inr else 0
                if ih[i] != exp_h or ih[i] < 0:
                    ok_hours = False
                if ih[i] > 0:
                    key = (tc.get("id"), i)
                    if key in invoiced_days:
                        fail("invoiced hours match timecard and are not re-invoiced",
                             f"day {day} of {tc.get('id')} invoiced twice")
                    invoiced_days.add(key)
            if not ok_hours:
                fail("invoiced hours match timecard and are not re-invoiced",
                     f"hours on {tc.get('id')} do not match timecard for the work range")

            a = assignments.get(tc.get("assignment"))
            rate = ROLE_RATES.get(a.get("role")) if a else None
            if rate is None:
                fail("hourly rate matches role and volume discount", f"no role rate for {tc.get('id')}")
                continue
            h_total = sum(ih)
            d_rate = _disc_rate(rate)
            remaining = max(0, DISCOUNT_THRESHOLD_Q - h_cum)
            full_q = min(h_total, remaining)
            disc_q = h_total - full_q
            expected = full_q * rate * CENTS_PER_QUARTER_HOUR_PER_DOLLAR + disc_q * d_rate * CENTS_PER_QUARTER_HOUR_PER_DOLLAR

            rf = _ival(it.get("rate"))
            if full_q == 0:
                rate_ok = rf == d_rate
            elif disc_q == 0:
                rate_ok = rf == rate
            else:
                rate_ok = rf in (rate, d_rate)
            if not rate_ok:
                fail("hourly rate matches role and volume discount", f"rate on {tc.get('id')} wrong")

            amt = _ival(it.get("amount"))
            if amt is None:
                fail("invoiced amount equals hours times rate", f"missing amount on {tc.get('id')}")
                amt_expr = z3.IntVal(0)
            else:
                amt_expr = z3.IntVal(amt)
            zex["invoiced amount equals hours times rate"].append(
                amt_expr == z3.IntVal(expected))
            billed_terms.append(z3.IntVal(amt if amt is not None else 0))
            h_cum += h_total

    # NTE on cumulative hourly billing
    zex["hourly billing within not-to-exceed"].append(
        z3.Sum(billed_terms) <= z3.IntVal(NTE_CENTS))

    # Every new billing event with time must be recognised exactly once (fees earned when invoiced)
    for be in new_bes:
        items = be.get("items") if isinstance(be.get("items"), list) else []
        if not any(isinstance(i, dict) and i.get("category") == "Timecard" for i in items):
            continue
        cnt = sum(1 for r in all_rec
                  if isinstance(r.get("source"), dict) and r["source"].get("type") == "timecard"
                  and r["source"].get("billing_event") == be.get("id"))
        if cnt != 1:
            fail("timecard recognition equals billed time once",
                 f"billing event {be.get('id')} recognised {cnt} times")

    # ---- Recognition lines ----
    rec_ids = {}
    for r in all_rec:
        rid = r.get("id")
        rec_ids[rid] = rec_ids.get(rid, 0) + 1
    for rid, c in rec_ids.items():
        if c > 1:
            fail("recognition lines well formed", f"duplicate recognition id {rid}")

    for r in new_rec:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        stype = src.get("type")
        amt = _ival(r.get("amount"))
        if amt is None:
            fail("recognition lines well formed", f"non-integer amount on {r.get('id')}")
            amt_expr = z3.IntVal(0)
        else:
            amt_expr = z3.IntVal(amt)
        if stype not in ALLOWED_RECOGNITION_SOURCES:
            fail("recognition sources allowed", f"source {stype!r} not in this contract")
            continue
        if as_of_month is None or r.get("period") != as_of_month:
            fail("recognition period is action month", f"line {r.get('id')} not in action month")

        if stype == "timecard":
            beid = src.get("billing_event")
            be = next((b for b in all_bes if b.get("id") == beid), None)
            if be is None:
                fail("timecard recognition equals billed time once", f"unknown billing event {beid}")
                continue
            items = be.get("items") if isinstance(be.get("items"), list) else []
            time_terms = [z3.IntVal(0)]
            for i in items:
                if isinstance(i, dict) and i.get("category") == "Timecard":
                    v = _ival(i.get("amount"))
                    time_terms.append(z3.IntVal(v if v is not None else 0))
            if len(time_terms) == 1:
                fail("timecard recognition equals billed time once", f"{beid} has no time items")
            zex["timecard recognition equals billed time once"].append(
                amt_expr == z3.Sum(time_terms))
            cnt = sum(1 for x in all_rec
                      if isinstance(x.get("source"), dict) and x["source"].get("type") == "timecard"
                      and x["source"].get("billing_event") == beid)
            if cnt != 1:
                fail("timecard recognition equals billed time once", f"{beid} recognised {cnt} times")

        elif stype == "reversal":
            target_id = src.get("reverses")
            target = next((x for x in all_rec if x.get("id") == target_id
                           and x is not r
                           and not (isinstance(x.get("source"), dict) and x["source"].get("type") == "reversal")),
                          None)
            if target is None:
                fail("reversals explicit and match a prior line", f"reversal target {target_id} not found")
                continue
            n_rev = sum(1 for x in all_rec
                        if isinstance(x.get("source"), dict) and x["source"].get("type") == "reversal"
                        and x["source"].get("reverses") == target_id)
            if n_rev != 1:
                fail("reversals explicit and match a prior line", f"{target_id} reversed {n_rev} times")
            reason = src.get("reason")
            if not (isinstance(reason, str) and reason.strip()):
                fail("reversals explicit and match a prior line", "reversal lacks a reason")
            tamt = _ival(target.get("amount"))
            zex["reversals explicit and match a prior line"].append(
                amt_expr == z3.IntVal(-(tamt if tamt is not None else 0)))

    # Revenue recognised cannot exceed billed amounts
    rec_terms = [z3.IntVal(0)]
    for x in all_rec:
        v = _ival(x.get("amount"))
        rec_terms.append(z3.IntVal(v if v is not None else 0))
    zex["recognised revenue not above billed"].append(
        z3.Sum(rec_terms) <= z3.Sum(billed_terms))

    # ---- Assemble ----
    result = []
    for name in INVARIANT_NAMES:
        base = z3.BoolVal(len(fails[name]) == 0)
        exprs = [base] + zex[name]
        result.append((name, z3.And(*exprs)))

    return {"invariants": result, "unknown": []}
