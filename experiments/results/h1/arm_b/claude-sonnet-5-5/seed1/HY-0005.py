import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    I = z3.IntVal
    CAP = 39800000
    SUPPORT = datetime.date(2026, 8, 31)
    CO1 = datetime.date(2026, 7, 13)
    MS = {"M1": 8300000, "M2": 6250000, "M3": 12450000, "M4": 5400000}
    RATES = {"Engagement Manager": 27000, "Senior Consultant": 22500,
             "Developer": 19500, "Consultant": 18000, "QA Analyst": 11500}

    def pd(s):
        try:
            return datetime.date.fromisoformat(s)
        except Exception:
            return None

    def num(x):
        try:
            if isinstance(x, bool):
                return 0
            return int(x)
        except Exception:
            return 0

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = pd(action.get("as_of")) or datetime.date(2026, 1, 1)
    as_of_s = as_of.isoformat()
    as_of_m = as_of_s[:7]

    old_ev = list(ledger.get("billing_events") or [])
    new_ev = list(post.get("billing_events") or [])
    events = old_ev + new_ev
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # history facts up to as_of
    approvals = {}
    for a in history.get("approvals") or []:
        d = pd(a.get("actual_date"))
        if d and d <= as_of and a.get("milestone") in MS:
            if a["milestone"] not in approvals or d < approvals[a["milestone"]]:
                approvals[a["milestone"]] = d
    role = {}
    for a in history.get("assignments") or []:
        role[a.get("id")] = a.get("role")
    dayh = {}
    tcs = {}
    for t in history.get("timecards") or []:
        ws = pd(t.get("week_start"))
        if not ws or ws > as_of:
            continue
        r = role.get(t.get("assignment"))
        if t.get("status") == "Approved" and t.get("billable") is True and r in RATES:
            tcs[t.get("id")] = (ws, r)
            hq = t.get("hours_q") or []
            for i in range(min(7, len(hq))):
                dayh[(t.get("id"), ws + datetime.timedelta(days=i))] = num(hq[i])

    def avail(m):
        return m in MS and (m != "M4" or as_of >= CO1)

    inv = []
    cover = {}
    ts_amounts = []
    ev_ts_sum = {}
    ev_by_id = {}
    ms_billed = {}
    struct_ok = True
    struct_bad = []
    ids = [e.get("id") for e in events]
    inv.append(("unique billing event ids", z3.BoolVal(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in recs]
    inv.append(("unique recognition ids", z3.BoolVal(len(rids) == len(set(rids)))))
    inv.append(("new events dated as_of",
                z3.BoolVal(all(e.get("date") == as_of_s for e in new_ev))))

    item_exprs = []
    for e in events:
        ev_by_id[e.get("id")] = e
        ev_ts_sum[e.get("id")] = 0
        for it in e.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard":
                amt = num(it.get("amount"))
                ts_amounts.append(I(amt))
                ev_ts_sum[e.get("id")] += amt
                tid = it.get("timecard")
                wf, wt = pd(it.get("work_from")), pd(it.get("work_to"))
                if tid not in tcs or not wf or not wt or wf > wt:
                    item_exprs.append(z3.BoolVal(False))
                    continue
                ws, r = tcs[tid]
                if (wf < ws or wt > ws + datetime.timedelta(days=6) or wf < SUPPORT
                        or wt > as_of):
                    item_exprs.append(z3.BoolVal(False))
                    continue
                h = 0
                d = wf
                while d <= wt:
                    q = dayh.get((tid, d), 0)
                    h += q
                    if q > 0:
                        cover[(tid, d)] = cover.get((tid, d), 0) + 1
                    d += datetime.timedelta(days=1)
                item_exprs.append(z3.And(
                    I(num(it.get("hours_q"))) == I(h),
                    I(num(it.get("rate"))) == I(RATES[r]),
                    I(amt) * 4 == I(h) * I(RATES[r])))
            elif cat == "Milestone":
                m = it.get("milestone")
                ms_billed[m] = ms_billed.get(m, 0) + 1
                if avail(m) and m in approvals:
                    item_exprs.append(I(num(it.get("amount"))) == I(MS[m]))
                else:
                    item_exprs.append(z3.BoolVal(False))
            else:
                item_exprs.append(z3.BoolVal(False))
    inv.append(("billing items valid", z3.And(item_exprs) if item_exprs else z3.BoolVal(True)))
    inv.append(("no double billing of hours",
                z3.BoolVal(all(v == 1 for v in cover.values()))))
    inv.append(("milestone billed at most once",
                z3.BoolVal(all(v == 1 for v in ms_billed.values()))))
    inv.append(("milestone billing complete",
                z3.BoolVal(all(ms_billed.get(m, 0) == 1 for m in MS
                               if avail(m) and m in approvals))))
    total_ts = z3.Sum(ts_amounts) if ts_amounts else I(0)
    inv.append(("not-to-exceed", total_ts <= I(CAP)))
    # completeness of hours (unless cap would be exceeded)
    comp = []
    for (tid, d), q in dayh.items():
        if q > 0 and SUPPORT <= d <= as_of and (tid, d) not in cover:
            comp.append(total_ts + I(q * RATES[tcs[tid][1]] // 4) > I(CAP))
    inv.append(("approved billable hours invoiced",
                z3.And(comp) if comp else z3.BoolVal(True)))

    # recognition
    by_id = {r.get("id"): r for r in recs}
    net_ms = {}
    ts_rec = {}
    rec_exprs = []
    reversed_ids = []
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = num(r.get("amount"))
        per = r.get("period") or ""
        if per > as_of_m:
            rec_exprs.append(z3.BoolVal(False))
        if t == "milestone":
            m = src.get("milestone")
            if avail(m) and m in approvals and per == approvals[m].isoformat()[:7]:
                rec_exprs.append(I(amt) == I(MS[m]))
                net_ms[m] = net_ms.get(m, 0) + amt
            else:
                rec_exprs.append(z3.BoolVal(False))
        elif t == "timecard":
            be = src.get("billing_event")
            e = ev_by_id.get(be)
            ts_rec[be] = ts_rec.get(be, 0) + 1
            if e is None or per != str(e.get("date"))[:7]:
                rec_exprs.append(z3.BoolVal(False))
            else:
                rec_exprs.append(I(amt) == I(ev_ts_sum[be]))
        elif t == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reversed_ids.append(src.get("reverses"))
            if tgt is None or not src.get("reason") or tgt is r:
                rec_exprs.append(z3.BoolVal(False))
            else:
                rec_exprs.append(I(amt) == I(-num(tgt.get("amount"))))
                ts = tgt.get("source") or {}
                if ts.get("type") == "milestone":
                    net_ms[ts.get("milestone")] = net_ms.get(ts.get("milestone"), 0) + amt
                elif ts.get("type") == "timecard":
                    ts_rec[ts.get("billing_event")] = ts_rec.get(ts.get("billing_event"), 0) - 1
        else:
            rec_exprs.append(z3.BoolVal(False))
    inv.append(("recognition lines valid", z3.And(rec_exprs) if rec_exprs else z3.BoolVal(True)))
    inv.append(("reversal at most once",
                z3.BoolVal(len(reversed_ids) == len(set(reversed_ids)))))
    inv.append(("milestone revenue complete and not duplicated",
                z3.And([I(net_ms.get(m, 0)) == I(MS[m] if (avail(m) and m in approvals) else 0)
                        for m in MS])))
    tc_ok = True
    for e in events:
        has_ts = any((it.get("category") == "Timecard") for it in (e.get("items") or []))
        if has_ts and ts_rec.get(e.get("id"), 0) != 1:
            tc_ok = False
        if not has_ts and ts_rec.get(e.get("id"), 0) != 0:
            tc_ok = False
    inv.append(("time revenue recognised once per invoice", z3.BoolVal(tc_ok)))
    price = 27000000 + (5400000 if as_of >= CO1 else 0)
    inv.append(("revenue within transaction price",
                z3.Sum([I(v) for v in net_ms.values()] + [I(0)]) <= I(price)))
    return {"invariants": inv, "unknown": []}
