import z3
import datetime as _dt

MS = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
SUPPORT_START = _dt.date(2026, 7, 6)
RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}
TERM_END_0 = _dt.date(2027, 1, 11)
TERM_END_1 = _dt.date(2027, 3, 5)
CO1_EFF = _dt.date(2026, 9, 9)
NTE_0 = 37700000
NTE_1 = 51300000
FIXED_FEE = 17000000
M2_ID = "M2"


def _d(s):
    try:
        return _dt.date.fromisoformat(str(s))
    except Exception:
        return None


def _i(x):
    try:
        if isinstance(x, bool):
            return None
        return int(x)
    except Exception:
        return None


def _c(conds):
    return z3.And([z3.BoolVal(True)] + [z3.BoolVal(bool(c)) for c in conds])


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of")) or _dt.date(2100, 1, 1)
    asof_s = as_of.isoformat()

    cap = NTE_1 if as_of >= CO1_EFF else NTE_0
    term_end = TERM_END_1 if as_of >= CO1_EFF else TERM_END_0
    last_day = min(as_of, term_end)

    unknown = []

    # ---------- acceptance ----------
    acc = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        dd = _d(a.get("actual_date"))
        if m in MS and dd and dd <= as_of:
            if m not in acc or dd < acc[m]:
                acc[m] = dd
    claims = [c for c in (history.get("claims") or [])
              if c.get("milestone") == M2_ID and (_d(c.get("claimed_date")) or as_of) <= as_of]
    dets = history.get("determinations") or []
    for c in claims:
        j = c.get("judgment")
        ds = [x for x in dets if x.get("judgment") == j and (_d(x.get("date")) or _dt.date(2100, 1, 1)) <= as_of]
        if not ds:
            if M2_ID not in acc:
                unknown.append("M2 substantial completion claimed; no Client determination recorded")
        else:
            for x in ds:
                if x.get("granted") is True:
                    dd = _d(x.get("date"))
                    if dd and (M2_ID not in acc or dd < acc[M2_ID]):
                        acc[M2_ID] = dd

    # ---------- timecards ----------
    roles = {}
    for a in history.get("assignments") or []:
        roles[a.get("id")] = a.get("role")
    tcs = {}
    eligible_total = 0
    elig_hours = {}
    for t in history.get("timecards") or []:
        tid = t.get("id")
        ws = _d(t.get("week_start"))
        hrs = t.get("hours_q") or []
        role = roles.get(t.get("assignment"))
        tcs[tid] = (t, ws, hrs, role)
        if t.get("status") == "Approved" and t.get("billable") is True and ws and role in RATES:
            h = 0
            for k in range(min(7, len(hrs))):
                d = ws + _dt.timedelta(days=k)
                v = _i(hrs[k]) or 0
                if SUPPORT_START <= d <= last_day:
                    h += v
            elig_hours[tid] = h
            eligible_total += h * RATES[role] // 4

    def range_hours(tid, a, b):
        t, ws, hrs, role = tcs[tid]
        h = 0
        for k in range(min(7, len(hrs))):
            d = ws + _dt.timedelta(days=k)
            if max(a, SUPPORT_START) <= d <= min(b, last_day):
                h += _i(hrs[k]) or 0
        return h

    # ---------- events ----------
    led_events = list(ledger.get("billing_events") or [])
    new_events = list(post.get("billing_events") or [])
    new_ids = set(id(e) for e in new_events)
    all_events = led_events + new_events

    ev_checks = []
    ms_billed = {}
    tc_billed_hours = {}
    tc_ranges = {}
    tc_total = 0
    ev_time_sum = {}
    seen_ids = set()
    for e in all_events:
        eid = e.get("id")
        ev_checks.append(eid not in seen_ids)
        seen_ids.add(eid)
        isnew = id(e) in new_ids
        if isnew:
            ev_checks.append(str(e.get("date")) == asof_s)
        ts = 0
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if cat == "Timecard":
                tid = it.get("timecard")
                a = _d(it.get("work_from"))
                b = _d(it.get("work_to"))
                h = _i(it.get("hours_q"))
                r = _i(it.get("rate"))
                ok = (tid in tcs and a is not None and b is not None and h is not None
                      and r is not None and amt is not None and a <= b)
                if ok:
                    t, ws, hrs, role = tcs[tid]
                    ok = (t.get("status") == "Approved" and t.get("billable") is True
                          and ws is not None and role in RATES
                          and ws <= a and b <= ws + _dt.timedelta(days=6)
                          and a >= SUPPORT_START and b <= last_day
                          and r == RATES[role] and h >= 0 and h <= range_hours(tid, a, b)
                          and amt == h * r // 4 and h * r % 4 == 0)
                    if ok:
                        tc_billed_hours[tid] = tc_billed_hours.get(tid, 0) + h
                        for (a2, b2) in tc_ranges.get(tid, []):
                            if not (b < a2 or b2 < a):
                                ok = False
                        tc_ranges.setdefault(tid, []).append((a, b))
                        tc_total += amt
                        ts += amt
                ev_checks.append(ok)
            elif cat == "Milestone":
                m = it.get("milestone")
                ok = (m in MS and amt == MS[m] and m in acc)
                ms_billed[m] = ms_billed.get(m, 0) + 1
                ev_checks.append(ok)
            else:
                ev_checks.append(False)
        ev_time_sum[eid] = ts
    ev_checks.append(all(v <= 1 for v in ms_billed.values()))
    # event has time items?
    ev_has_time = {}
    for e in all_events:
        ev_has_time[e.get("id")] = any(i.get("category") == "Timecard" for i in (e.get("items") or []))

    hours_ok = all(tc_billed_hours.get(t, 0) <= elig_hours.get(t, 0) for t in tc_billed_hours)
    required_tc = min(cap, eligible_total)

    # ---------- recognition ----------
    led_rec = list(ledger.get("recognition") or [])
    new_rec = list(post.get("recognition") or [])
    all_rec = led_rec + new_rec
    new_rec_ids = set(id(r) for r in new_rec)
    by_id = {}
    for r in all_rec:
        by_id[r.get("id")] = r

    rec_checks = []
    net = {}
    seen_r = set()

    def key_of(r):
        s = r.get("source") or {}
        ty = s.get("type")
        if ty == "milestone":
            return ("milestone", s.get("milestone"))
        if ty == "timecard":
            return ("timecard", s.get("billing_event"))
        return None

    for r in all_rec:
        rid = r.get("id")
        rec_checks.append(rid not in seen_r)
        seen_r.add(rid)
        amt = _i(r.get("amount"))
        s = r.get("source") or {}
        ty = s.get("type")
        if amt is None:
            rec_checks.append(False)
            continue
        if id(r) in new_rec_ids:
            rec_checks.append(str(r.get("period")) == asof_s[:7])
        if ty in ("milestone", "timecard"):
            k = key_of(r)
            net[k] = net.get(k, 0) + amt
            if ty == "milestone":
                rec_checks.append(s.get("milestone") in MS and amt > 0)
            else:
                rec_checks.append(s.get("billing_event") in ev_time_sum and amt > 0)
        elif ty == "reversal":
            tgt = by_id.get(s.get("reverses"))
            reason = s.get("reason")
            ok = (tgt is not None and tgt is not r and isinstance(reason, str) and reason.strip() != ""
                  and amt < 0)
            if ok:
                k = key_of(tgt)
                if k is None:
                    ok = False
                else:
                    net[k] = net.get(k, 0) + amt
            rec_checks.append(ok)
        else:
            rec_checks.append(False)

    ms_rec_ok = []
    for m, a in MS.items():
        want = a if m in acc else 0
        ms_rec_ok.append(net.get(("milestone", m), 0) == want)
    for k in net:
        if k[0] == "milestone" and k[1] not in MS:
            ms_rec_ok.append(False)
    tc_rec_ok = []
    for eid, ssum in ev_time_sum.items():
        want = ssum if ev_has_time.get(eid) else 0
        tc_rec_ok.append(net.get(("timecard", eid), 0) == want)
    for k in net:
        if k[0] == "timecard" and k[1] not in ev_time_sum:
            tc_rec_ok.append(False)
    total_rec = sum(net.values())

    I = z3.IntVal
    invariants = [
        ("billing events valid", _c(ev_checks)),
        ("timecard hours not over-billed", _c([hours_ok])),
        ("timecard billing complete up to NTE",
         I(tc_total) == I(required_tc)),
        ("timecard fees within NTE", I(tc_total) <= I(cap)),
        ("recognition lines valid", _c(rec_checks)),
        ("milestone revenue matches acceptance", _c(ms_rec_ok)),
        ("timecard revenue matches invoiced time", _c(tc_rec_ok)),
        ("cumulative revenue within transaction price",
         I(total_rec) <= I(FIXED_FEE + cap)),
    ]
    return {"invariants": invariants, "unknown": unknown}
