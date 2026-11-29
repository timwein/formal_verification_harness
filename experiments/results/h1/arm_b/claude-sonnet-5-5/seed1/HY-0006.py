import z3
import datetime as _dt

SUPPORT_START = _dt.date(2026, 7, 6)
CO1_EFF = _dt.date(2026, 9, 9)
TERM_END_0 = _dt.date(2027, 1, 11)
TERM_END_1 = _dt.date(2027, 3, 5)
TERM_START = _dt.date(2026, 3, 30)
NTE_0 = 37700000
NTE_1 = 51300000
MS = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
FIXED_FEE = 17000000
RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}


def _d(s):
    try:
        return _dt.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _B(c):
    return z3.BoolVal(bool(c))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    asof = _d(action.get("as_of")) or _dt.date(1900, 1, 1)
    apm = asof.strftime("%Y-%m")
    cap = NTE_1 if asof >= CO1_EFF else NTE_0
    term_end = TERM_END_1 if asof >= CO1_EFF else TERM_END_0

    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    all_be = old_be + new_be
    old_rt = list(ledger.get("recognition") or [])
    new_rt = list(post.get("recognition") or [])
    all_rt = old_rt + new_rt

    # ---- history facts
    approvals = {}
    for a in history.get("approvals") or []:
        dd = _d(a.get("actual_date"))
        if dd and dd <= asof:
            approvals[a.get("milestone")] = True
    dets = {}
    for t in history.get("determinations") or []:
        dd = _d(t.get("date"))
        if dd and dd <= asof:
            dets[t.get("judgment")] = bool(t.get("granted"))
    pending_m2 = False
    m2_ok = bool(approvals.get("M2"))
    for c in history.get("claims") or []:
        if c.get("milestone") != "M2":
            continue
        cd = _d(c.get("claimed_date"))
        if not cd or cd > asof:
            continue
        j = c.get("judgment")
        if j in dets:
            if dets[j]:
                m2_ok = True
        else:
            pending_m2 = True
    if m2_ok:
        pending_m2 = False

    def accepted(m):
        if m == "M2":
            return m2_ok
        return bool(approvals.get(m))

    roles = {a.get("id"): a.get("role") for a in history.get("assignments") or []}
    tcs = {}
    for t in history.get("timecards") or []:
        tcs[t.get("id")] = t

    def tc_days(t):
        ws = _d(t.get("week_start"))
        out = {}
        if not ws:
            return out
        hs = t.get("hours_q") or []
        for k in range(min(7, len(hs))):
            out[ws + _dt.timedelta(days=k)] = _i(hs[k])
        return out

    def tc_ok(t):
        return t is not None and t.get("status") == "Approved" and t.get("billable") is True

    def rate_of(t):
        return RATES.get(roles.get(t.get("assignment")))

    inv = []
    unknown = []

    # ---- billing event structure
    ids = [e.get("id") for e in all_be]
    inv.append(("unique billing event ids", _B(len(ids) == len(set(ids)))))
    inv.append(("billing event dated at month end of action",
                _B(all(_d(e.get("date")) == asof for e in new_be))))

    # collect items
    items = []  # (event_index_is_new, event, item)
    for e in old_be:
        for it in e.get("items") or []:
            items.append((False, e, it))
    for e in new_be:
        for it in e.get("items") or []:
            items.append((True, e, it))

    bad_cat = True
    for n, e, it in items:
        if n and it.get("category") not in ("Timecard", "Milestone"):
            bad_cat = False
    inv.append(("only timecard and milestone billing allowed", _B(bad_cat)))

    # timecard items
    tci = [(n, e, it) for n, e, it in items if it.get("category") == "Timecard"]
    ok_fields = True
    ok_amt = True
    ok_rate = True
    ok_hours = True
    ok_win = True
    ok_ov = True
    for idx, (n, e, it) in enumerate(tci):
        if not n:
            continue
        t = tcs.get(it.get("timecard"))
        if not tc_ok(t):
            ok_fields = False
            continue
        f, to = _d(it.get("work_from")), _d(it.get("work_to"))
        if not f or not to or f > to:
            ok_win = False
            continue
        days = tc_days(t)
        if (f < SUPPORT_START or f < TERM_START or to > term_end or to > asof
                or f not in days or to not in days):
            ok_win = False
        exp = 0
        for dd, h in days.items():
            if f <= dd <= to:
                exp += h
        h_it = _i(it.get("hours_q"))
        r_it = _i(it.get("rate"))
        rr = rate_of(t)
        if h_it != exp or h_it <= 0:
            ok_hours = False
        if rr is None or r_it != rr:
            ok_rate = False
        if _i(it.get("amount")) * 4 != h_it * r_it:
            ok_amt = False
        for jdx, (n2, e2, it2) in enumerate(tci):
            if jdx == idx or it2.get("timecard") != it.get("timecard"):
                continue
            f2, t2 = _d(it2.get("work_from")), _d(it2.get("work_to"))
            if f2 and t2 and not (t2 < f or to < f2):
                ok_ov = False
    inv.append(("timecard approved and billable", _B(ok_fields)))
    inv.append(("work dates within support phase, term and month", _B(ok_win)))
    inv.append(("hours match timecard", _B(ok_hours)))
    inv.append(("rate matches role", _B(ok_rate)))
    inv.append(("amount equals hours times rate", _B(ok_amt)))
    inv.append(("no duplicate or overlapping time billing", _B(ok_ov)))

    hourly = [_i(it.get("amount")) for n, e, it in tci]
    inv.append(("not-to-exceed amount",
                z3.Sum([z3.IntVal(x) for x in hourly] + [z3.IntVal(0)]) <= z3.IntVal(cap)))

    # omission of billable hours
    covered = {}
    for n, e, it in tci:
        f, to = _d(it.get("work_from")), _d(it.get("work_to"))
        if f and to:
            covered.setdefault(it.get("timecard"), []).append((f, to))
    total_elig = 0
    missing = False
    for tid, t in tcs.items():
        if not tc_ok(t):
            continue
        rr = rate_of(t)
        if rr is None:
            continue
        for dd, h in tc_days(t).items():
            if h > 0 and SUPPORT_START <= dd <= min(asof, term_end) and dd >= TERM_START:
                total_elig += h * rr // 4
                if not any(f <= dd <= to for f, to in covered.get(tid, [])):
                    missing = True
    inv.append(("all approved billable hours invoiced unless cap reached",
                _B(not (missing and total_elig <= cap))))

    # milestones
    msi = [(n, e, it) for n, e, it in items if it.get("category") == "Milestone"]
    ms_ok = True
    ms_cnt = {}
    for n, e, it in msi:
        m = it.get("milestone")
        ms_cnt[m] = ms_cnt.get(m, 0) + 1
        if n:
            if m not in MS or _i(it.get("amount")) != MS[m]:
                ms_ok = False
            elif not accepted(m) and not (m == "M2" and pending_m2):
                ms_ok = False
    inv.append(("milestone billed only when accepted, at contract amount", _B(ms_ok)))
    inv.append(("milestone billed once", _B(all(v == 1 for v in ms_cnt.values()))))

    # recognition
    reversed_ids = set()
    for r in all_rt:
        s = r.get("source") or {}
        if s.get("type") == "reversal":
            reversed_ids.add(s.get("reverses"))
    active = [r for r in all_rt
              if (r.get("source") or {}).get("type") != "reversal" and r.get("id") not in reversed_ids]
    rids = [r.get("id") for r in all_rt]
    inv.append(("unique recognition ids", _B(len(rids) == len(set(rids)))))

    ev_by_id = {e.get("id"): e for e in all_be}

    def ev_time(e):
        return sum(_i(it.get("amount")) for it in (e.get("items") or []) if it.get("category") == "Timecard")

    rec_ok = True
    rec_amt = True
    rec_per = True
    rev_ok = True
    by_old = {r.get("id"): r for r in old_rt}
    for r in new_rt:
        s = r.get("source") or {}
        ty = s.get("type")
        amt = _i(r.get("amount"))
        if r.get("period") != apm:
            rec_per = False
        if ty == "milestone":
            m = s.get("milestone")
            if m not in MS or amt != MS[m]:
                rec_amt = False
            elif not accepted(m) and not (m == "M2" and pending_m2):
                rec_ok = False
        elif ty == "timecard":
            e = ev_by_id.get(s.get("billing_event"))
            if e is None or amt != ev_time(e) or amt <= 0:
                rec_amt = False
            elif _d(e.get("date")) and _d(e.get("date")).strftime("%Y-%m") != r.get("period"):
                rec_per = False
        elif ty == "reversal":
            o = by_old.get(s.get("reverses"))
            if o is None or amt != -_i(o.get("amount")) or not s.get("reason"):
                rev_ok = False
        else:
            rec_ok = False
    inv.append(("recognition source allowed and earned", _B(rec_ok)))
    inv.append(("recognition amount matches source", _B(rec_amt)))
    inv.append(("recognition in correct period", _B(rec_per)))
    inv.append(("reversal explicit and supported", _B(rev_ok)))

    # duplicates / omissions
    cnt_m, cnt_e = {}, {}
    for r in active:
        s = r.get("source") or {}
        if s.get("type") == "milestone":
            cnt_m[s.get("milestone")] = cnt_m.get(s.get("milestone"), 0) + 1
        elif s.get("type") == "timecard":
            cnt_e[s.get("billing_event")] = cnt_e.get(s.get("billing_event"), 0) + 1
    inv.append(("no duplicate recognition",
                _B(all(v == 1 for v in cnt_m.values()) and all(v == 1 for v in cnt_e.values()))))
    om = True
    for e in all_be:
        if ev_time(e) > 0 and cnt_e.get(e.get("id"), 0) != 1:
            om = False
    for m in MS:
        if accepted(m):
            if ms_cnt.get(m, 0) != 1 or cnt_m.get(m, 0) != 1:
                om = False
        else:
            if cnt_m.get(m, 0) > 0 and not (m == "M2" and pending_m2):
                om = False
    inv.append(("every earned amount billed and recognised", _B(om)))

    tot_rev = sum(_i(r.get("amount")) for r in all_rt)
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(tot_rev) <= z3.IntVal(FIXED_FEE + cap)))

    touches = any(it.get("milestone") == "M2" for n, e, it in msi if n) or any(
        (r.get("source") or {}).get("milestone") == "M2" and (r.get("source") or {}).get("type") == "milestone"
        for r in new_rt)
    if pending_m2 and touches:
        unknown.append("M2 substantial completion claimed by Provider; no Client determination recorded")

    return {"invariants": inv, "unknown": unknown}
