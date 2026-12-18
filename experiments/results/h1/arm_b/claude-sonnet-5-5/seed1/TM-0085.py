import z3
import datetime as _dt

NTE = 56700000
TERM_START = _dt.date(2025, 9, 22)
TERM_END = _dt.date(2026, 3, 30)
CO1_EFF = _dt.date(2025, 11, 25)
RATES_OLD = {"Solution Architect": 29000, "Senior Consultant": 24500, "Project Coordinator": 12000}
RATES_NEW = {"Solution Architect": 30500, "Senior Consultant": 27000, "Project Coordinator": 13000}


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, day):
    t = RATES_NEW if day >= CO1_EFF else RATES_OLD
    return t.get(role)


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _d(action.get("as_of")) or _dt.date(1900, 1, 1)
    post = action.get("post") or {}
    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rec = list(ledger.get("recognition") or [])
    new_rec = list(post.get("recognition") or [])
    all_be = old_be + new_be
    all_rec = old_rec + new_rec

    tcs = {t.get("id"): t for t in (history.get("timecards") or []) if isinstance(t, dict)}
    asg = {a.get("id"): a for a in (history.get("assignments") or []) if isinstance(a, dict)}

    def card_hours(t):
        h = list(t.get("hours_q") or [])
        h = [x if _isint(x) else 0 for x in h][:7]
        return h + [0] * (7 - len(h))

    def card_role(t):
        a = asg.get(t.get("assignment"))
        return a.get("role") if a else None

    bad_items = 0
    bad_date = 0
    coverage = {}
    total_billed = 0
    event_totals = {}

    for ev in all_be:
        is_new = ev in new_be
        eid = ev.get("id")
        event_totals.setdefault(eid, 0)
        if is_new and ev.get("date") != action.get("as_of"):
            bad_date += 1
        for it in (ev.get("items") or []):
            try:
                if it.get("category") != "Timecard":
                    if is_new:
                        bad_items += 1
                    continue
                amt = it.get("amount")
                if _isint(amt):
                    total_billed += amt
                    event_totals[eid] += amt
                elif is_new:
                    bad_items += 1
                t = tcs.get(it.get("timecard"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                if wf is None or wt is None or wf > wt:
                    if is_new:
                        bad_items += 1
                    continue
                days = [wf + _dt.timedelta(n) for n in range((wt - wf).days + 1)]
                if t is None:
                    if is_new:
                        bad_items += 1
                    continue
                for d in days:
                    k = (it.get("timecard"), d)
                    coverage[k] = coverage.get(k, 0) + 1
                if not is_new:
                    continue
                ws = _d(t.get("week_start"))
                ok = True
                if ws is None or t.get("status") != "Approved" or t.get("billable") is not True:
                    ok = False
                role = card_role(t)
                if ok:
                    hrs = card_hours(t)
                    s = 0
                    for d in days:
                        i = (d - ws).days
                        if i < 0 or i > 6:
                            ok = False
                            break
                        h = hrs[i]
                        if d > as_of:
                            ok = False
                        if h > 0:
                            s += h
                            if d < TERM_START or d > TERM_END:
                                ok = False
                            r = _rate(role, d)
                            if r is None or r != it.get("rate"):
                                ok = False
                    if ok:
                        if s != it.get("hours_q"):
                            ok = False
                        rt = it.get("rate")
                        if not (_isint(rt) and _isint(it.get("hours_q")) and amt == it["hours_q"] * rt // 4
                                and it["hours_q"] * rt % 4 == 0):
                            ok = False
                if not ok:
                    bad_items += 1
            except Exception:
                if is_new:
                    bad_items += 1

    # duplicates / overlaps on days with hours
    dup = 0
    unbilled = 0
    min_q = None
    for tid, t in tcs.items():
        ws = _d(t.get("week_start"))
        if ws is None:
            continue
        hrs = card_hours(t)
        role = card_role(t)
        for i in range(7):
            d = ws + _dt.timedelta(i)
            c = coverage.get((tid, d), 0)
            if hrs[i] > 0 and c > 1:
                dup += 1
            if c > 1 and hrs[i] <= 0:
                dup += 1
            if (hrs[i] > 0 and c == 0 and t.get("status") == "Approved" and t.get("billable") is True
                    and d <= as_of and TERM_START <= d <= TERM_END):
                r = _rate(role, d)
                if r is not None:
                    unbilled += 1
                    q = r // 4
                    min_q = q if min_q is None else min(min_q, q)
    # coverage on days of unknown cards
    for (tid, d), c in coverage.items():
        if tid not in tcs and c > 0:
            dup += 0

    # as_of must be a month end
    nxt = as_of + _dt.timedelta(1)
    month_end_bad = 0 if (nxt.day == 1 and as_of.year > 1900) else 1

    # recognition
    ev_ids = [e.get("id") for e in all_be]
    rec_ids = [r.get("id") for r in all_rec]
    id_dups = (len(ev_ids) - len(set(ev_ids))) + (len(rec_ids) - len(set(rec_ids)))
    bad_rec = 0
    per_event = {}
    for r in all_rec:
        try:
            src = r.get("source") or {}
            isnew = r in new_rec
            if src.get("type") != "timecard" or src.get("billing_event") not in event_totals or not _isint(r.get("amount")):
                if isnew:
                    bad_rec += 1
                continue
            per_event[src["billing_event"]] = per_event.get(src["billing_event"], 0) + r["amount"]
            if isnew and r.get("period") != str(action.get("as_of"))[:7]:
                bad_rec += 1
        except Exception:
            bad_rec += 1
    mismatch = 0
    for eid, tot in event_totals.items():
        if per_event.get(eid, 0) != tot:
            mismatch += 1

    I = z3.IntVal
    if unbilled > 0:
        omit = I(total_billed) + I(min_q or 0) > I(NTE)
    else:
        omit = z3.BoolVal(True)

    invariants = [
        ("timecard items valid (approved, billable, dates, hours, rate, amount)", I(bad_items) == 0),
        ("billing dated on as_of", I(bad_date) == 0),
        ("as_of is a month end", I(month_end_bad) == 0),
        ("no duplicate billing of work", I(dup) == 0),
        ("not-to-exceed amount", I(total_billed) <= I(NTE)),
        ("no omitted billable hours", omit),
        ("recognition lines valid", I(bad_rec) == 0),
        ("recognition equals billing per event", I(mismatch) == 0),
        ("unique ids", I(id_dups) == 0),
    ]
    return {"invariants": invariants, "unknown": []}
