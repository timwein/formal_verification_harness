import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (Time and Materials), Quote-to-Cash Process Redesign
# Provider: Quorum Peak Technologies, Inc.   Client: City of Easton Falls
# Agreement date 2026-03-13.  No change orders are in effect.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 3, 13)
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
NTE_CENTS = 89900000  # $899,000 cap on total fees for hourly Services

RATES = {  # cents per hour, by role
    "Senior Consultant": 24000,
    "Developer": 14500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _all(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of = _d(action.get("as_of"))
    post = _dct(action.get("post"))
    post_events = [e for e in _lst(post.get("billing_events"))]
    post_recs = [r for r in _lst(post.get("recognition"))]
    led_events = [e for e in _lst(ledger.get("billing_events"))]
    led_recs = [r for r in _lst(ledger.get("recognition"))]

    # ---- posting date -------------------------------------------------------
    if as_of is not None:
        last = calendar.monthrange(as_of.year, as_of.month)[1]
        inv.append(("action posted at a month end",
                    z3.And(z3.IntVal(as_of.day) == z3.IntVal(last),
                           z3.IntVal(as_of.toordinal()) >= z3.IntVal(AGREEMENT_DATE.toordinal()))))
    else:
        inv.append(("action posted at a month end", z3.BoolVal(False)))
    as_of_ord = as_of.toordinal() if as_of else 0
    as_of_ym = as_of.strftime("%Y-%m") if as_of else None

    # ---- history ------------------------------------------------------------
    assignments = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            assignments[a["id"]] = a
    timecards = {}
    for t in _lst(history.get("timecards")):
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            timecards[t["id"]] = t

    def tc_role(tc):
        a = assignments.get(tc.get("assignment"))
        if not a:
            return None
        return a.get("role")

    def tc_day_hours(tc):
        """dict ordinal -> hours_q for the timecard's week"""
        ws = _d(tc.get("week_start"))
        hrs = _lst(tc.get("hours_q"))
        out = {}
        if ws is None:
            return out
        for i in range(min(7, len(hrs))):
            h = _i(hrs[i])
            out[(ws + datetime.timedelta(days=i)).toordinal()] = h if h is not None else 0
        return out

    # ---- billing events / items ---------------------------------------------
    all_events = [(e, False) for e in led_events if isinstance(e, dict)] + \
                 [(e, True) for e in post_events if isinstance(e, dict)]
    bad_post_event = any(not isinstance(e, dict) for e in post_events)

    items = []  # (event_id, item, is_post)
    billed_vals = []
    event_tc_amount = {}
    for e, is_post in all_events:
        eid = e.get("id")
        tot = 0
        for it in _lst(e.get("items")):
            if not isinstance(it, dict):
                if is_post:
                    bad_post_event = True
                continue
            items.append((eid, it, is_post))
            amt = _i(it.get("amount"))
            if amt is not None:
                billed_vals.append(amt)
                if it.get("category") == "Timecard":
                    tot += amt
        if isinstance(eid, str):
            event_tc_amount[eid] = event_tc_amount.get(eid, 0) + tot

    billed_total = _sum(billed_vals)
    billed_total_int = sum(billed_vals)

    # event ids unique, event dates == as_of
    ev_ids = [e.get("id") for e, _ in all_events]
    dup_ev = []
    for e, is_post in all_events:
        if is_post:
            eid = e.get("id")
            if not isinstance(eid, str) or ev_ids.count(eid) != 1:
                dup_ev.append(z3.BoolVal(False))
    inv.append(("billing event ids unique", _all(dup_ev + ([z3.BoolVal(False)] if bad_post_event else []))))

    date_conds = []
    for e, is_post in all_events:
        if is_post:
            ed = _d(e.get("date"))
            if ed is None or as_of is None:
                date_conds.append(z3.BoolVal(False))
            else:
                date_conds.append(z3.IntVal(ed.toordinal()) == z3.IntVal(as_of_ord))
    inv.append(("invoice dated on the posting month end", _all(date_conds)))

    # per post-item checks
    cat_c, appr_c, rate_c, amt_c, hrs_c, dates_c = [], [], [], [], [], []
    for eid, it, is_post in items:
        if not is_post:
            continue
        if it.get("category") not in ALLOWED_ITEM_CATEGORIES:
            cat_c.append(z3.BoolVal(False))
            continue
        tc = timecards.get(it.get("timecard"))
        hq = _i(it.get("hours_q"))
        rate = _i(it.get("rate"))
        amt = _i(it.get("amount"))
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if tc is None:
            appr_c.append(z3.BoolVal(False))
            continue
        appr_c.append(z3.BoolVal(tc.get("status") == "Approved" and tc.get("billable") is True))
        role = tc_role(tc)
        if role not in RATES or rate is None:
            rate_c.append(z3.BoolVal(False))
        else:
            rate_c.append(z3.IntVal(rate) == z3.IntVal(RATES[role]))
        if hq is None or rate is None or amt is None:
            amt_c.append(z3.BoolVal(False))
        else:
            amt_c.append(z3.And(z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate),
                                z3.IntVal(hq) > 0))
        ws = _d(tc.get("week_start"))
        if wf is None or wt is None or ws is None or as_of is None:
            dates_c.append(z3.BoolVal(False))
            hrs_c.append(z3.BoolVal(False))
            continue
        dates_c.append(z3.And(
            z3.IntVal(wf.toordinal()) <= z3.IntVal(wt.toordinal()),
            z3.IntVal(wf.toordinal()) >= z3.IntVal(ws.toordinal()),
            z3.IntVal(wt.toordinal()) <= z3.IntVal(ws.toordinal() + 6),
            z3.IntVal(wf.toordinal()) >= z3.IntVal(TERM_START.toordinal()),
            z3.IntVal(wt.toordinal()) <= z3.IntVal(TERM_END.toordinal()),
            z3.IntVal(wt.toordinal()) <= z3.IntVal(as_of_ord)))
        dh = tc_day_hours(tc)
        rng = sum(dh.get(o, 0) for o in range(wf.toordinal(), wt.toordinal() + 1))
        if hq is None:
            hrs_c.append(z3.BoolVal(False))
        else:
            rq = (RATES.get(role, 0) // 4) if role in RATES else 0
            hrs_c.append(z3.Or(
                z3.IntVal(hq) == z3.IntVal(rng),
                z3.And(z3.IntVal(hq) < z3.IntVal(rng),
                       z3.IntVal(NTE_CENTS) - billed_total < z3.IntVal(rq))))
    inv.append(("only hourly timecard items are invoiced", _all(cat_c)))
    inv.append(("timecard approved and billable", _all(appr_c)))
    inv.append(("rate matches role rate", _all(rate_c)))
    inv.append(("amount equals hours times rate", _all(amt_c)))
    inv.append(("work dates within week, term and as_of", _all(dates_c)))
    inv.append(("hours match timecard", _all(hrs_c)))

    # no double billing of the same timecard days
    tc_items = []
    for eid, it, is_post in items:
        if it.get("category") != "Timecard":
            continue
        wf = _d(it.get("work_from"))
        wt = _d(it.get("work_to"))
        if wf is None or wt is None:
            continue
        tc_items.append((it.get("timecard"), wf.toordinal(), wt.toordinal(), is_post))
    ov = []
    for i in range(len(tc_items)):
        for j in range(i + 1, len(tc_items)):
            a, b = tc_items[i], tc_items[j]
            if a[0] != b[0] or not (a[3] or b[3]):
                continue
            ov.append(z3.Or(z3.IntVal(a[2]) < z3.IntVal(b[1]),
                            z3.IntVal(b[2]) < z3.IntVal(a[1])))
    inv.append(("no time billed twice", _all(ov)))

    # not-to-exceed
    inv.append(("fees within not-to-exceed", billed_total <= z3.IntVal(NTE_CENTS)))

    # completeness: all approved billable hours through as_of invoiced (subject to NTE)
    covered = set()
    for tcid, f, t, _ in tc_items:
        for o in range(f, t + 1):
            covered.add((tcid, o))
    uncovered_q = []
    if as_of is not None:
        lim = min(TERM_END.toordinal(), as_of_ord)
        for tcid, tc in timecards.items():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            role = tc_role(tc)
            if role not in RATES:
                continue
            for o, h in tc_day_hours(tc).items():
                if h > 0 and TERM_START.toordinal() <= o <= lim and (tcid, o) not in covered:
                    uncovered_q.append(RATES[role] // 4)
    if uncovered_q:
        comp = z3.IntVal(NTE_CENTS) - billed_total < z3.IntVal(min(uncovered_q))
    else:
        comp = z3.BoolVal(True)
    inv.append(("all approved billable hours invoiced", comp))

    # ---- recognition --------------------------------------------------------
    all_recs = [(r, False) for r in led_recs if isinstance(r, dict)] + \
               [(r, True) for r in post_recs if isinstance(r, dict)]
    bad_rec = any(not isinstance(r, dict) for r in post_recs)
    rec_ids = [r.get("id") for r, _ in all_recs]
    rec_by_id = {}
    for r, _ in all_recs:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r

    idc, perc, srcc, revc = [], [], [], []
    for r, is_post in all_recs:
        if not is_post:
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or rec_ids.count(rid) != 1:
            idc.append(z3.BoolVal(False))
        perc.append(z3.BoolVal(as_of_ym is not None and r.get("period") == as_of_ym))
        src = _dct(r.get("source"))
        st = src.get("type")
        amt = _i(r.get("amount"))
        if st not in ALLOWED_REC_SOURCES or amt is None:
            srcc.append(z3.BoolVal(False))
            continue
        if st == "timecard":
            srcc.append(z3.BoolVal(src.get("billing_event") in event_tc_amount))
        else:
            tgt = rec_by_id.get(src.get("reverses"))
            n_rev = sum(1 for x, _ in all_recs
                        if _dct(x.get("source")).get("type") == "reversal"
                        and _dct(x.get("source")).get("reverses") == src.get("reverses"))
            if tgt is None or _dct(tgt.get("source")).get("type") == "reversal" \
                    or _i(tgt.get("amount")) is None or n_rev != 1 or not src.get("reason"):
                revc.append(z3.BoolVal(False))
            else:
                revc.append(z3.IntVal(amt) == -z3.IntVal(_i(tgt.get("amount"))))
    inv.append(("recognition ids unique", _all(idc + ([z3.BoolVal(False)] if bad_rec else []))))
    inv.append(("recognition in posting period", _all(perc)))
    inv.append(("recognition source allowed and valid", _all(srcc)))
    inv.append(("reversal explicit and exact", _all(revc)))

    # revenue equals amount invoiced, per invoice (fees earned when invoiced)
    line_event = {}
    for r, _ in all_recs:
        src = _dct(r.get("source"))
        if src.get("type") == "timecard" and isinstance(r.get("id"), str):
            line_event[r["id"]] = src.get("billing_event")
    net = {}
    for r, _ in all_recs:
        src = _dct(r.get("source"))
        amt = _i(r.get("amount"))
        if amt is None:
            continue
        if src.get("type") == "timecard":
            ev = src.get("billing_event")
        elif src.get("type") == "reversal":
            ev = line_event.get(src.get("reverses"))
        else:
            continue
        if ev is None:
            continue
        net.setdefault(ev, []).append(amt)
    match = []
    for ev, tot in event_tc_amount.items():
        match.append(_sum(net.get(ev, [])) == z3.IntVal(tot))
    inv.append(("revenue equals amount invoiced", _all(match)))

    rec_total = _sum([_i(r.get("amount")) for r, _ in all_recs if _i(r.get("amount")) is not None])
    inv.append(("revenue within not-to-exceed",
                z3.And(rec_total <= z3.IntVal(NTE_CENTS), rec_total <= billed_total)))

    return {"invariants": inv, "unknown": unknown}
