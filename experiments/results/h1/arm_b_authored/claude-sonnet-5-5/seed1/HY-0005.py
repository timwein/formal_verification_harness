import z3
import datetime

SUPPORT_START = "2026-08-31"
NTE = 39800000
RATES = {"Engagement Manager": 27000, "Senior Consultant": 22500, "Developer": 19500,
         "Consultant": 18000, "QA Analyst": 11500}
# milestone: (amount, effective date)
MS = {"M1": (8300000, "2026-03-16"), "M2": (6250000, "2026-03-16"),
      "M3": (12450000, "2026-03-16"), "M4": (5400000, "2026-07-13")}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of_s = action.get("as_of")
    as_of = _d(as_of_s) or datetime.date(1900, 1, 1)
    sup = _d(SUPPORT_START)
    B = lambda c: z3.BoolVal(bool(c))
    inv = []

    led_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    led_rc = list(ledger.get("recognition") or [])
    new_rc = list(post.get("recognition") or [])
    all_be = led_be + new_be
    all_rc = led_rc + new_rc

    # approvals effective by as_of
    appr = {}
    for a in history.get("approvals") or []:
        dt = _d(a.get("actual_date"))
        m = a.get("milestone")
        if dt is None or m not in MS or dt > as_of:
            continue
        if dt < _d(MS[m][1]):
            continue
        if m not in appr or dt < appr[m]:
            appr[m] = dt

    tcs = {t.get("id"): t for t in history.get("timecards") or []}
    asg = {a.get("id"): a for a in history.get("assignments") or []}

    def tc_hours(t):
        ws = _d(t.get("week_start"))
        h = t.get("hours_q") or []
        out = {}
        if ws is None or len(h) != 7:
            return out
        for i in range(7):
            v = _i(h[i])
            out[ws + datetime.timedelta(days=i)] = v if v is not None else 0
        return out

    def tc_ok(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    def tc_role(t):
        a = asg.get(t.get("assignment"))
        return a.get("role") if a else None

    # ---- structure
    ids = [e.get("id") for e in all_be]
    inv.append(("unique billing event ids", B(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in all_rc]
    inv.append(("unique recognition ids", B(len(rids) == len(set(rids)))))
    inv.append(("new invoices dated at month end as_of",
                B(all(e.get("date") == as_of_s for e in new_be))))

    bad_cat = True
    item_ok = True
    ms_count = {}
    tc_billed = {}
    tc_amount_total = 0
    event_tc_sum = {}
    for e in all_be:
        is_new = e in new_be
        s = 0
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if amt is None:
                bad_cat = False
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                ms_count[m] = ms_count.get(m, 0) + 1
                if m not in MS or amt != MS[m][0]:
                    item_ok = False
                if is_new and m not in appr:
                    item_ok = False
            elif cat == "Timecard":
                t = tcs.get(it.get("timecard"))
                wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
                hq, rate = _i(it.get("hours_q")), _i(it.get("rate"))
                if t is None or wf is None or wt is None or hq is None or rate is None:
                    item_ok = False
                    continue
                role = tc_role(t)
                hrs = tc_hours(t)
                rng = [d for d in hrs if wf <= d <= wt]
                good = (tc_ok(t) and role in RATES and rate == RATES[role]
                        and wf <= wt and wf >= sup and wt <= as_of
                        and wf in hrs and wt in hrs
                        and hq == sum(hrs[d] for d in rng)
                        and amt * 4 == hq * rate)
                if not good:
                    item_ok = False
                k = it.get("timecard")
                tc_billed[k] = tc_billed.get(k, 0) + hq
                tc_amount_total += amt
                s += amt
            else:
                bad_cat = False
        event_tc_sum[e.get("id")] = s
    inv.append(("only permitted billing categories", B(bad_cat)))
    inv.append(("billing items valid (milestone accepted, amounts, rates, hours)", B(item_ok)))
    inv.append(("each milestone billed at most once",
                B(all(c <= 1 for c in ms_count.values()))))
    inv.append(("milestone billing complete for accepted milestones",
                B(all(ms_count.get(m, 0) == 1 for m in appr))))

    # eligible hours and completeness
    elig_total_amt = 0
    elig = {}
    for k, t in tcs.items():
        if not tc_ok(t) or tc_role(t) not in RATES:
            continue
        hrs = tc_hours(t)
        h = sum(v for d, v in hrs.items() if sup <= d <= as_of)
        elig[k] = h
        elig_total_amt += h * RATES[tc_role(t)] // 4
    inv.append(("no timecard billed beyond eligible hours",
                B(all(tc_billed.get(k, 0) <= elig.get(k, 0) for k in tc_billed))))
    inv.append(("hourly fees within NTE", z3.IntVal(tc_amount_total) <= z3.IntVal(NTE)))
    inv.append(("eligible hours invoiced unless NTE binds",
                z3.Or(z3.IntVal(elig_total_amt) > z3.IntVal(NTE),
                      B(all(tc_billed.get(k, 0) == elig[k] for k in elig)))))

    # ---- recognition
    rc_by_id = {r.get("id"): r for r in all_rc}
    ok_types = True
    line_ok = True
    ms_rc = {}
    be_rc = {}
    rev_sum = {}
    net = 0
    be_by_id = {e.get("id"): e for e in all_be}
    for r in all_rc:
        is_new = r in new_rc
        amt = _i(r.get("amount"))
        src = r.get("source") or {}
        ty = src.get("type")
        if amt is None:
            ok_types = False
            continue
        net += amt
        per = r.get("period") or ""
        pd = _d(per + "-01") if len(per) == 7 else None
        if ty == "milestone":
            m = src.get("milestone")
            ms_rc[m] = ms_rc.get(m, 0) + 1
            if is_new:
                if (m not in appr or amt != MS[m][0] or pd is None
                        or (pd.year, pd.month) < (appr[m].year, appr[m].month)
                        or (pd.year, pd.month) > (as_of.year, as_of.month)):
                    line_ok = False
        elif ty == "timecard":
            b = src.get("billing_event")
            be_rc[b] = be_rc.get(b, 0) + 1
            if is_new:
                e = be_by_id.get(b)
                ed = _d(e.get("date")) if e else None
                if (e is None or ed is None or pd is None
                        or amt != event_tc_sum.get(b)
                        or (pd.year, pd.month) != (ed.year, ed.month)):
                    line_ok = False
        elif ty == "reversal":
            o = rc_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if (o is None or amt >= 0 or not isinstance(reason, str) or not reason.strip()):
                if is_new:
                    line_ok = False
                continue
            oa = _i(o.get("amount"))
            if oa is None or (o.get("source") or {}).get("type") == "reversal":
                if is_new:
                    line_ok = False
                continue
            rev_sum[o.get("id")] = rev_sum.get(o.get("id"), 0) + amt
            if oa + rev_sum[o.get("id")] < 0 and is_new:
                line_ok = False
        else:
            ok_types = False
    inv.append(("only permitted recognition sources", B(ok_types)))
    inv.append(("recognition lines valid (earned, amount, period, reversal support)", B(line_ok)))
    inv.append(("reversals do not exceed original lines",
                B(all(rc_by_id[k].get("amount", 0) + v >= 0 for k, v in rev_sum.items()
                      if k in rc_by_id and _i(rc_by_id[k].get("amount")) is not None))))
    inv.append(("milestone revenue recognised once",
                B(all(c <= 1 for c in ms_rc.values()))))
    inv.append(("revenue recognised for each accepted milestone",
                B(all(ms_rc.get(m, 0) == 1 for m in appr))))
    inv.append(("hourly revenue recognised once per invoice",
                B(all(c <= 1 for c in be_rc.values()))))
    inv.append(("hourly revenue recognised for each invoice with time",
                B(all(be_rc.get(k, 0) == 1 for k, v in event_tc_sum.items()
                      if any((i.get("category") == "Timecard") for i in
                             (be_by_id[k].get("items") or []))))))
    price = sum(MS[m][0] for m in MS if _d(MS[m][1]) <= as_of) + NTE
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(net) <= z3.IntVal(price)))

    return {"invariants": inv, "unknown": []}
