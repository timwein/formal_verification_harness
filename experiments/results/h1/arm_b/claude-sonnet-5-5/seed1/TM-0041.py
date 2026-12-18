import z3
from datetime import date, timedelta

TERM_START = date(2025, 12, 29)
TERM_END = date(2026, 6, 8)
NTE = 454000 * 100
EM_EFFECTIVE = date(2026, 5, 13)
RATES = {"Solution Architect": 25000, "Developer": 17000, "Consultant": 17000,
         "Business Analyst": 16500, "QA Analyst": 11500}
EM_RATE = 31500


def _d(s):
    try:
        y, m, dd = str(s).split("-")
        return date(int(y), int(m), int(dd))
    except Exception:
        return None


def _rate(role, day):
    if role in RATES:
        return RATES[role]
    if role == "Engagement Manager" and day >= EM_EFFECTIVE:
        return EM_RATE
    return None


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _d(action.get("as_of"))
    post = action.get("post") or {}
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}

    assigns = {}
    for a in history.get("assignments", []) or []:
        if isinstance(a, dict):
            assigns[a.get("id")] = a
    tcs = {}
    for t in history.get("timecards", []) or []:
        if isinstance(t, dict):
            tcs[t.get("id")] = t

    def tc_day_hours(tc, day):
        ws = _d(tc.get("week_start"))
        if ws is None:
            return None
        i = (day - ws).days
        hs = tc.get("hours_q") or []
        if 0 <= i < 7 and i < len(hs) and _int(hs[i]) is not None:
            return hs[i]
        return None

    def tc_role(tc):
        a = assigns.get(tc.get("assignment"))
        return a.get("role") if a else None

    bad_item = 0      # item-level errors
    bad_rate = 0
    bad_amount = 0
    bad_hours = 0
    bad_status = 0
    bad_dates = 0
    bad_kind = 0
    bad_event = 0
    bad_rec = 0
    billed = {}
    total_billed = 0
    event_sums = {}

    def add_cover(items_list, validate, evdate_ok=True):
        nonlocal bad_item, bad_rate, bad_amount, bad_hours, bad_status, bad_dates, bad_kind, total_billed
        s = 0
        for it in items_list:
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                if validate:
                    bad_kind += 1
                continue
            amt = _int(it.get("amount"))
            if amt is None:
                if validate:
                    bad_item += 1
                continue
            s += amt
            total_billed += amt
            tc = tcs.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if wf is None or wt is None or wt < wf:
                if validate:
                    bad_dates += 1
                continue
            days = [wf + timedelta(n) for n in range((wt - wf).days + 1)] if (wt - wf).days < 400 else []
            for dy in days:
                key = (it.get("timecard"), dy)
                billed[key] = billed.get(key, 0) + 1
            if not validate:
                continue
            if tc is None:
                bad_item += 1
                continue
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                bad_status += 1
            ws = _d(tc.get("week_start"))
            if ws is None or not days or wf < ws or wt > ws + timedelta(6):
                bad_dates += 1
                continue
            if wf < TERM_START or wt > TERM_END or wt > as_of:
                bad_dates += 1
            role = tc_role(tc)
            hsum = 0
            for dy in days:
                h = tc_day_hours(tc, dy)
                hsum += h or 0
                r = _rate(role, dy)
                if r is None or r != it.get("rate"):
                    bad_rate += 1
                    break
            if _int(it.get("hours_q")) is None or hsum != it.get("hours_q"):
                bad_hours += 1
            r = _int(it.get("rate"))
            h = _int(it.get("hours_q"))
            if r is None or h is None or h * r % 4 != 0 or h * r // 4 != amt:
                bad_amount += 1
        return s

    for ev in ledger.get("billing_events", []) or []:
        if isinstance(ev, dict):
            add_cover(ev.get("items", []) or [], False)

    post_events = [e for e in (post.get("billing_events") or []) if isinstance(e, dict)]
    for ev in post_events:
        if _d(ev.get("date")) != as_of:
            bad_event += 1
        event_sums[ev.get("id")] = add_cover(ev.get("items", []) or [], True)

    # recognition
    ledger_rec = 0
    for r in ledger.get("recognition", []) or []:
        if isinstance(r, dict) and _int(r.get("amount")) is not None:
            ledger_rec += r["amount"]
    post_rec_total = 0
    per_event = {}
    period = "%04d-%02d" % (as_of.year, as_of.month)
    for r in post.get("recognition", []) or []:
        if not isinstance(r, dict) or _int(r.get("amount")) is None:
            bad_rec += 1
            continue
        post_rec_total += r["amount"]
        src = r.get("source") or {}
        if src.get("type") != "timecard":
            bad_kind += 1
            continue
        if r.get("period") != period:
            bad_rec += 1
        per_event.setdefault(src.get("billing_event"), []).append(r["amount"])
    for ev in post_events:
        eid = ev.get("id")
        lst = per_event.get(eid, [])
        if event_sums.get(eid, 0) != 0 or lst:
            if len(lst) != 1 or lst[0] != event_sums.get(eid, 0):
                bad_rec += 1
    pe_ids = set(e.get("id") for e in post_events)
    for k in per_event:
        if k not in pe_ids:
            bad_rec += 1

    dup = sum(1 for v in billed.values() if v > 1)

    # completeness
    missing = 0
    eligible_total = 0
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        if ws is None:
            continue
        role = tc_role(tc)
        for i in range(7):
            dy = ws + timedelta(i)
            if dy < TERM_START or dy > TERM_END or dy > as_of:
                continue
            h = tc_day_hours(tc, dy)
            r = _rate(role, dy)
            if not h or r is None:
                continue
            eligible_total += h * r // 4
            if billed.get((tc.get("id"), dy), 0) < 1:
                missing += 1

    I = z3.IntVal
    inv = [
        ("only timecard items billed / allowed kinds", I(bad_kind) == 0),
        ("item well-formed and on a known timecard", I(bad_item) == 0),
        ("timecard approved and billable", I(bad_status) == 0),
        ("work dates within term, week and as_of", I(bad_dates) == 0),
        ("rate matches role on work date", I(bad_rate) == 0),
        ("hours match timecard", I(bad_hours) == 0),
        ("amount equals hours times rate", I(bad_amount) == 0),
        ("invoice dated at as_of", I(bad_event) == 0),
        ("no duplicate billing of work days", I(dup) == 0),
        ("not-to-exceed cap", I(total_billed) <= I(NTE)),
        ("revenue equals amount invoiced", I(bad_rec) == 0),
        ("cumulative revenue within cap", I(ledger_rec + post_rec_total) <= I(NTE)),
        ("all approved billable hours invoiced unless cap reached",
         z3.Or(I(eligible_total) > I(NTE), I(missing) == 0)),
    ]
    return {"invariants": inv, "unknown": []}
