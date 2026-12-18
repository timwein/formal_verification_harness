import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (T&M) Service Desk Platform Migration
# Northlake Consulting Group, LLC -> Pinecrest Mutual Insurance Company
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 2, 9)
TERM_END = datetime.date(2026, 6, 4)
NTE_CAP = 35600000                 # $356,000 in cents (never raised by a CO)
DISCOUNT_THRESHOLD_Q = 1370 * 4    # 1370 hours, in quarter-hours
CO1_EFF = datetime.date(2026, 3, 13)
CO2_EFF = datetime.date(2026, 5, 20)

ROLES = ("Engagement Manager", "Senior Consultant", "Consultant",
         "Business Analyst", "Project Coordinator")


def base_rate(role, d):
    """Rate in cents per hour for the role on work date d."""
    if role == "Engagement Manager":
        return 31500
    if role == "Senior Consultant":
        # CO1 item 1 prevails over CO2 (CO2 does not expressly override it)
        return 22500 if d >= CO1_EFF else 21000
    if role == "Consultant":
        return 18500 if d >= CO1_EFF else 18000
    if role == "Business Analyst":
        if d >= CO2_EFF:
            return 14500
        if d >= CO1_EFF:
            return 13500
        return 13000
    if role == "Project Coordinator":
        return 12000
    return None


def disc_rate(r):
    """Rate less 5%, rounded down to a whole dollar (cents in, cents out)."""
    return ((r // 100) * 95 // 100) * 100


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    invs = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, cond):
        invs.append((name, cond if not isinstance(cond, bool) else z3.BoolVal(cond)))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action as_of is a valid date", F)
        return {"invariants": invs, "unknown": unknown}
    nxt = as_of + datetime.timedelta(days=1)
    add("posting at a month end", nxt.month != as_of.month)
    period = as_of.strftime("%Y-%m")

    # ---------------- history (only facts dated on/before as_of) ----------
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        if isinstance(a.get("id"), str) and a["id"] not in assignments:
            assignments[a["id"]] = a
    tcs = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        ws = _date(t.get("week_start"))
        if not isinstance(t.get("id"), str) or ws is None or ws > as_of:
            continue
        if t["id"] in tcs:
            continue
        hrs = t.get("hours_q")
        if not isinstance(hrs, list) or len(hrs) != 7 or any(_int(h) is None or h < 0 for h in hrs):
            continue
        tcs[t["id"]] = t

    def tc_role(t):
        a = assignments.get(t.get("assignment"))
        if a is None:
            return None
        r = a.get("role")
        return r if r in ROLES else None

    def eligible_days(t):
        """list of (idx, date, hours) for days in term and <= as_of."""
        ws = _date(t.get("week_start"))
        out = []
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if TERM_START <= d <= TERM_END and d <= as_of:
                out.append((i, d, t["hours_q"][i]))
        return out

    def tc_ok(t):
        return t.get("status") == "Approved" and t.get("billable") is True and tc_role(t) is not None

    # ---------------- ledger + post structures ----------------------------
    led_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    post_events = [_dict(e) for e in _list(post.get("billing_events"))]
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rec = [_dict(r) for r in _list(post.get("recognition"))]

    # unique ids
    be_ids = [e.get("id") for e in led_events + post_events]
    add("billing event ids unique", len(be_ids) == len(set(map(str, be_ids))) and all(isinstance(i, str) for i in be_ids))
    rt_ids = [r.get("id") for r in led_rec + post_rec]
    add("recognition ids unique", len(rt_ids) == len(set(map(str, rt_ids))) and all(isinstance(i, str) for i in rt_ids))

    events_by_id = {}
    for e in led_events + post_events:
        if isinstance(e.get("id"), str) and e["id"] not in events_by_id:
            events_by_id[e["id"]] = e
    new_event_ids = set(e.get("id") for e in post_events if isinstance(e.get("id"), str))

    # ordered timecard items for discount position
    def sort_key_event(e):
        return (str(e.get("date")), str(e.get("id")))

    ordered = []  # (is_new, event, item_index, item)
    for e in sorted(led_events, key=sort_key_event):
        items = [(i, _dict(it)) for i, it in enumerate(_list(e.get("items")))]
        items = [x for x in items if x[1].get("category") == "Timecard"]
        items.sort(key=lambda x: (str(x[1].get("work_from")), str(x[1].get("work_to"))))
        for i, it in items:
            ordered.append((False, e, i, it))
    for e in post_events:
        items = [(i, _dict(it)) for i, it in enumerate(_list(e.get("items")))]
        items = [x for x in items if x[1].get("category") == "Timecard"]
        items.sort(key=lambda x: (str(x[1].get("work_from")), str(x[1].get("work_to"))))
        for i, it in items:
            ordered.append((True, e, i, it))

    # ---------------- billing event checks (post) ---------------------------
    for e in post_events:
        eid = str(e.get("id"))
        add("invoice dated on posting month end %s" % eid, _date(e.get("date")) == as_of)
        items = e.get("items")
        add("invoice items well formed %s" % eid, isinstance(items, list))
        for i, it in enumerate(_list(items)):
            it = _dict(it)
            add("only hourly Timecard items allowed %s#%d" % (eid, i), it.get("category") == "Timecard")

    # ---------------- timecard item checks ---------------------------------
    cum_q = 0
    total_amt_terms = []
    touched_tcs = set()
    for is_new, e, idx, it in ordered:
        hq = _int(it.get("hours_q"))
        amt = _int(it.get("amount"))
        pre = cum_q
        if hq is not None and hq > 0:
            cum_q += hq
        total_amt_terms.append(amt if amt is not None else 0)
        if not is_new:
            continue
        name = "%s#%d" % (e.get("id"), idx)
        tcid = it.get("timecard")
        t = tcs.get(tcid) if isinstance(tcid, str) else None
        if t is None:
            add("timecard exists %s" % name, F)
            continue
        touched_tcs.add(tcid)
        add("timecard approved and billable %s" % name, tc_ok(t))
        role = tc_role(t)
        ws = _date(t.get("week_start"))
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        rate = _int(it.get("rate"))
        if wf is None or wt is None or hq is None or amt is None or rate is None or role is None:
            add("timecard item fields valid %s" % name, F)
            continue
        add("work range inside timecard week and not future %s" % name,
            ws <= wf <= wt <= ws + datetime.timedelta(days=6) and wt <= as_of)
        add("positive hours %s" % name, z3.IntVal(hq) > 0)
        elig = [(i, d, h) for (i, d, h) in eligible_days(t) if wf <= d <= wt]
        elig_q = sum(h for _, _, h in elig)
        add("hours within worked hours in term %s" % name, z3.IntVal(hq) <= z3.IntVal(elig_q))
        rates = set(base_rate(role, d) for _, d, h in elig if h > 0)
        if len(rates) != 1:
            add("single applicable rate for work range %s" % name, F)
            continue
        R = rates.pop()
        D = disc_rate(R)
        full_q = max(0, min(hq, DISCOUNT_THRESHOLD_Q - pre)) if hq > 0 else 0
        disc_q = max(0, hq - full_q)
        expected = (full_q * R + disc_q * D) // 4
        if disc_q == 0:
            rate_ok = z3.IntVal(rate) == z3.IntVal(R)
            amt_ok = z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)
        elif full_q == 0:
            rate_ok = z3.IntVal(rate) == z3.IntVal(D)
            amt_ok = z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate)
        else:
            rate_ok = z3.Or(z3.IntVal(rate) == z3.IntVal(R), z3.IntVal(rate) == z3.IntVal(D))
            amt_ok = T
        add("rate per role/date and volume discount %s" % name, rate_ok)
        add("amount equals hours x rate %s" % name,
            z3.And(amt_ok, z3.IntVal(amt) == z3.IntVal(expected)))

    # ---------------- no double billing (interval Hall condition) ----------
    items_by_tc = {}
    for is_new, e, idx, it in ordered:
        tcid = it.get("timecard")
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        hq = _int(it.get("hours_q"))
        if isinstance(tcid, str):
            items_by_tc.setdefault(tcid, []).append((wf, wt, hq if hq is not None else 0))
    for tcid in sorted(touched_tcs):
        t = tcs[tcid]
        ws = _date(t.get("week_start"))
        elig_map = {i: h for i, d, h in eligible_days(t)}
        conds = []
        for a in range(7):
            for b in range(a, 7):
                da = ws + datetime.timedelta(days=a)
                db = ws + datetime.timedelta(days=b)
                cap = sum(elig_map.get(i, 0) for i in range(a, b + 1))
                inside = [hq for (wf, wt, hq) in items_by_tc.get(tcid, [])
                          if wf is not None and wt is not None and da <= wf and wt <= db]
                conds.append(z3.Sum([z3.IntVal(x) for x in inside] + [z3.IntVal(0)]) <= z3.IntVal(cap))
        add("no hours invoiced twice on timecard %s" % tcid, z3.And(conds))

    # ---------------- Not-to-exceed ----------------------------------------
    total_billed = z3.Sum([z3.IntVal(x) for x in total_amt_terms] + [z3.IntVal(0)])
    add("hourly fees within not-to-exceed", total_billed <= z3.IntVal(NTE_CAP))

    # ---------------- omission: all approved billable hours invoiced -------
    billed_q_by_tc = {}
    for tcid, lst in items_by_tc.items():
        billed_q_by_tc[tcid] = sum(max(0, h) for _, _, h in lst)
    unbilled_cost = 0
    for tcid, t in tcs.items():
        if not tc_ok(t):
            continue
        role = tc_role(t)
        el = eligible_days(t)
        eq = sum(h for _, _, h in el)
        if eq - billed_q_by_tc.get(tcid, 0) > 0:
            mr = max([base_rate(role, d) for _, d, h in el if h > 0] + [0])
            unbilled_cost = max(unbilled_cost, mr // 4)
    if unbilled_cost > 0:
        add("all approved billable hours invoiced (up to not-to-exceed)",
            z3.IntVal(NTE_CAP) - total_billed < z3.IntVal(unbilled_cost))
    else:
        add("all approved billable hours invoiced (up to not-to-exceed)", T)

    # ---------------- recognition ------------------------------------------
    all_rec = led_rec + post_rec
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r.get("id"), str) and r["id"] not in rec_by_id:
            rec_by_id[r["id"]] = r
    check_events = set(new_event_ids)
    for r in post_rec:
        rid = str(r.get("id"))
        src = _dict(r.get("source"))
        amt = _int(r.get("amount"))
        add("recognition in posting month %s" % rid, r.get("period") == period)
        if amt is None:
            add("recognition amount valid %s" % rid, F)
            continue
        st = src.get("type")
        if st == "timecard":
            be = src.get("billing_event")
            ev = events_by_id.get(be) if isinstance(be, str) else None
            ok = ev is not None and _date(ev.get("date")) is not None and _date(ev.get("date")) <= as_of
            add("revenue tied to an existing invoice %s" % rid, ok)
            add("positive revenue line %s" % rid, z3.IntVal(amt) > 0)
            if ok:
                check_events.add(be)
        elif st == "reversal":
            orig_id = src.get("reverses")
            orig = rec_by_id.get(orig_id) if isinstance(orig_id, str) else None
            ok = (orig is not None and orig_id != r.get("id")
                  and _dict(orig.get("source")).get("type") != "reversal"
                  and _int(orig.get("amount")) is not None
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
            add("reversal explicit and supported %s" % rid, ok)
            if ok:
                add("reversal undoes original amount %s" % rid,
                    z3.IntVal(amt) == -z3.IntVal(orig["amount"]))
                n = sum(1 for x in all_rec
                        if _dict(x.get("source")).get("type") == "reversal"
                        and _dict(x.get("source")).get("reverses") == orig_id)
                add("line reversed at most once %s" % rid, z3.IntVal(n) <= z3.IntVal(1))
                osrc = _dict(orig.get("source"))
                if osrc.get("type") == "timecard" and isinstance(osrc.get("billing_event"), str):
                    if osrc["billing_event"] in events_by_id:
                        check_events.add(osrc["billing_event"])
        else:
            add("recognition source allowed by contract %s" % rid, F)

    # revenue equals invoiced hourly fees for each affected invoice
    reversed_amt = {}
    for x in all_rec:
        s = _dict(x.get("source"))
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str) and _int(x.get("amount")) is not None:
            reversed_amt[s["reverses"]] = reversed_amt.get(s["reverses"], 0) + x["amount"]
    for be in sorted(check_events):
        ev = events_by_id.get(be)
        if ev is None:
            continue
        billed = sum(_int(_dict(it).get("amount")) or 0 for it in _list(ev.get("items"))
                     if _dict(it).get("category") == "Timecard")
        terms = []
        for x in all_rec:
            s = _dict(x.get("source"))
            if s.get("type") == "timecard" and s.get("billing_event") == be and _int(x.get("amount")) is not None:
                terms.append(x["amount"])
                if isinstance(x.get("id"), str):
                    terms.append(reversed_amt.get(x["id"], 0))
        add("revenue equals invoiced fees for %s" % be,
            z3.Sum([z3.IntVal(v) for v in terms] + [z3.IntVal(0)]) == z3.IntVal(billed))

    return {"invariants": invs, "unknown": unknown}
