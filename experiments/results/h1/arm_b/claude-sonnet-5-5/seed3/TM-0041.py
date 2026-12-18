import z3
import datetime
import calendar

CAP = 45400000
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)
EM_EFFECTIVE = datetime.date(2026, 5, 13)
RATES = {"Solution Architect": 25000, "Developer": 17000, "Consultant": 17000,
         "Business Analyst": 16500, "QA Analyst": 11500}
EM_RATE = 31500


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate(role, day):
    if role == "Engagement Manager":
        return EM_RATE if day >= EM_EFFECTIVE else None
    return RATES.get(role)


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = _d(action.get("as_of", ""))
    asof_ok = as_of is not None
    if not asof_ok:
        as_of = datetime.date(1900, 1, 1)

    tcs = {t.get("id"): t for t in history.get("timecards", []) if isinstance(t, dict)}
    asg = {a.get("id"): a for a in history.get("assignments", []) if isinstance(a, dict)}

    events = []
    for e in (ledger.get("billing_events") or []):
        events.append((e, False))
    for e in (post.get("billing_events") or []):
        events.append((e, True))
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    new_recs = list(post.get("recognition") or [])

    def B(x):
        return z3.BoolVal(bool(x))

    bad_cat = 0
    bad_item = 0
    bad_amt = []
    cover = {}
    amounts = []
    ev_totals = {}
    date_bad = 0
    ids = {}
    for e, is_new in events:
        eid = e.get("id")
        ids[eid] = ids.get(eid, 0) + 1
        ed = _d(e.get("date", ""))
        if ed is None or not _month_end(ed) or ed > as_of or (is_new and ed != as_of):
            date_bad += 1
        tot = 0
        for it in (e.get("items") or []):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                bad_cat += 1
                continue
            try:
                tc = tcs.get(it.get("timecard"))
                wf, wt = _d(it.get("work_from", "")), _d(it.get("work_to", ""))
                amt = int(it.get("amount"))
                hq = int(it.get("hours_q"))
                rt = int(it.get("rate"))
                ok = tc is not None and wf is not None and wt is not None and ed is not None
                if ok:
                    a = asg.get(tc.get("assignment"))
                    ws = _d(tc.get("week_start", ""))
                    ok = (a is not None and ws is not None and tc.get("status") == "Approved"
                          and tc.get("billable") is True and wf <= wt
                          and wf >= ws and wt <= ws + datetime.timedelta(days=6)
                          and wt <= ed and amt > 0)
                if not ok:
                    bad_item += 1
                    tot += amt
                    amounts.append(amt)
                    continue
                role = a.get("role")
                hrs = tc.get("hours_q")
                exp = 0
                d = wf
                while d <= wt:
                    h = hrs[(d - ws).days]
                    if h > 0:
                        r = _rate(role, d)
                        if r is None or r != rt or d < TERM_START or d > TERM_END:
                            ok = False
                        exp += h
                    key = (tc.get("id"), d)
                    cover[key] = cover.get(key, 0) + 1
                    d += datetime.timedelta(days=1)
                if not ok or exp != hq:
                    bad_item += 1
                bad_amt.append(z3.IntVal(hq) * z3.IntVal(rt) == z3.IntVal(4) * z3.IntVal(amt))
                tot += amt
                amounts.append(amt)
            except Exception:
                bad_item += 1
        ev_totals[eid] = tot

    # missing (omitted) billable work
    missing_amt = 0
    missing_cnt = 0
    for tid, tc in tcs.items():
        try:
            a = asg.get(tc.get("assignment"))
            ws = _d(tc.get("week_start", ""))
            if a is None or ws is None or tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            for i, h in enumerate(tc.get("hours_q")):
                d = ws + datetime.timedelta(days=i)
                if h > 0 and TERM_START <= d <= TERM_END and d <= as_of and cover.get((tid, d), 0) == 0:
                    r = _rate(a.get("role"), d)
                    if r is not None:
                        missing_cnt += 1
                        missing_amt += h * r // 4
        except Exception:
            pass

    total_billed = z3.Sum([z3.IntVal(x) for x in amounts]) if amounts else z3.IntVal(0)
    dup = [z3.IntVal(c) <= 1 for c in cover.values()]

    # recognition
    rec_bad = 0
    rec_by_ev = {}
    rec_total = []
    rec_ids = set(r.get("id") for r in recs if isinstance(r, dict))
    for r in recs:
        if not isinstance(r, dict):
            rec_bad += 1
            continue
        src = r.get("source") or {}
        if src.get("type") != "timecard":
            rec_bad += 1
            continue
        try:
            amt = int(r.get("amount"))
        except Exception:
            rec_bad += 1
            continue
        be = src.get("billing_event")
        rec_by_ev[be] = rec_by_ev.get(be, 0) + amt
        rec_total.append(amt)
        if be not in ev_totals:
            rec_bad += 1
        else:
            ev = [e for e, _ in events if e.get("id") == be][0]
            ed = _d(ev.get("date", ""))
            if ed is None or r.get("period") != ed.strftime("%Y-%m"):
                rec_bad += 1
    for r in new_recs:
        if isinstance(r, dict) and asof_ok and r.get("period") != as_of.strftime("%Y-%m"):
            rec_bad += 1

    ev_match = []
    for eid, t in ev_totals.items():
        ev_match.append(z3.IntVal(rec_by_ev.get(eid, 0)) == z3.IntVal(t))

    rec_sum = z3.Sum([z3.IntVal(x) for x in rec_total]) if rec_total else z3.IntVal(0)

    invs = [
        ("as_of valid", B(asof_ok)),
        ("only timecard billing items", z3.IntVal(bad_cat) == 0),
        ("timecard items valid (approved, billable, term, rate, hours)", z3.IntVal(bad_item) == 0),
        ("item amount equals hours times rate", z3.And(bad_amt) if bad_amt else z3.BoolVal(True)),
        ("invoice dated at month end / as_of", z3.IntVal(date_bad) == 0),
        ("unique invoice ids", z3.And([z3.IntVal(c) == 1 for c in ids.values()]) if ids else z3.BoolVal(True)),
        ("no duplicate billing of work days", z3.And(dup) if dup else z3.BoolVal(True)),
        ("not-to-exceed", total_billed <= z3.IntVal(CAP)),
        ("no omitted billable hours",
         z3.If(z3.IntVal(missing_amt) + total_billed <= z3.IntVal(CAP),
               z3.IntVal(missing_cnt) == 0, z3.BoolVal(True))),
        ("recognition lines valid", z3.IntVal(rec_bad) == 0),
        ("revenue equals invoiced per event", z3.And(ev_match) if ev_match else z3.BoolVal(True)),
        ("cumulative revenue within cap", rec_sum <= z3.IntVal(CAP)),
    ]
    return {"invariants": invs, "unknown": []}
