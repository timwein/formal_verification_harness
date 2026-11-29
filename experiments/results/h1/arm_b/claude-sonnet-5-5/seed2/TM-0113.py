import z3
import datetime
import calendar

TERM_START = "2026-02-09"
TERM_END = "2026-06-04"
NTE = 35600000
DISC_THRESHOLD_Q = 1370 * 4
BASE = {"Engagement Manager": 31500, "Senior Consultant": 21000, "Consultant": 18000,
        "Business Analyst": 13000, "Project Coordinator": 12000}
# CO1 (3/13): SC 225, C 185, BA 135. SC clause prevails over later COs (CO2 has no override).
# CO2 (5/20): BA 145 (its SC 240 is overridden by CO1 clause 1).
CO1 = "2026-03-13"
CO2 = "2026-05-20"


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    return x if isinstance(x, int) else None


def rate_for(role, d):
    if role not in BASE:
        return None
    r = BASE[role]
    if d >= _d(CO1):
        if role == "Senior Consultant":
            r = 22500
        elif role == "Consultant":
            r = 18500
        elif role == "Business Analyst":
            r = 13500
    if d >= _d(CO2):
        if role == "Business Analyst":
            r = 14500
    return r


def disc(r):
    return (r // 100) * 95 // 100 * 100


def _all(l):
    return z3.And(*l) if l else z3.BoolVal(True)


def check(history, ledger, action):
    inv = []
    try:
        history = history or {}
        ledger = ledger or {}
        action = action or {}
        as_of_s = action.get("as_of")
        as_of = _d(as_of_s) if isinstance(as_of_s, str) else None
        post = action.get("post") or {}
        pevents = post.get("billing_events") or []
        precs = post.get("recognition") or []
        term_s, term_e = _d(TERM_START), _d(TERM_END)
        if as_of is None:
            return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
        month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
        inv.append(("posting at month end", z3.BoolVal(month_end)))

        role_of = {}
        for a in history.get("assignments") or []:
            role_of[a.get("id")] = a.get("role")
        tcs = {}
        for t in history.get("timecards") or []:
            tcs[t.get("id")] = t

        def tc_days(tid):
            t = tcs.get(tid)
            if not t:
                return None
            ws = _d(t.get("week_start"))
            hrs = t.get("hours_q") or []
            if ws is None:
                return None
            out = []
            for k in range(7):
                h = hrs[k] if k < len(hrs) and _i(hrs[k]) is not None else 0
                out.append((ws + datetime.timedelta(days=k), h))
            return out

        def range_days(item):
            tid = item.get("timecard")
            days = tc_days(tid)
            f, e = _d(item.get("work_from")), _d(item.get("work_to"))
            if days is None or f is None or e is None:
                return None
            return [(d, h) for d, h in days if f <= d <= e]

        # ledger state
        billed = set()
        cum_q = 0
        cum_amt = 0
        for ev in ledger.get("billing_events") or []:
            for it in ev.get("items") or []:
                if it.get("category") == "Timecard":
                    cum_q += _i(it.get("hours_q")) or 0
                    cum_amt += _i(it.get("amount")) or 0
                    rd = range_days(it)
                    if rd:
                        for d, h in rd:
                            if h > 0:
                                billed.add((it.get("timecard"), d))

        # expected uninvoiced
        cand = []
        for tid, t in tcs.items():
            days = tc_days(tid)
            if days is None:
                continue
            role = role_of.get(t.get("assignment"))
            if t.get("status") != "Approved" or t.get("billable") is not True:
                continue
            if role not in BASE:
                continue
            for d, h in days:
                if h > 0 and term_s <= d <= term_e and d <= as_of and (tid, d) not in billed:
                    cand.append((d, str(tid), h, role))
        cand.sort()
        e_q, e_amt = cum_q, cum_amt
        exp_hours = 0
        exp_total = 0
        stop = False
        for d, tid, h, role in cand:
            r = rate_for(role, d)
            for _ in range(h):
                c = (r if e_q < DISC_THRESHOLD_Q else disc(r)) // 4
                if e_amt + c > NTE:
                    stop = True
                    break
                e_q += 1
                e_amt += c
                exp_hours += 1
                exp_total += c
            if stop:
                break

        # post items
        item_ok = []
        amt_ok = []
        rate_ok = []
        hrs_ok = []
        cat_ok = []
        dup_ok = []
        seen = set()
        run_q = cum_q
        post_amt = 0
        post_q = 0
        for ev in pevents:
            ev_date = _d(ev.get("date")) if isinstance(ev.get("date"), str) else None
            cat_ok.append(ev_date == as_of)
            for it in ev.get("items") or []:
                if it.get("category") != "Timecard":
                    cat_ok.append(False)
                    continue
                tid = it.get("timecard")
                t = tcs.get(tid)
                rd = range_days(it)
                f, e = _d(it.get("work_from")), _d(it.get("work_to"))
                valid = (t is not None and rd is not None and f is not None and e is not None
                         and f <= e and t.get("status") == "Approved" and t.get("billable") is True
                         and role_of.get(t.get("assignment")) in BASE
                         and term_s <= f and e <= term_e and e <= as_of)
                if valid:
                    ws = _d(t.get("week_start"))
                    valid = f >= ws and e <= ws + datetime.timedelta(days=6)
                item_ok.append(z3.BoolVal(bool(valid)))
                ia, ih, ir = _i(it.get("amount")), _i(it.get("hours_q")), _i(it.get("rate"))
                if not valid or ia is None or ih is None or ir is None:
                    amt_ok.append(z3.BoolVal(False))
                    continue
                role = role_of.get(t.get("assignment"))
                exp_a = 0
                exp_h = 0
                allowed = set()
                dupf = True
                for d, h in rd:
                    if h <= 0:
                        continue
                    if (tid, d) in billed or (tid, d) in seen:
                        dupf = False
                    seen.add((tid, d))
                    r = rate_for(role, d)
                    for _ in range(h):
                        if run_q < DISC_THRESHOLD_Q:
                            exp_a += r // 4
                            allowed.add(r)
                        else:
                            exp_a += disc(r) // 4
                            allowed.add(disc(r))
                        run_q += 1
                    exp_h += h
                dup_ok.append(z3.BoolVal(dupf))
                amt_ok.append(z3.IntVal(ia) == z3.IntVal(exp_a))
                hrs_ok.append(z3.IntVal(ih) == z3.IntVal(exp_h))
                rate_ok.append(z3.Or(*[z3.IntVal(ir) == z3.IntVal(x) for x in allowed])
                               if allowed else z3.BoolVal(True))
                post_amt += ia
                post_q += ih

        inv.append(("billing events dated at as_of and only timecard items", _all(cat_ok)))
        inv.append(("timecard items valid (approved, billable, in term, in week)", _all(item_ok)))
        inv.append(("no duplicate billing of worked days", _all(dup_ok)))
        inv.append(("item hours match timecard", _all(hrs_ok)))
        inv.append(("item rate matches role/date/discount", _all(rate_ok)))
        inv.append(("item amount correct", _all(amt_ok)))
        inv.append(("not-to-exceed cap",
                    z3.IntVal(cum_amt) + z3.IntVal(post_amt) <= z3.IntVal(NTE)))
        inv.append(("all approved billable hours invoiced (completeness)",
                    z3.And(z3.IntVal(post_q) == z3.IntVal(exp_hours),
                           z3.IntVal(post_amt) == z3.IntVal(exp_total))))

        # recognition
        ev_tot = {}
        for ev in pevents:
            s = 0
            for it in ev.get("items") or []:
                if it.get("category") == "Timecard":
                    s += _i(it.get("amount")) or 0
            ev_tot[ev.get("id")] = s
        rec_sum = {}
        rec_cnt = {}
        rec_ok = []
        for r in precs:
            src = r.get("source") or {}
            am = _i(r.get("amount"))
            ok = (src.get("type") == "timecard" and src.get("billing_event") in ev_tot
                  and am is not None and am > 0
                  and r.get("period") == as_of.strftime("%Y-%m"))
            rec_ok.append(z3.BoolVal(bool(ok)))
            b = src.get("billing_event")
            rec_sum[b] = rec_sum.get(b, 0) + (am or 0)
            rec_cnt[b] = rec_cnt.get(b, 0) + 1
        inv.append(("recognition lines valid (timecard source, this month, positive)", _all(rec_ok)))
        inv.append(("revenue equals invoiced amount per event",
                    _all([z3.And(z3.IntVal(rec_sum.get(b, 0)) == z3.IntVal(v),
                                 z3.IntVal(rec_cnt.get(b, 0)) == z3.IntVal(1 if v > 0 or b in rec_cnt else 0))
                          for b, v in ev_tot.items() if v > 0 or b in rec_cnt])))
    except Exception:
        inv.append(("posting well-formed", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": []}
