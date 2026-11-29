import z3
import datetime

TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)
RATES = {"Senior Consultant": 20500, "Developer": 19500, "Business Analyst": 15000,
         "QA Analyst": 13000, "Project Coordinator": 13000}
NTE = 110200000


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _b(x):
    return z3.IntVal(1 if x else 0) == 1


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of_s = action.get("as_of", "")
    as_of = _d(as_of_s)
    post = action.get("post") or {}
    if as_of is None:
        return {"invariants": [("valid as_of date", _b(False))], "unknown": []}

    assign = {a.get("id"): a for a in history.get("assignments", []) or []}
    tcs = {t.get("id"): t for t in history.get("timecards", []) or []}

    def role_rate(tc):
        a = assign.get(tc.get("assignment"))
        return RATES.get(a.get("role")) if a else None

    def day_ok(tc, day):
        return (tc.get("status") == "Approved" and tc.get("billable") is True
                and TERM_START <= day <= TERM_END and day <= as_of)

    def tc_days(tc):
        ws = _d(tc.get("week_start", ""))
        hs = tc.get("hours_q") or []
        if ws is None:
            return {}
        return {ws + datetime.timedelta(days=i): h for i, h in enumerate(hs[:7])}

    # eligible amount
    E = 0
    for t in tcs.values():
        r = role_rate(t)
        if r is None:
            continue
        for day, h in tc_days(t).items():
            if day_ok(t, day):
                E += h * r // 4

    led_events = ledger.get("billing_events", []) or []
    post_events = post.get("billing_events", []) or []
    all_events = list(led_events) + list(post_events)

    bad_kind = 0
    bad_item = 0
    bad_date = 0
    cover = {}
    for ev in post_events:
        if ev.get("date") != as_of_s:
            bad_date += 1
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                bad_kind += 1
                continue
    for ev in post_events:
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                continue
            t = tcs.get(it.get("timecard"))
            f, to = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if t is None or f is None or to is None or f > to:
                bad_item += 1
                continue
            r = role_rate(t)
            days = tc_days(t)
            if r is None:
                bad_item += 1
                continue
            tot = 0
            n = (to - f).days + 1
            ok = True
            for i in range(n):
                dd = f + datetime.timedelta(days=i)
                if dd not in days or not day_ok(t, dd):
                    ok = False
                    break
                tot += days[dd]
            if not ok:
                bad_item += 1
                continue
            if it.get("hours_q") != tot or it.get("rate") != r or it.get("amount") != tot * r // 4 \
               or tot * r % 4 != 0:
                bad_item += 1

    dup = 0
    total_billed = 0
    for ev in all_events:
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                continue
            a = it.get("amount")
            if isinstance(a, int):
                total_billed += a
            t = tcs.get(it.get("timecard"))
            f, to = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
            if t is None or f is None or to is None or f > to:
                continue
            days = tc_days(t)
            for i in range((to - f).days + 1):
                dd = f + datetime.timedelta(days=i)
                if days.get(dd, 0) > 0:
                    k = (it.get("timecard"), dd)
                    cover[k] = cover.get(k, 0) + 1
    dup = sum(1 for v in cover.values() if v > 1)

    # recognition
    led_rec = ledger.get("recognition", []) or []
    post_rec = post.get("recognition", []) or []
    rec_bad = 0
    line_by_id = {}
    for l in list(led_rec) + list(post_rec):
        line_by_id[l.get("id")] = l
    ev_amount = {}
    for ev in all_events:
        s = 0
        for it in ev.get("items", []) or []:
            if it.get("category") == "Timecard" and isinstance(it.get("amount"), int):
                s += it["amount"]
        ev_amount[ev.get("id")] = s
    rec_by_ev = {}
    total_rec = 0
    for l in post_rec:
        src = l.get("source") or {}
        ty = src.get("type")
        if l.get("period") != as_of_s[:7]:
            rec_bad += 1
        if ty == "timecard":
            if src.get("billing_event") not in ev_amount:
                rec_bad += 1
        elif ty == "reversal":
            o = line_by_id.get(src.get("reverses"))
            amt = l.get("amount")
            if (o is None or not src.get("reason") or not isinstance(amt, int)
                    or amt >= 0 or o.get("amount", 0) + amt < 0):
                rec_bad += 1
        else:
            rec_bad += 1
    for l in list(led_rec) + list(post_rec):
        amt = l.get("amount")
        if not isinstance(amt, int):
            rec_bad += 1
            continue
        total_rec += amt
        src = l.get("source") or {}
        if src.get("type") == "timecard":
            k = src.get("billing_event")
            rec_by_ev[k] = rec_by_ev.get(k, 0) + amt
        elif src.get("type") == "reversal":
            o = line_by_id.get(src.get("reverses"))
            if o and (o.get("source") or {}).get("type") == "timecard":
                k = o["source"].get("billing_event")
                rec_by_ev[k] = rec_by_ev.get(k, 0) + amt
    mismatch = 0
    for k, a in ev_amount.items():
        if rec_by_ev.get(k, 0) != a:
            mismatch += 1
    for k in rec_by_ev:
        if k not in ev_amount:
            mismatch += 1

    need = min(NTE, E)
    return {
        "invariants": [
            ("only timecard billing allowed", z3.IntVal(bad_kind) == 0),
            ("invoice dated at as_of", z3.IntVal(bad_date) == 0),
            ("timecard items valid (approved, billable, in term, rate, hours, amount)",
             z3.IntVal(bad_item) == 0),
            ("no double billing of hours", z3.IntVal(dup) == 0),
            ("not-to-exceed cap", z3.IntVal(total_billed) <= z3.IntVal(NTE)),
            ("all eligible hours billed (up to cap)",
             z3.IntVal(total_billed) >= z3.IntVal(need)),
            ("recognition lines valid", z3.IntVal(rec_bad) == 0),
            ("recognition equals billed time per invoice", z3.IntVal(mismatch) == 0),
            ("cumulative revenue within cap", z3.IntVal(total_rec) <= z3.IntVal(NTE)),
        ],
        "unknown": [],
    }
