import z3
import datetime as _d

def _dt(s):
    return _d.date.fromisoformat(s)

def check(history, ledger, action):
    I = z3.IntVal
    as_of_s = action.get("as_of", "1970-01-31")
    as_of = _dt(as_of_s)
    post = action.get("post", {}) or {}
    p_be = post.get("billing_events", []) or []
    p_rec = post.get("recognition", []) or []
    l_be = ledger.get("billing_events", []) or []
    l_rec = ledger.get("recognition", []) or []
    all_be = list(l_be) + list(p_be)
    all_rec = list(l_rec) + list(p_rec)

    MS = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
    RATES = {"Solution Architect": 29000, "Project Coordinator": 11500}
    SUPPORT_START = _d.date(2026, 7, 6)
    CO1 = _d.date(2026, 9, 9)
    if as_of >= CO1:
        cap = 51300000
        term_end = _d.date(2027, 3, 5)
    else:
        cap = 37700000
        term_end = _d.date(2027, 1, 11)
    term_start = _d.date(2026, 3, 30)
    period = as_of_s[:7]
    last_day = (as_of + _d.timedelta(days=1)).day == 1

    B = lambda c: z3.BoolVal(bool(c))
    inv = []
    unknown = []

    inv.append(("as_of is month end", B(last_day)))

    # ---- milestone acceptance status
    approvals = {}
    for a in history.get("approvals", []) or []:
        try:
            dd = _dt(a["actual_date"])
        except Exception:
            continue
        if dd <= as_of:
            approvals[a.get("milestone")] = True
    accepted = {m: bool(approvals.get(m)) for m in MS}
    pending = {m: False for m in MS}
    denied = {m: False for m in MS}
    claims = [c for c in history.get("claims", []) or []
              if c.get("milestone") == "M2"]
    dets = history.get("determinations", []) or []
    claim_exists = False
    for c in claims:
        try:
            if _dt(c["claimed_date"]) > as_of:
                continue
        except Exception:
            continue
        claim_exists = True
        for dt in dets:
            try:
                if dt.get("judgment") == c.get("judgment") and _dt(dt["date"]) <= as_of:
                    if dt.get("granted"):
                        accepted["M2"] = True
                    else:
                        denied["M2"] = True
            except Exception:
                pass
    if not accepted["M2"] and claim_exists and not denied["M2"]:
        pending["M2"] = True

    # ---- structural checks on posted entries
    ok_cat = True
    ok_event_date = True
    for e in p_be:
        if e.get("date") != as_of_s:
            ok_event_date = False
        for it in e.get("items", []) or []:
            if it.get("category") not in ("Timecard", "Milestone"):
                ok_cat = False
    inv.append(("billing item kind allowed", B(ok_cat)))
    inv.append(("billing dated at as_of", B(ok_event_date)))

    ok_rec_type = True
    ok_period = True
    ok_rev = True
    ledger_ids = {r.get("id"): r for r in l_rec}
    for r in p_rec:
        s = r.get("source", {}) or {}
        t = s.get("type")
        if t not in ("milestone", "timecard", "reversal"):
            ok_rec_type = False
        if r.get("period") != period:
            ok_period = False
        if t == "reversal":
            o = ledger_ids.get(s.get("reverses"))
            amt = r.get("amount", 0)
            if o is None or not s.get("reason") or not (amt < 0) or amt < -o.get("amount", 0):
                ok_rev = False
    inv.append(("recognition kind allowed", B(ok_rec_type)))
    inv.append(("recognition period is current month", B(ok_period)))
    inv.append(("reversal supported", B(ok_rev)))

    # ---- milestones
    m_items = {m: [] for m in MS}
    bad_ms = False
    posted_ms = set()
    for src, evs in (("l", l_be), ("p", p_be)):
        for e in evs:
            for it in e.get("items", []) or []:
                if it.get("category") == "Milestone":
                    m = it.get("milestone")
                    if m not in MS:
                        bad_ms = True
                    else:
                        m_items[m].append(it)
                        if src == "p":
                            posted_ms.add(m)
    m_rec = {m: [] for m in MS}
    for r in all_rec:
        s = r.get("source", {}) or {}
        if s.get("type") == "milestone":
            m = s.get("milestone")
            if m not in MS:
                bad_ms = True
            else:
                m_rec[m].append(r)
                if r in p_rec:
                    posted_ms.add(m)
    inv.append(("milestone id known", B(not bad_ms)))
    if pending["M2"] and "M2" in posted_ms:
        unknown.append("M2 substantial completion claimed; no client determination recorded")
    for m, amt in MS.items():
        if pending[m]:
            continue
        want = 1 if accepted[m] else 0
        inv.append((m + " billed once only when accepted",
                    I(len(m_items[m])) == I(want)))
        inv.append((m + " billed amount",
                    z3.Sum([I(0)] + [I(it.get("amount", 0)) for it in m_items[m]]) == I(amt * want)))
        inv.append((m + " revenue when accepted",
                    z3.Sum([I(0)] + [I(r.get("amount", 0)) for r in m_rec[m]]) == I(amt * want)))

    # ---- timecards
    assign = {a.get("id"): a for a in history.get("assignments", []) or []}
    tcs = {t.get("id"): t for t in history.get("timecards", []) or []}

    def tc_days(tc):
        out = []
        try:
            ws = _dt(tc["week_start"])
        except Exception:
            return out
        hrs = tc.get("hours_q", []) or []
        a = assign.get(tc.get("assignment"), {})
        rate = RATES.get(a.get("role"), -1)
        for i in range(min(7, len(hrs))):
            out.append((ws + _d.timedelta(days=i), hrs[i], rate))
        return out

    def elig_tc(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    def day_ok(dd):
        return SUPPORT_START <= dd <= as_of and term_start <= dd <= term_end

    eligible_total = 0
    for tc in tcs.values():
        if elig_tc(tc):
            for dd, h, r in tc_days(tc):
                if day_ok(dd) and r >= 0:
                    eligible_total += h * r // 4

    t_items = []
    ranges = {}
    item_ok = True
    for src, evs in (("l", l_be), ("p", p_be)):
        for e in evs:
            for it in e.get("items", []) or []:
                if it.get("category") != "Timecard":
                    continue
                t_items.append((src, e, it))
                try:
                    f, t = _dt(it["work_from"]), _dt(it["work_to"])
                except Exception:
                    item_ok = False
                    continue
                ranges.setdefault(it.get("timecard"), []).append((f, t))
                if src == "p":
                    tc = tcs.get(it.get("timecard"))
                    if tc is None or not elig_tc(tc) or f > t or not day_ok(f) or not day_ok(t):
                        item_ok = False
                        continue
                    hs = 0
                    rate = -1
                    for dd, h, r in tc_days(tc):
                        rate = r
                        if f <= dd <= t:
                            hs += h
                    if rate < 0 or it.get("rate") != rate or it.get("hours_q") != hs \
                            or it.get("amount") != hs * rate // 4 or hs <= 0:
                        item_ok = False
    inv.append(("timecard items valid (approved, billable, hours, rate, term, dates)", B(item_ok)))

    overlap = False
    for k, rs in ranges.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                if rs[i][0] <= rs[j][1] and rs[j][0] <= rs[i][1]:
                    overlap = True
    inv.append(("no duplicate billing of hours", B(not overlap)))

    billed = z3.Sum([I(0)] + [I(it.get("amount", 0)) for _, _, it in t_items])
    inv.append(("not-to-exceed amount", billed <= I(cap)))
    inv.append(("all eligible hours billed up to cap", billed == I(min(cap, eligible_total))))

    # ---- timecard revenue equals billed (earned when invoiced)
    ev_ids = {e.get("id") for e in all_be}
    ref_ok = True
    for r in all_rec:
        s = r.get("source", {}) or {}
        if s.get("type") == "timecard" and s.get("billing_event") not in ev_ids:
            ref_ok = False
    inv.append(("timecard revenue references an invoice", B(ref_ok)))
    for e in all_be:
        billed_e = z3.Sum([I(0)] + [I(it.get("amount", 0)) for it in e.get("items", []) or []
                                    if it.get("category") == "Timecard"])
        rec_e = z3.Sum([I(0)] + [I(r.get("amount", 0)) for r in all_rec
                                 if (r.get("source", {}) or {}).get("type") == "timecard"
                                 and (r.get("source", {}) or {}).get("billing_event") == e.get("id")])
        inv.append(("revenue equals invoiced time " + str(e.get("id")), billed_e == rec_e))

    return {"invariants": inv, "unknown": unknown}
