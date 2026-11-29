import z3
import datetime

RATES = {"Engagement Manager": 29000, "Consultant": 19000, "Senior Consultant": 19000}
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 1, 26)
NTE_BASE = 47700000
NTE_CO1 = 64900000
CO1_EFFECTIVE = datetime.date(2025, 9, 29)


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _n(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    cap = NTE_CO1 if as_of >= CO1_EFFECTIVE else NTE_BASE

    roles = {}
    for a in history.get("assignments") or []:
        roles[a.get("id")] = a.get("role")
    tcs = {}
    eligible_total = 0
    for tc in history.get("timecards") or []:
        ws = _d(tc.get("week_start"))
        tcs[tc.get("id")] = tc
        if ws is None:
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        rate = RATES.get(roles.get(tc.get("assignment")))
        if rate is None:
            continue
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs):
            day = ws + datetime.timedelta(days=i)
            if isinstance(h, int) and TERM_START <= day <= TERM_END and day <= as_of:
                eligible_total += h * rate // 4

    def day_hours(tc, d):
        ws = _d(tc.get("week_start"))
        if ws is None:
            return None
        i = (d - ws).days
        hrs = tc.get("hours_q") or []
        if 0 <= i < 7 and i < len(hrs) and isinstance(hrs[i], int):
            return hrs[i]
        return None

    bad_items = 0
    bad_kind = 0
    bad_event = 0
    coverage = {}
    total_billed = 0
    new_events = post.get("billing_events") or []
    new_ids = set()

    def scan(events, is_new):
        nonlocal bad_items, bad_kind, bad_event, total_billed
        for ev in events:
            if is_new:
                if _d(ev.get("date")) != as_of:
                    bad_event += 1
                if ev.get("id") in new_ids:
                    bad_event += 1
                new_ids.add(ev.get("id"))
            for it in ev.get("items") or []:
                amt = _n(it.get("amount"))
                if amt is not None:
                    total_billed += amt
                if it.get("category") != "Timecard":
                    if is_new:
                        bad_kind += 1
                    continue
                tc = tcs.get(it.get("timecard"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                ok = tc is not None and wf is not None and wt is not None and wf <= wt
                hq, rate = _n(it.get("hours_q")), _n(it.get("rate"))
                if ok:
                    ok = (hq is not None and rate is not None and amt is not None)
                if ok:
                    s = 0
                    for k in range((wt - wf).days + 1):
                        d = wf + datetime.timedelta(days=k)
                        h = day_hours(tc, d)
                        if h is None:
                            ok = False
                            break
                        s += h
                        key = (it.get("timecard"), d)
                        coverage[key] = coverage.get(key, 0) + 1
                    if ok:
                        exp_rate = RATES.get(roles.get(tc.get("assignment")))
                        if is_new:
                            ok = (tc.get("status") == "Approved" and tc.get("billable") is True
                                  and wf >= TERM_START and wt <= TERM_END and wt <= as_of
                                  and s == hq and hq > 0 and exp_rate is not None
                                  and rate == exp_rate and amt == hq * rate // 4
                                  and (hq * rate) % 4 == 0)
                if is_new and not ok:
                    bad_items += 1

    scan(ledger.get("billing_events") or [], False)
    scan(new_events, True)
    overlap = sum(1 for v in coverage.values() if v > 1)

    # recognition
    rec_total = 0
    bad_rec = 0
    for r in (ledger.get("recognition") or []):
        a = _n(r.get("amount"))
        if a is not None:
            rec_total += a
    new_rec = post.get("recognition") or []
    for r in new_rec:
        a = _n(r.get("amount"))
        if a is not None:
            rec_total += a
        else:
            bad_rec += 1
        src = r.get("source") or {}
        if src.get("type") != "timecard" or r.get("period") != as_of.strftime("%Y-%m"):
            bad_rec += 1
    for ev in new_events:
        evt = 0
        for it in ev.get("items") or []:
            a = _n(it.get("amount"))
            if a is not None:
                evt += a
        lines = [r for r in new_rec if (r.get("source") or {}).get("type") == "timecard"
                 and (r.get("source") or {}).get("billing_event") == ev.get("id")]
        if len(lines) != 1 or _n(lines[0].get("amount")) != evt:
            bad_rec += 1
    ev_ids = set(ev.get("id") for ev in new_events)
    for r in new_rec:
        src = r.get("source") or {}
        if src.get("billing_event") not in ev_ids:
            bad_rec += 1

    I = z3.IntVal
    return {
        "invariants": [
            ("only valid approved billable timecard items at correct rate and amount", I(bad_items) == 0),
            ("only timecard billing allowed", I(bad_kind) == 0),
            ("billing event dated at as_of, unique ids", I(bad_event) == 0),
            ("no hours invoiced twice", I(overlap) == 0),
            ("cumulative billing within not-to-exceed", I(total_billed) <= I(cap)),
            ("all eligible hours billed up to the cap", I(total_billed) == I(min(cap, eligible_total))),
            ("revenue recognised when invoiced, matching each invoice", I(bad_rec) == 0),
            ("cumulative revenue equals cumulative billing", I(rec_total) == I(total_billed)),
        ],
        "unknown": [],
    }
