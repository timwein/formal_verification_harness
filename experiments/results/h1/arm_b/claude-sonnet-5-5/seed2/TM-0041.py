import z3
import datetime

TERM_START = "2025-12-29"
TERM_END = "2026-06-08"
NTE = 45400000
RATES = {"Solution Architect": 25000, "Developer": 17000, "Consultant": 17000,
         "Business Analyst": 16500, "QA Analyst": 11500}
EM_RATE = 31500
EM_EFFECTIVE = "2026-05-13"


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _rate_on(role, d):
    if role in RATES:
        return RATES[role]
    if role == "Engagement Manager" and d >= _d(EM_EFFECTIVE):
        return EM_RATE
    return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = action.get("as_of") or ""
    asd = _d(as_of)
    ts, te = _d(TERM_START), _d(TERM_END)

    assigns = {a.get("id"): a for a in history.get("assignments", []) or []}
    tcs = {t.get("id"): t for t in history.get("timecards", []) or []}

    old_ev = list(ledger.get("billing_events", []) or [])
    new_ev = list(post.get("billing_events", []) or [])
    events = old_ev + new_ev
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    def tc_role(t):
        a = assigns.get(t.get("assignment"))
        return a.get("role") if a else None

    bad = {"date": 0, "cat": 0, "item": 0, "dup": 0, "ids": 0, "rec": 0}
    cover = {}
    total_billed = 0
    ev_tot = {}
    seen = set()
    new_ids = set(id(e) for e in new_ev)

    for e in events:
        eid = e.get("id")
        if eid in seen:
            bad["ids"] += 1
        seen.add(eid)
        ed = _d(e.get("date") or "")
        if ed is None:
            bad["date"] += 1
        if id(e) in new_ids and e.get("date") != as_of:
            bad["date"] += 1
        etot = 0
        for it in e.get("items", []) or []:
            if it.get("category") != "Timecard":
                bad["cat"] += 1
                continue
            try:
                amt = int(it.get("amount"))
                hq = int(it.get("hours_q"))
                rate = int(it.get("rate"))
            except Exception:
                bad["item"] += 1
                continue
            etot += amt
            total_billed += amt
            t = tcs.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from") or ""), _d(it.get("work_to") or "")
            if t is None or wf is None or wt is None or wf > wt or asd is None:
                bad["item"] += 1
                continue
            ws = _d(t.get("week_start") or "")
            if ws is None or t.get("status") != "Approved" or t.get("billable") is not True:
                bad["item"] += 1
                continue
            if ed is not None and wt > ed:
                bad["item"] += 1
            hrs = t.get("hours_q") or [0] * 7
            role = tc_role(t)
            tot_h = 0
            rates = set()
            d = wf
            while d <= wt:
                i = (d - ws).days
                if i < 0 or i > 6 or i >= len(hrs):
                    bad["item"] += 1
                else:
                    h = hrs[i]
                    if h > 0:
                        tot_h += h
                        if d < ts or d > te or d > asd:
                            bad["item"] += 1
                        rates.add(_rate_on(role, d))
                        k = (t.get("id"), d)
                        cover[k] = cover.get(k, 0) + 1
                d += datetime.timedelta(days=1)
            if tot_h != hq:
                bad["item"] += 1
            if len(rates) > 1 or (len(rates) == 1 and (None in rates or rate not in rates)):
                bad["item"] += 1
            if hq * rate != 4 * amt:
                bad["item"] += 1
        ev_tot[eid] = (etot, ed)

    for k, c in cover.items():
        if c > 1:
            bad["dup"] += 1

    # eligible hours / omissions
    elig_total = 0
    missing = 0
    if asd is not None:
        for t in tcs.values():
            if t.get("status") != "Approved" or t.get("billable") is not True:
                continue
            ws = _d(t.get("week_start") or "")
            role = tc_role(t)
            if ws is None:
                continue
            hrs = t.get("hours_q") or []
            for i, h in enumerate(hrs[:7]):
                d = ws + datetime.timedelta(days=i)
                if h > 0 and ts <= d <= te and d <= asd:
                    r = _rate_on(role, d)
                    if r is None:
                        continue
                    elig_total += h * r // 4
                    if cover.get((t.get("id"), d), 0) < 1:
                        missing += 1

    # recognition
    rec_by_ev = {}
    seen_r = set()
    for r in recs:
        rid = r.get("id")
        if rid in seen_r:
            bad["ids"] += 1
        seen_r.add(rid)
        src = r.get("source") or {}
        if src.get("type") != "timecard" or src.get("billing_event") not in ev_tot:
            bad["rec"] += 1
            continue
        be = src.get("billing_event")
        try:
            rec_by_ev[be] = rec_by_ev.get(be, 0) + int(r.get("amount"))
        except Exception:
            bad["rec"] += 1
        ed = ev_tot[be][1]
        if ed is None or r.get("period") != ed.isoformat()[:7]:
            bad["rec"] += 1
        if rid is not None and False:
            pass
    rec_mismatch = 0
    rec_total = 0
    for be, (tot, _) in ev_tot.items():
        got = rec_by_ev.get(be, 0)
        rec_total += got
        if got != tot:
            rec_mismatch += 1

    Z = z3.IntVal
    inv = [
        ("billing date is as_of", Z(bad["date"]) == 0),
        ("only timecard billing allowed", Z(bad["cat"]) == 0),
        ("timecard items valid (approved, rate, hours, term, amount)", Z(bad["item"]) == 0),
        ("no duplicate billing of hours", Z(bad["dup"]) == 0),
        ("unique ids", Z(bad["ids"]) == 0),
        ("not-to-exceed amount", Z(total_billed) <= Z(NTE)),
        ("all eligible hours billed unless cap binds",
         z3.Or(Z(elig_total) > Z(NTE), Z(missing) == 0)),
        ("recognition lines valid", Z(bad["rec"]) == 0),
        ("recognition equals billing per invoice", Z(rec_mismatch) == 0),
        ("cumulative recognition within NTE", Z(rec_total) <= Z(NTE)),
    ]
    return {"invariants": inv, "unknown": []}
