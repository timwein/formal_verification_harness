import z3
import datetime

TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)
NTE = 75100000  # cents

# role -> list of (effective date, rate in cents per hour), later entries override
RATES = {
    "Solution Architect": [(datetime.date(2000, 1, 1), 28500)],
    "Senior Consultant": [(datetime.date(2000, 1, 1), 24000), (datetime.date(2026, 3, 15), 25500)],
    "Developer": [(datetime.date(2000, 1, 1), 17000), (datetime.date(2026, 3, 15), 19000),
                  (datetime.date(2026, 5, 16), 21000)],
    "QA Analyst": [(datetime.date(2000, 1, 1), 14000), (datetime.date(2026, 3, 15), 15000),
                   (datetime.date(2026, 5, 16), 15500)],
    "Project Coordinator": [(datetime.date(2000, 1, 1), 11500)],
}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _n(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _rate(role, day):
    lst = RATES.get(role)
    if not lst:
        return None
    r = None
    for eff, v in lst:
        if day >= eff:
            r = v
    return r


def _all(lst):
    return z3.And(lst) if lst else z3.BoolVal(True)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    period = "%04d-%02d" % (as_of.year, as_of.month)

    roles = {}
    for a in history.get("assignments", []) or []:
        roles[a.get("id")] = a.get("role")
    cards = {}
    for t in history.get("timecards", []) or []:
        cards[t.get("id")] = t

    led_events = list(ledger.get("billing_events", []) or [])
    new_events = list(post.get("billing_events", []) or [])
    led_rec = list(ledger.get("recognition", []) or [])
    new_rec = list(post.get("recognition", []) or [])
    all_events = led_events + new_events
    all_rec = led_rec + new_rec

    inv = []

    def card_day_hours(tc, day):
        ws = _d(tc.get("week_start"))
        if ws is None:
            return 0
        i = (day - ws).days
        hq = tc.get("hours_q") or []
        if 0 <= i < 7 and i < len(hq) and _n(hq[i]) is not None:
            return hq[i]
        return 0

    def card_role(tc):
        return roles.get(tc.get("assignment"))

    # ---------- posted items ----------
    allowed_cat = []
    elig = []
    range_ok = []
    rate_c = []
    hours_c = []
    amt_c = []
    for ev in new_events:
        allowed_cat.append(z3.BoolVal(ev.get("date") == action.get("as_of")))
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                allowed_cat.append(z3.BoolVal(False))
                continue
            tc = cards.get(it.get("timecard"))
            f, t = _d(it.get("work_from")), _d(it.get("work_to"))
            ok_elig = tc is not None and tc.get("status") == "Approved" and tc.get("billable") is True
            elig.append(z3.BoolVal(bool(ok_elig)))
            if not ok_elig or f is None or t is None:
                range_ok.append(z3.BoolVal(False))
                continue
            ws = _d(tc.get("week_start"))
            rng = (ws is not None and f <= t and f >= ws and t <= ws + datetime.timedelta(days=6)
                   and t <= as_of and f >= TERM_START and t <= TERM_END)
            range_ok.append(z3.BoolVal(bool(rng)))
            role = card_role(tc)
            rf, rt = _rate(role, f), _rate(role, t)
            hrs = 0
            d = f
            n = 0
            while d <= t and n < 400:
                if TERM_START <= d <= TERM_END:
                    hrs += card_day_hours(tc, d)
                d += datetime.timedelta(days=1)
                n += 1
            rate = _n(it.get("rate"))
            hq = _n(it.get("hours_q"))
            am = _n(it.get("amount"))
            if rf is None or rf != rt or rate is None or hq is None or am is None:
                rate_c.append(z3.BoolVal(False))
                continue
            rate_c.append(z3.IntVal(rate) == z3.IntVal(rf))
            hours_c.append(z3.IntVal(hq) == z3.IntVal(hrs))
            amt_c.append(z3.IntVal(am) * 4 == z3.IntVal(hq) * z3.IntVal(rf))
    inv.append(("only timecard items dated at month end", _all(allowed_cat)))
    inv.append(("timecard approved and billable", _all(elig)))
    inv.append(("work range valid, in term, within week, not future", _all(range_ok)))
    inv.append(("rate matches role on work date", _all(rate_c)))
    inv.append(("hours match approved timecard", _all(hours_c)))
    inv.append(("amount equals hours times rate", _all(amt_c)))

    # ---------- duplicates / overlaps ----------
    flat = []
    amounts = []
    for ev in all_events:
        for it in ev.get("items", []) or []:
            if it.get("category") == "Timecard":
                flat.append((it.get("timecard"), _d(it.get("work_from")), _d(it.get("work_to"))))
            a = _n(it.get("amount"))
            amounts.append(a if a is not None else 0)
    dup = []
    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            a, b = flat[i], flat[j]
            if a[0] == b[0] and a[1] and a[2] and b[1] and b[2]:
                if a[1] <= b[2] and b[1] <= a[2]:
                    dup.append(z3.BoolVal(False))
    inv.append(("no hours billed twice", _all(dup)))
    ids = [e.get("id") for e in all_events]
    inv.append(("billing event ids unique", z3.BoolVal(len(ids) == len(set(ids)))))

    # ---------- not to exceed ----------
    inv.append(("not-to-exceed amount", z3.Sum([z3.IntVal(a) for a in amounts] + [z3.IntVal(0)]) <= z3.IntVal(NTE)))

    # ---------- completeness ----------
    E = 0
    missing = []
    for tc in cards.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        role = card_role(tc)
        if ws is None:
            continue
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            h = card_day_hours(tc, day)
            if h <= 0 or day < TERM_START or day > TERM_END or day > as_of:
                continue
            r = _rate(role, day)
            if r is None:
                continue
            E += h * r // 4
            cov = any(x[0] == tc.get("id") and x[1] and x[2] and x[1] <= day <= x[2] for x in flat)
            if not cov:
                missing.append(z3.BoolVal(False))
    if E <= NTE:
        inv.append(("all approved billable hours invoiced", _all(missing)))
    else:
        inv.append(("all approved billable hours invoiced",
                    z3.Sum([z3.IntVal(a) for a in amounts] + [z3.IntVal(0)]) <= z3.IntVal(NTE)))

    # ---------- recognition ----------
    ev_total = {}
    for ev in all_events:
        s = 0
        for it in ev.get("items", []) or []:
            a = _n(it.get("amount"))
            s += a if a is not None else 0
        ev_total[ev.get("id")] = s
    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("recognition ids unique", z3.BoolVal(len(rec_ids) == len(set(rec_ids)))))

    kinds = []
    periods = []
    for r in new_rec:
        src = r.get("source") or {}
        ty = src.get("type")
        kinds.append(z3.BoolVal(ty in ("timecard", "reversal")))
        periods.append(z3.BoolVal(r.get("period") == period))
    inv.append(("recognition source allowed", _all(kinds)))
    inv.append(("recognition in the month posted", _all(periods)))

    rec_by_ev = {}
    for r in all_rec:
        src = r.get("source") or {}
        if src.get("type") == "timecard":
            a = _n(r.get("amount"))
            k = src.get("billing_event")
            rec_by_ev[k] = rec_by_ev.get(k, 0) + (a if a is not None else 0)
    rc = []
    for k, tot in ev_total.items():
        rc.append(z3.IntVal(rec_by_ev.get(k, 0)) == z3.IntVal(tot))
    for k in rec_by_ev:
        if k not in ev_total:
            rc.append(z3.BoolVal(False))
    inv.append(("revenue equals billed amount per invoice", _all(rc)))

    line_ids = set(rec_ids)
    rv = []
    for r in new_rec:
        src = r.get("source") or {}
        if src.get("type") == "reversal":
            a = _n(r.get("amount"))
            ok = (a is not None and a < 0 and src.get("reverses") in line_ids
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
            rv.append(z3.BoolVal(bool(ok)))
    inv.append(("reversals explicit and supported", _all(rv)))

    return {"invariants": inv, "unknown": []}
