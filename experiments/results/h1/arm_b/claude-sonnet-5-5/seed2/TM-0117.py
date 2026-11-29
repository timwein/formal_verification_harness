import z3
from datetime import date, timedelta

TERM_START = date(2026, 4, 6)
TERM_END = date(2026, 8, 11)
RATES = {"Solution Architect": 30000, "Engagement Manager": 26000,
         "Developer": 18500, "QA Analyst": 15000, "Consultant": 15000}
NTE = 48400000
MONTHLY_MIN = 8250000
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08"]


def _d(s):
    try:
        y, m, d = str(s).split("-")
        return date(int(y), int(m), int(d))
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    return x if isinstance(x, int) else None


def _ok(b):
    return z3.IntVal(1 if b else 0) == z3.IntVal(1)


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of_s = action.get("as_of")
    as_of = _d(as_of_s) or date(1900, 1, 1)
    month = str(as_of_s)[:7]
    post = action.get("post") or {}
    led_ev = list(ledger.get("billing_events") or [])
    led_rc = list(ledger.get("recognition") or [])
    new_ev = list(post.get("billing_events") or [])
    new_rc = list(post.get("recognition") or [])
    events = led_ev + new_ev
    recs = led_rc + new_rc

    assigns = {a.get("id"): a for a in (history.get("assignments") or []) if isinstance(a, dict)}
    tcs = {}
    for t in (history.get("timecards") or []):
        if isinstance(t, dict):
            tcs[t.get("id")] = t

    def tc_rate(t):
        a = assigns.get(t.get("assignment"))
        if not a:
            return None
        return RATES.get(a.get("role"))

    def tc_hours(t, day):
        ws = _d(t.get("week_start"))
        h = t.get("hours_q")
        if ws is None or not isinstance(h, list):
            return 0
        k = (day - ws).days
        if 0 <= k < 7 and k < len(h) and _i(h[k]) is not None:
            return h[k]
        return 0

    # eligible hourly fees
    eligible = 0
    for t in tcs.values():
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        r = tc_rate(t)
        ws = _d(t.get("week_start"))
        if r is None or ws is None:
            continue
        for k in range(7):
            dd = ws + timedelta(days=k)
            if TERM_START <= dd <= TERM_END and dd <= as_of:
                eligible += tc_hours(t, dd) * r // 4

    bad_struct = 0
    bad_items = 0
    dup_days = 0
    marks = {}
    hourly_total = 0
    topup_total = 0
    hourly_by_month = {}
    topup_by_month = {}
    ev_time = {}
    ev_topup = {}
    ids = set()
    dup_ids = 0
    for e in events:
        if not isinstance(e, dict):
            bad_struct += 1
            continue
        eid = e.get("id")
        if eid in ids:
            dup_ids += 1
        ids.add(eid)
        em = str(e.get("date"))[:7]
        ev_time[eid] = 0
        ev_topup[eid] = 0
        for it in (e.get("items") or []):
            if not isinstance(it, dict):
                bad_items += 1
                continue
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if amt is None:
                bad_items += 1
                continue
            if cat == "Timecard":
                t = tcs.get(it.get("timecard"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                hq, rate = _i(it.get("hours_q")), _i(it.get("rate"))
                good = t is not None and wf and wt and hq is not None and rate is not None
                if good:
                    ws = _d(t.get("week_start"))
                    r = tc_rate(t)
                    good = (t.get("status") == "Approved" and t.get("billable") is True
                            and r is not None and ws is not None and rate == r
                            and ws <= wf <= wt <= ws + timedelta(days=6)
                            and wf >= TERM_START and wt <= TERM_END
                            and wt <= _d(e.get("date")) if _d(e.get("date")) else False)
                if good:
                    days = [wf + timedelta(days=k) for k in range((wt - wf).days + 1)]
                    s = sum(tc_hours(t, dd) for dd in days)
                    good = (hq == s and amt * 4 == hq * rate and amt >= 0)
                    for dd in days:
                        key = (it.get("timecard"), dd)
                        marks[key] = marks.get(key, 0) + 1
                        if marks[key] > 1:
                            dup_days += 1
                if not good:
                    bad_items += 1
                hourly_total += amt
                hourly_by_month[em] = hourly_by_month.get(em, 0) + amt
                ev_time[eid] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "minimum_topup":
                if amt < 0:
                    bad_items += 1
                topup_total += amt
                topup_by_month[em] = topup_by_month.get(em, 0) + amt
                ev_topup[eid] += amt
            else:
                bad_items += 1

    # event dates of posted events
    bad_dates = 0
    for e in new_ev:
        if not isinstance(e, dict) or e.get("date") != as_of_s:
            bad_dates += 1

    # topup expectation for the as_of month
    h_m = hourly_by_month.get(month, 0)
    other_topups = topup_total - topup_by_month.get(month, 0)
    if month in TERM_MONTHS:
        need = max(0, MONTHLY_MIN - h_m)
        remaining = max(0, NTE - hourly_total - other_topups)
        exp_topup = min(need, remaining)
    else:
        exp_topup = 0
    act_topup = topup_by_month.get(month, 0)

    # completeness of hourly billing
    prior_topups = other_topups
    cap_h = NTE - prior_topups
    if eligible <= cap_h:
        complete = hourly_total == eligible
    else:
        complete = hourly_total <= cap_h

    # recognition
    rec_bad = 0
    rec_time = {}
    rec_top = {}
    rec_total = 0
    rc_ids = set()
    rc_dup = 0
    ev_month = {e.get("id"): str(e.get("date"))[:7] for e in events if isinstance(e, dict)}
    for r in recs:
        if not isinstance(r, dict):
            rec_bad += 1
            continue
        if r.get("id") in rc_ids:
            rc_dup += 1
        rc_ids.add(r.get("id"))
        amt = _i(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        ty = src.get("type")
        if amt is None:
            rec_bad += 1
            continue
        rec_total += amt
        be = src.get("billing_event")
        if ty in ("timecard", "minimum_topup") and be in ev_month:
            if r.get("period") != ev_month[be]:
                rec_bad += 1
            d = rec_time if ty == "timecard" else rec_top
            d[be] = d.get(be, 0) + amt
        else:
            rec_bad += 1
    for r in new_rc:
        if isinstance(r, dict) and r.get("period") != month:
            rec_bad += 1
    rec_mismatch = 0
    for eid in ev_time:
        if rec_time.get(eid, 0) != ev_time[eid]:
            rec_mismatch += 1
        if rec_top.get(eid, 0) != ev_topup[eid]:
            rec_mismatch += 1

    invs = [
        ("posted event date is as_of", _eq(bad_dates, 0)),
        ("well-formed events", _eq(bad_struct, 0)),
        ("unique billing event ids", _eq(dup_ids, 0)),
        ("valid timecard items and allowed categories", _eq(bad_items, 0)),
        ("no day billed twice", _eq(dup_days, 0)),
        ("all approved billable hours billed within cap", _ok(complete)),
        ("not-to-exceed on billings", _ok(hourly_total + topup_total <= NTE)),
        ("monthly minimum top-up", _eq(act_topup, exp_topup)),
        ("recognition lines valid", _eq(rec_bad, 0)),
        ("unique recognition ids", _eq(rc_dup, 0)),
        ("recognition equals invoiced fees", _eq(rec_mismatch, 0)),
        ("cumulative revenue within not-to-exceed", _ok(rec_total <= NTE)),
    ]
    return {"invariants": invs, "unknown": []}
