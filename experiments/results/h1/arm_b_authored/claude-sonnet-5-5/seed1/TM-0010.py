import z3
import datetime as _dt

TERM_START = _dt.date(2025, 8, 11)
TERM_END = _dt.date(2025, 12, 16)
NTE = 28100000
ROLES = ("Solution Architect", "Developer")


def _d(s):
    return _dt.date.fromisoformat(s)


def _rate(role, d):
    if role == "Solution Architect":
        return 28500 if d >= _dt.date(2025, 11, 2) else 25500
    if role == "Developer":
        if d >= _dt.date(2025, 11, 2):
            return 22000
        if d >= _dt.date(2025, 10, 12):
            return 19500
        return 18500
    return None


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    bad = {}

    def flag(name, cond):
        bad.setdefault(name, True)
        if not cond:
            bad[name] = False

    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        as_of = _dt.date(2025, 12, 31)
        flag("as_of valid", False)
    post = action.get("post") or {}
    events = list((ledger or {}).get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list((ledger or {}).get("recognition") or []) + list(post.get("recognition") or [])
    new_ev = post.get("billing_events") or []

    assigns = {a.get("id"): a for a in (history or {}).get("assignments", [])}
    tcs = {t.get("id"): t for t in (history or {}).get("timecards", [])}

    def tc_days(tc):
        """list of (date, hours_q, rate) for a timecard, or None."""
        a = assigns.get(tc.get("assignment"))
        if a is None:
            return None
        role = a.get("role")
        if role not in ROLES:
            return None
        ws = _d(tc["week_start"])
        out = []
        for i, h in enumerate(tc["hours_q"]):
            day = ws + _dt.timedelta(days=i)
            out.append((day, h, _rate(role, day)))
        return out

    def eligible(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    # ids unique
    ids = [e.get("id") for e in events]
    flag("unique billing event ids", len(ids) == len(set(ids)))
    for e in new_ev:
        try:
            flag("invoice dated at month end as_of", _d(e.get("date")) == as_of)
        except Exception:
            flag("invoice dated at month end as_of", False)

    cover = {}
    total_billed = 0
    ev_time_total = {}
    for e in events:
        try:
            edate = _d(e.get("date"))
        except Exception:
            flag("invoice dated at month end as_of", False)
            continue
        flag("invoice not after as_of", edate <= as_of)
        ev_sum = 0
        for it in e.get("items", []):
            if it.get("category") != "Timecard":
                flag("only timecard items allowed", False)
                continue
            try:
                tc = tcs.get(it.get("timecard"))
                if tc is None:
                    flag("item timecard exists", False)
                    continue
                days = tc_days(tc)
                if days is None:
                    flag("item assignment and role valid", False)
                    continue
                flag("timecard approved and billable", eligible(tc))
                wf, wt = _d(it["work_from"]), _d(it["work_to"])
                ws = _d(tc["week_start"])
                flag("work range within timecard week",
                     ws <= wf <= wt <= ws + _dt.timedelta(days=6))
                flag("work not after invoice date", wt <= edate)
                eh = 0
                ea = 0
                rates = set()
                for day, h, r in days:
                    if wf <= day <= wt:
                        cover.setdefault(tc["id"], {}).setdefault(day, 0)
                        cover[tc["id"]][day] += 1
                        rates.add(r)
                        if TERM_START <= day <= TERM_END and day <= edate:
                            eh += h
                            ea += h * r // 4
                        elif h > 0:
                            flag("no hours outside term billed", False)
                flag("item hours match timecard", it.get("hours_q") == eh)
                flag("item amount matches day rates", it.get("amount") == ea)
                if len(rates) == 1:
                    flag("item rate matches rate card", it.get("rate") == list(rates)[0])
                amt = it.get("amount")
                flag("amount non-negative", isinstance(amt, int) and amt >= 0)
                ev_sum += amt
                total_billed += amt
            except Exception:
                flag("item well-formed", False)
        ev_time_total[e.get("id")] = (ev_sum, e.get("date"))

    # duplicates
    for t, dd in cover.items():
        for day, c in dd.items():
            tcd = tcs.get(t)
            hrs = 0
            if tcd:
                for d2, h, r in (tc_days(tcd) or []):
                    if d2 == day:
                        hrs = h
            if hrs > 0:
                flag("no duplicate billing of work", c == 1)

    # eligible totals / omissions
    elig_total = 0
    for tc in tcs.values():
        try:
            if not eligible(tc):
                continue
            days = tc_days(tc)
            if days is None:
                continue
            for day, h, r in days:
                if h > 0 and TERM_START <= day <= TERM_END and day <= as_of:
                    elig_total += h * r // 4
        except Exception:
            pass
    flag("not-to-exceed", total_billed <= NTE)
    if elig_total <= NTE:
        for tc in tcs.values():
            try:
                if not eligible(tc):
                    continue
                days = tc_days(tc)
                if days is None:
                    continue
                for day, h, r in days:
                    if h > 0 and TERM_START <= day <= TERM_END and day <= as_of:
                        flag("all approved hours billed",
                             cover.get(tc["id"], {}).get(day, 0) >= 1)
            except Exception:
                pass

    # recognition
    seen = {}
    rec_total = 0
    for r in recs:
        src = r.get("source") or {}
        if src.get("type") != "timecard":
            flag("only timecard recognition allowed", False)
            continue
        be = src.get("billing_event")
        flag("recognition references invoice", be in ev_time_total)
        seen[be] = seen.get(be, 0) + 1
        if be in ev_time_total:
            tot, dt = ev_time_total[be]
            flag("recognition equals invoiced fees", r.get("amount") == tot)
            flag("recognition in invoice month", r.get("period") == str(dt)[:7])
        rec_total += r.get("amount", 0) if isinstance(r.get("amount"), int) else 0
    for be, (tot, dt) in ev_time_total.items():
        flag("each invoice recognised exactly once", seen.get(be, 0) == 1)
    flag("recognition within not-to-exceed", rec_total <= NTE)

    for name, ok in bad.items():
        inv.append((name, z3.BoolVal(bool(ok))))
    inv.append(("cumulative billed within NTE", z3.IntVal(total_billed) <= z3.IntVal(NTE)))
    inv.append(("recognition equals billing", z3.IntVal(rec_total) == z3.IntVal(total_billed)))
    return {"invariants": inv, "unknown": unknown}
