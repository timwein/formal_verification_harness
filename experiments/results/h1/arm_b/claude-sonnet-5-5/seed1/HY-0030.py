import z3
import datetime

START = datetime.date(2026, 6, 22)
NTE = 26600000
M_AMT = {"M1": 5200000, "M2": 10400000, "M3": 10400000, "M4": 3600000}
M_EFF = {"M1": datetime.date(2026, 1, 1), "M2": datetime.date(2026, 1, 1),
         "M3": datetime.date(2026, 1, 1), "M4": datetime.date(2026, 4, 23)}
D_0731 = datetime.date(2026, 7, 31)
D_0916 = datetime.date(2026, 9, 16)


def rate_for(role, d):
    if role == "Consultant":
        return 21000 if d >= D_0916 else 19000
    if role == "Developer":
        if d >= D_0916:
            return 22000
        return 20000 if d >= D_0731 else 19000
    if role == "Project Coordinator":
        return 10500 if d >= D_0916 else 10000
    if role == "Senior Consultant":
        return 24500 if d >= D_0916 else None
    return None


def _d(s):
    return datetime.date.fromisoformat(s)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def eq(a, b):
        return z3.IntVal(int(a)) == z3.IntVal(int(b))

    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        return {"invariants": [("valid as_of", F)], "unknown": []}
    as_m = "%04d-%02d" % (as_of.year, as_of.month)
    post = action.get("post") or {}
    new_be = list(post.get("billing_events") or [])
    new_rc = list(post.get("recognition") or [])
    all_be = list(ledger.get("billing_events") or []) + new_be
    all_rc = list(ledger.get("recognition") or []) + new_rc

    approvals = {}
    for a in history.get("approvals") or []:
        try:
            d = _d(a["actual_date"])
            if d <= as_of:
                if a["milestone"] not in approvals or d < approvals[a["milestone"]]:
                    approvals[a["milestone"]] = d
        except Exception:
            pass
    assign = {a.get("id"): a for a in history.get("assignments") or []}
    tcs = {t.get("id"): t for t in history.get("timecards") or []}

    def tc_days(t):
        out = []
        ws = _d(t["week_start"])
        for i, h in enumerate(t["hours_q"]):
            out.append((ws + datetime.timedelta(days=i), int(h)))
        return out

    def tc_role(t):
        a = assign.get(t.get("assignment"))
        return a.get("role") if a else None

    # ---- ids unique
    ids = [e.get("id") for e in all_be]
    inv.append(("unique billing event ids", z3.BoolVal(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in all_rc]
    inv.append(("unique recognition ids", z3.BoolVal(len(rids) == len(set(rids)))))

    # ---- new event dates
    ok = [T]
    for e in new_be:
        try:
            ok.append(z3.BoolVal(_d(e["date"]) == as_of))
        except Exception:
            ok.append(F)
    inv.append(("invoice dated on month end", z3.And(ok)))

    # ---- billing items
    ms_billed = {}
    cover = {}
    tc_total = 0
    ok_ms = [T]
    ok_tc = [T]
    ok_other = [T]
    ev_tc_sum = {}
    for e in all_be:
        for it in e.get("items") or []:
            cat = it.get("category")
            try:
                if cat == "Milestone":
                    m = it.get("milestone")
                    ms_billed[m] = ms_billed.get(m, 0) + 1
                    if m not in M_AMT or m not in approvals:
                        ok_ms.append(F)
                    else:
                        ok_ms.append(eq(it["amount"], M_AMT[m]))
                        ok_ms.append(z3.BoolVal(approvals[m] >= M_EFF[m]))
                elif cat == "Timecard":
                    t = tcs.get(it.get("timecard"))
                    if t is None:
                        ok_tc.append(F)
                        continue
                    ok_tc.append(z3.BoolVal(t.get("status") == "Approved" and t.get("billable") is True))
                    role = tc_role(t)
                    f, to = _d(it["work_from"]), _d(it["work_to"])
                    ok_tc.append(z3.BoolVal(f <= to))
                    hrs = 0
                    amt = 0
                    rates = set()
                    for d, h in tc_days(t):
                        if f <= d <= to:
                            if h > 0:
                                if d < START or d > as_of:
                                    ok_tc.append(F)
                                r = rate_for(role, d)
                                if r is None:
                                    ok_tc.append(F)
                                    r = 0
                                rates.add(r)
                                hrs += h
                                amt += h * r // 4
                                k = (t["id"], d)
                                cover[k] = cover.get(k, 0) + 1
                    ok_tc.append(eq(it["hours_q"], hrs))
                    ok_tc.append(eq(it["amount"], amt))
                    ok_tc.append(z3.BoolVal(int(it["rate"]) in rates or not rates))
                    ok_tc.append(z3.BoolVal(int(it["hours_q"]) * int(it["rate"]) % 4 == 0))
                    tc_total += int(it["amount"])
                    ev_tc_sum[e.get("id")] = ev_tc_sum.get(e.get("id"), 0) + int(it["amount"])
                else:
                    ok_other.append(F)
            except Exception:
                ok_other.append(F)
    inv.append(("milestone billing matches accepted milestone", z3.And(ok_ms)))
    inv.append(("milestone billed at most once",
                z3.BoolVal(all(v <= 1 for v in ms_billed.values()))))
    inv.append(("timecard items correct (approved, rate, hours, dates)", z3.And(ok_tc)))
    inv.append(("no day billed twice", z3.BoolVal(all(v <= 1 for v in cover.values()))))
    inv.append(("only allowed billing categories", z3.And(ok_other)))
    inv.append(("not-to-exceed", z3.IntVal(tc_total) <= z3.IntVal(NTE)))

    # ---- completeness
    due = 0
    missing = False
    for t in tcs.values():
        try:
            if t.get("status") != "Approved" or t.get("billable") is not True:
                continue
            role = tc_role(t)
            for d, h in tc_days(t):
                if h > 0 and START <= d <= as_of:
                    r = rate_for(role, d) or 0
                    due += h * r // 4
                    if (t["id"], d) not in cover:
                        missing = True
        except Exception:
            pass
    inv.append(("all approved billable hours invoiced unless cap reached",
                z3.Or(z3.BoolVal(not missing), z3.IntVal(due) > z3.IntVal(NTE))))
    inv.append(("all accepted milestones billed",
                z3.BoolVal(all(ms_billed.get(m, 0) >= 1 for m in approvals if m in M_AMT
                               and approvals[m] >= M_EFF[m]))))

    # ---- recognition
    ok_r = [T]
    ms_rec = {}
    ev_rec = {}
    net = 0
    by_id = {r.get("id"): r for r in all_rc}
    reversed_ids = []
    ev_dates = {e.get("id"): e.get("date") for e in all_be}
    for r in all_rc:
        try:
            s = r.get("source") or {}
            ty = s.get("type")
            amt = int(r["amount"])
            net += amt
            if ty == "milestone":
                m = s.get("milestone")
                ms_rec[m] = ms_rec.get(m, 0) + 1
                if m not in M_AMT or m not in approvals:
                    ok_r.append(F)
                else:
                    ok_r.append(eq(amt, M_AMT[m]))
                    ap = approvals[m]
                    ok_r.append(z3.BoolVal(r["period"] == "%04d-%02d" % (ap.year, ap.month)))
            elif ty == "timecard":
                b = s.get("billing_event")
                ev_rec[b] = ev_rec.get(b, 0) + 1
                if b not in ev_dates:
                    ok_r.append(F)
                else:
                    ok_r.append(eq(amt, ev_tc_sum.get(b, 0)))
                    ok_r.append(z3.BoolVal(r["period"] == ev_dates[b][:7]))
            elif ty == "reversal":
                tgt = by_id.get(s.get("reverses"))
                reversed_ids.append(s.get("reverses"))
                ok_r.append(z3.BoolVal(tgt is not None and bool(s.get("reason"))))
                if tgt is not None:
                    ok_r.append(eq(amt, -int(tgt["amount"])))
            else:
                ok_r.append(F)
        except Exception:
            ok_r.append(F)
    inv.append(("recognition lines valid and equal to earned amounts", z3.And(ok_r)))
    inv.append(("recognised once per source",
                z3.BoolVal(all(v <= 1 for v in ms_rec.values()) and
                           all(v <= 1 for v in ev_rec.values()) and
                           len(reversed_ids) == len(set(reversed_ids)))))
    inv.append(("all accepted milestones recognised",
                z3.BoolVal(all(ms_rec.get(m, 0) >= 1 for m in approvals if m in M_AMT
                               and approvals[m] >= M_EFF[m]))))
    need = [e.get("id") for e in all_be if ev_tc_sum.get(e.get("id"), 0) != 0]
    inv.append(("time invoices recognised when invoiced",
                z3.BoolVal(all(ev_rec.get(b, 0) >= 1 for b in need))))
    ok_p = [T]
    for r in new_rc:
        ok_p.append(z3.BoolVal(r.get("period") == as_m or (r.get("source") or {}).get("type") == "milestone"))
    inv.append(("new recognition in current period", z3.And(ok_p)))
    tp = sum(M_AMT[m] for m in approvals if m in M_AMT) + NTE
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(net) <= z3.IntVal(tp)))
    return {"invariants": inv, "unknown": []}
