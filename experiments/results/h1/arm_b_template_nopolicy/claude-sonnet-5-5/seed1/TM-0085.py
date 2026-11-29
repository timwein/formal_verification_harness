import z3
import datetime as _dt

TERM_START = _dt.date(2025, 9, 22)
TERM_END = _dt.date(2026, 3, 30)
NTE = 56700000
CO1_EFFECTIVE = _dt.date(2025, 11, 25)
RATES_OLD = {"Solution Architect": 29000, "Senior Consultant": 24500, "Project Coordinator": 12000}
RATES_NEW = {"Solution Architect": 30500, "Senior Consultant": 27000, "Project Coordinator": 13000}


def _d(s):
    try:
        return _dt.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, day):
    t = RATES_NEW if day >= CO1_EFFECTIVE else RATES_OLD
    return t.get(role)


def _days(a, b):
    out = []
    if a is None or b is None or b < a or (b - a).days > 400:
        return None
    x = a
    while x <= b:
        out.append(x)
        x += _dt.timedelta(days=1)
    return out


def check(history, ledger, action):
    inv = []
    unknown = []
    as_of = _d(action.get("as_of", ""))
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    post = action.get("post", {}) or {}
    new_events = list(post.get("billing_events", []) or [])
    old_events = list((ledger or {}).get("billing_events", []) or [])
    new_rec = list(post.get("recognition", []) or [])
    old_rec = list((ledger or {}).get("recognition", []) or [])
    all_events = old_events + new_events
    all_rec = old_rec + new_rec

    assigns = {a.get("id"): a for a in (history.get("assignments", []) or [])}
    tcs = {}
    for t in (history.get("timecards", []) or []):
        tcs[t.get("id")] = t

    def tc_info(tid):
        t = tcs.get(tid)
        if t is None:
            return None
        ws = _d(t.get("week_start", ""))
        a = assigns.get(t.get("assignment"))
        hrs = t.get("hours_q", [])
        if ws is None or a is None or not isinstance(hrs, list) or len(hrs) != 7:
            return None
        return t, ws, a.get("role"), hrs

    def I(x):
        return z3.IntVal(int(x))

    # ---- item checks for new events
    cat_ok = []
    ev_date_ok = []
    item_ok = []
    for ev in new_events:
        ev_date_ok.append(z3.BoolVal(_d(ev.get("date", "")) == as_of))
        for it in ev.get("items", []) or []:
            if it.get("category") != "Timecard":
                cat_ok.append(z3.BoolVal(False))
                continue
            try:
                tid = it.get("timecard")
                info = tc_info(tid)
                wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
                days = _days(wf, wt)
                if info is None or days is None:
                    item_ok.append(z3.BoolVal(False))
                    continue
                t, ws, role, hrs = info
                good = (t.get("status") == "Approved" and t.get("billable") is True)
                good = good and wf >= TERM_START and wt <= TERM_END and wt <= as_of
                sm = 0
                rates = set()
                for dd in days:
                    k = (dd - ws).days
                    if k < 0 or k > 6:
                        good = False
                        break
                    sm += hrs[k]
                    rates.add(_rate(role, dd))
                if good:
                    if len(rates) != 1 or None in rates:
                        good = False
                if not good:
                    item_ok.append(z3.BoolVal(False))
                    continue
                r = list(rates)[0]
                h = int(it.get("hours_q"))
                item_ok.append(z3.And(I(h) == I(sm), I(h) > 0,
                                      I(it.get("rate")) == I(r),
                                      I(it.get("amount")) * 4 == I(h) * I(r)))
            except Exception:
                item_ok.append(z3.BoolVal(False))
    inv.append(("only timecard billing items", z3.And(cat_ok) if cat_ok else z3.BoolVal(True)))
    inv.append(("invoice dated at month end as_of", z3.And(ev_date_ok) if ev_date_ok else z3.BoolVal(True)))
    inv.append(("timecard items valid, approved, in term, correct hours and rate",
                z3.And(item_ok) if item_ok else z3.BoolVal(True)))

    # ---- coverage / duplicates
    cover = {}
    total_billed = 0
    for ev in all_events:
        for it in ev.get("items", []) or []:
            try:
                total_billed += int(it.get("amount", 0))
            except Exception:
                pass
            if it.get("category") == "Timecard":
                days = _days(_d(it.get("work_from", "")), _d(it.get("work_to", "")))
                for dd in (days or []):
                    key = (it.get("timecard"), dd)
                    cover[key] = cover.get(key, 0) + 1
    dup = any(v > 1 for v in cover.values())
    inv.append(("no hours billed twice", z3.BoolVal(not dup)))
    inv.append(("not-to-exceed amount", I(total_billed) <= I(NTE)))

    # ---- omissions
    elig_total = 0
    missing = False
    for tid in tcs:
        info = tc_info(tid)
        if info is None:
            continue
        t, ws, role, hrs = info
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        for k in range(7):
            dd = ws + _dt.timedelta(days=k)
            if dd < TERM_START or dd > TERM_END or dd > as_of or hrs[k] <= 0:
                continue
            r = _rate(role, dd)
            if r is None:
                continue
            elig_total += hrs[k] * r // 4
            if (tid, dd) not in cover:
                missing = True
    if elig_total <= NTE:
        inv.append(("all approved billable hours invoiced", z3.BoolVal(not missing)))

    # ---- recognition
    rec_ok = []
    for r in new_rec:
        s = r.get("source", {}) or {}
        if s.get("type") != "timecard":
            rec_ok.append(z3.BoolVal(False))
        else:
            rec_ok.append(z3.BoolVal(r.get("period") == as_of.strftime("%Y-%m")))
    inv.append(("recognition only time-based, in current period",
                z3.And(rec_ok) if rec_ok else z3.BoolVal(True)))

    ev_amt = {}
    for ev in all_events:
        ev_amt[ev.get("id")] = sum(int(i.get("amount", 0)) for i in (ev.get("items", []) or [])
                                   if i.get("category") == "Timecard")
    rec_amt = {}
    orphan = False
    for r in all_rec:
        s = r.get("source", {}) or {}
        if s.get("type") == "timecard":
            b = s.get("billing_event")
            if b not in ev_amt:
                orphan = True
            rec_amt[b] = rec_amt.get(b, 0) + int(r.get("amount", 0))
    inv.append(("recognition references an invoice", z3.BoolVal(not orphan)))
    eqs = [I(rec_amt.get(b, 0)) == I(a) for b, a in ev_amt.items()]
    inv.append(("revenue equals billed time per invoice", z3.And(eqs) if eqs else z3.BoolVal(True)))

    return {"invariants": inv, "unknown": unknown}
