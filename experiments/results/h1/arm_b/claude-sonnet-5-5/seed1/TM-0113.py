import z3
import datetime as _dt

CAP = 35600000
TERM_START = _dt.date(2026, 2, 9)
TERM_END = _dt.date(2026, 6, 4)
DISC_THRESHOLD_Q = 1370 * 4
BASE = {"Engagement Manager": 315, "Senior Consultant": 210, "Consultant": 180,
        "Business Analyst": 130, "Project Coordinator": 120}
CO1 = _dt.date(2026, 3, 13)
CO2 = _dt.date(2026, 5, 20)


def _d(s):
    return _dt.date.fromisoformat(s)


def _rate(role, day):
    # dollars; CO1 Senior Consultant clause prevails over CO2 (no express override)
    if role not in BASE:
        return None
    r = BASE[role]
    if day >= CO1:
        if role == "Senior Consultant":
            r = 225
        elif role == "Consultant":
            r = 185
        elif role == "Business Analyst":
            r = 135
    if day >= CO2:
        if role == "Business Analyst":
            r = 145
    return r * 100


def _disc(rc):
    return ((rc // 100) * 95 // 100) * 100


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def check(history, ledger, action):
    inv = []
    unknown = []
    try:
        as_of = _d(action.get("as_of"))
    except Exception:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    post = action.get("post") or {}
    led_be = list((ledger or {}).get("billing_events") or [])
    led_rt = list((ledger or {}).get("recognition") or [])
    new_be = list(post.get("billing_events") or [])
    new_rt = list(post.get("recognition") or [])
    events = led_be + new_be
    recs = led_rt + new_rt

    tcs = {}
    for t in (history or {}).get("timecards") or []:
        tcs[t.get("id")] = t
    asg = {}
    for a in (history or {}).get("assignments") or []:
        asg[a.get("id")] = a

    bad_kind = False
    bad_item = False
    bad_hours = False
    bad_amount_terms = []  # z3 exprs
    bad_status = False
    bad_dates = False
    bad_event = False
    dup = False
    coverage = {}
    cum_q = 0
    total_terms = []
    ev_totals = {}
    ev_period = {}
    seen_ids = set()

    for ev in events:
        eid = ev.get("id")
        if eid in seen_ids:
            bad_event = True
        seen_ids.add(eid)
        try:
            edate = _d(ev.get("date"))
            ev_period[eid] = ev["date"][:7]
            if edate > as_of:
                bad_event = True
        except Exception:
            bad_event = True
            edate = None
        ev_totals[eid] = 0
        for it in ev.get("items") or []:
            if it.get("category") != "Timecard":
                bad_kind = True
                continue
            try:
                tc = tcs.get(it.get("timecard"))
                if tc is None:
                    bad_item = True
                    continue
                if tc.get("status") != "Approved" or tc.get("billable") is not True:
                    bad_status = True
                a = asg.get(tc.get("assignment"))
                role = a.get("role") if a else None
                ws = _d(tc["week_start"])
                wf = _d(it["work_from"])
                wt = _d(it["work_to"])
                if wf > wt or (edate is not None and wt > edate) or wt > as_of:
                    bad_dates = True
                amt = it.get("amount")
                hq = it.get("hours_q")
                if not _isint(amt) or not _isint(hq):
                    bad_item = True
                    continue
                exp_q = 0
                exp_amt = 0
                d = wf
                n = 0
                while d <= wt and n < 400:
                    n += 1
                    idx = (d - ws).days
                    if idx < 0 or idx > 6 or d < TERM_START or d > TERM_END:
                        bad_dates = True
                    else:
                        h = tc["hours_q"][idx]
                        if h > 0:
                            rc = _rate(role, d)
                            if rc is None:
                                bad_item = True
                            else:
                                pre = max(0, min(h, DISC_THRESHOLD_Q - cum_q))
                                post_h = h - pre
                                exp_amt += pre * rc // 4 + post_h * _disc(rc) // 4
                            exp_q += h
                            cum_q += h
                            key = (tc["id"], d)
                            if key in coverage:
                                dup = True
                            coverage[key] = True
                    d += _dt.timedelta(days=1)
                if exp_q != hq:
                    bad_hours = True
                bad_amount_terms.append(z3.IntVal(amt) == z3.IntVal(exp_amt))
                total_terms.append(z3.IntVal(amt))
                ev_totals[eid] += amt
            except Exception:
                bad_item = True

    inv.append(("only allowed billing categories", z3.BoolVal(not bad_kind)))
    inv.append(("billing items well formed", z3.BoolVal(not bad_item)))
    inv.append(("unique valid billing events", z3.BoolVal(not bad_event)))
    inv.append(("timecards approved and billable", z3.BoolVal(not bad_status)))
    inv.append(("work dates within term, week and invoice date", z3.BoolVal(not bad_dates)))
    inv.append(("hours match timecards", z3.BoolVal(not bad_hours)))
    inv.append(("no hours billed twice", z3.BoolVal(not dup)))
    inv.append(("amount equals rate and discount", z3.And(bad_amount_terms) if bad_amount_terms else z3.BoolVal(True)))
    total = z3.Sum(total_terms) if total_terms else z3.IntVal(0)
    inv.append(("not-to-exceed amount", total <= z3.IntVal(CAP)))

    # omissions
    uninv = []
    try:
        for tid, tc in tcs.items():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            a = asg.get(tc.get("assignment"))
            role = a.get("role") if a else None
            ws = _d(tc["week_start"])
            for i in range(7):
                d = ws + _dt.timedelta(days=i)
                h = tc["hours_q"][i]
                if h > 0 and TERM_START <= d <= min(TERM_END, as_of) and (tid, d) not in coverage:
                    rc = _rate(role, d)
                    if rc is not None:
                        uninv.append((d, tid, rc))
    except Exception:
        pass
    if uninv:
        uninv.sort()
        d, tid, rc = uninv[0]
        price = _disc(rc) // 4 if cum_q >= DISC_THRESHOLD_Q else rc // 4
        inv.append(("approved hours invoiced unless cap reached",
                    z3.IntVal(CAP) - total < z3.IntVal(price)))
    else:
        inv.append(("approved hours invoiced unless cap reached", z3.BoolVal(True)))

    # recognition
    bad_rec = False
    rec_by_id = {}
    for r in recs:
        rec_by_id[r.get("id")] = r
    if len(rec_by_id) != len(recs):
        bad_rec = True
    sums = {k: 0 for k in ev_totals}
    rev_total = []
    for r in recs:
        try:
            src = r.get("source") or {}
            amt = r.get("amount")
            if not _isint(amt):
                bad_rec = True
                continue
            rev_total.append(z3.IntVal(amt))
            t = src.get("type")
            if t == "timecard":
                be = src.get("billing_event")
                if be not in ev_totals or amt < 0:
                    bad_rec = True
                else:
                    sums[be] += amt
                    if r.get("period") != ev_period.get(be):
                        bad_rec = True
            elif t == "reversal":
                tgt = rec_by_id.get(src.get("reverses"))
                if (tgt is None or amt >= 0 or not src.get("reason")
                        or tgt is r or -amt > tgt.get("amount", 0)):
                    bad_rec = True
            else:
                bad_rec = True
        except Exception:
            bad_rec = True
    inv.append(("recognition lines valid", z3.BoolVal(not bad_rec)))
    inv.append(("revenue equals amount invoiced per event",
                z3.And([z3.IntVal(sums[k]) == z3.IntVal(ev_totals[k]) for k in ev_totals])
                if ev_totals else z3.BoolVal(True)))
    rt = z3.Sum(rev_total) if rev_total else z3.IntVal(0)
    inv.append(("cumulative revenue within cap and invoiced", z3.And(rt <= total, rt <= z3.IntVal(CAP), rt >= 0)))

    return {"invariants": inv, "unknown": unknown}
