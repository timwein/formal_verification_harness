import z3
import datetime
import calendar

MS = {"M1": 11250000, "M2": 8450000, "M3": 11200000}
RATES = {"Consultant": 16500, "Project Coordinator": 11000}
HOURLY_START = "2026-08-31"
NTE = 31200000
FIXED = 30900000


def _d(s):
    return datetime.date.fromisoformat(s)


def _iv(x):
    return z3.IntVal(int(x))


def check(history, ledger, action):
    as_of = action.get("as_of", "2026-01-31")
    post = action.get("post", {}) or {}
    asd = _d(as_of)
    am = as_of[:7]
    start = _d(HOURLY_START)
    old_ev = list(ledger.get("billing_events", []) or [])
    new_ev = list(post.get("billing_events", []) or [])
    old_rec = list(ledger.get("recognition", []) or [])
    new_rec = list(post.get("recognition", []) or [])
    events = old_ev + new_ev
    recs = old_rec + new_rec

    approvals = {}
    for a in history.get("approvals", []) or []:
        try:
            if _d(a["actual_date"]) <= asd and a["milestone"] in MS:
                m = a["milestone"]
                if m not in approvals or a["actual_date"] < approvals[m]:
                    approvals[m] = a["actual_date"]
        except Exception:
            pass
    assigns = {a.get("id"): a for a in history.get("assignments", []) or []}
    cards = {c.get("id"): c for c in history.get("timecards", []) or []}

    v_ev = 0      # event-level violations
    v_ms = 0
    v_tc = 0
    v_rec = 0
    v_other = 0
    v_comp = 0
    ms_billed = {}
    covered = {}
    total_billed = 0
    ev_tc_sum = {}
    ev_by_id = {}
    for e in events:
        try:
            eid = e.get("id")
            ev_by_id[eid] = e
            ed = _d(e["date"])
            if ed.day != calendar.monthrange(ed.year, ed.month)[1]:
                v_ev += 1
        except Exception:
            v_ev += 1
            continue
        for e2 in new_ev:
            if e2 is e and e.get("date") != as_of:
                v_ev += 1
        for it in e.get("items", []) or []:
            cat = it.get("category")
            try:
                if cat == "Milestone":
                    m = it.get("milestone")
                    if m not in MS or it.get("amount") != MS[m] or m not in approvals:
                        v_ms += 1
                    ms_billed[m] = ms_billed.get(m, 0) + 1
                    total_billed += 0
                elif cat == "Timecard":
                    c = cards.get(it.get("timecard"))
                    if c is None:
                        v_tc += 1
                        continue
                    a = assigns.get(c.get("assignment"))
                    role = a.get("role") if a else None
                    rate = RATES.get(role)
                    wf, wt = _d(it["work_from"]), _d(it["work_to"])
                    ws = _d(c["week_start"])
                    if rate is None or wf > wt or wf < ws or wt > ws + datetime.timedelta(days=6) \
                            or wf < start or wt > asd:
                        v_tc += 1
                        continue
                    ok = c.get("status") == "Approved" and c.get("billable") is True
                    exp = 0
                    d = wf
                    while d <= wt:
                        k = (c["id"], d)
                        covered[k] = covered.get(k, 0) + 1
                        if ok:
                            exp += c["hours_q"][(d - ws).days]
                        d += datetime.timedelta(days=1)
                    if not ok or it.get("hours_q") != exp or it.get("rate") != rate \
                            or it.get("hours_q", 0) * rate != 4 * it.get("amount", -1):
                        v_tc += 1
                    amt = it.get("amount", 0)
                    total_billed += amt
                    ev_tc_sum[eid] = ev_tc_sum.get(eid, 0) + amt
                else:
                    v_other += 1
            except Exception:
                v_tc += 1
    v_tc += sum(1 for k, n in covered.items() if n > 1)
    v_ms += sum(1 for n in ms_billed.values() if n > 1)

    # completeness
    for m in approvals:
        if ms_billed.get(m, 0) != 1:
            v_comp += 1
    unbilled = []
    for c in cards.values():
        try:
            a = assigns.get(c.get("assignment"))
            rate = RATES.get(a.get("role")) if a else None
            if rate is None or c.get("status") != "Approved" or c.get("billable") is not True:
                continue
            ws = _d(c["week_start"])
            for i in range(7):
                d = ws + datetime.timedelta(days=i)
                h = c["hours_q"][i]
                if d >= start and d <= asd and h > 0 and (c["id"], d) not in covered:
                    unbilled.append(h * rate // 4)
        except Exception:
            pass
    if unbilled and total_billed + min(unbilled) <= NTE:
        v_comp += 1

    # recognition
    ids = {}
    for r in recs:
        ids[r.get("id")] = r
    seen_ms = {}
    seen_ev = {}
    reversed_amt = {}
    total_rev = 0
    for r in recs:
        try:
            src = r.get("source", {}) or {}
            t = src.get("type")
            amt = r.get("amount", 0)
            per = r.get("period", "")
            total_rev += amt
            if r in new_rec and per != am:
                if t != "milestone":
                    v_rec += 1
            if t == "milestone":
                m = src.get("milestone")
                seen_ms[m] = seen_ms.get(m, 0) + 1
                if m not in MS or m not in approvals or amt != MS[m] or per != approvals[m][:7]:
                    v_rec += 1
            elif t == "timecard":
                b = src.get("billing_event")
                seen_ev[b] = seen_ev.get(b, 0) + 1
                e = ev_by_id.get(b)
                if e is None or amt != ev_tc_sum.get(b, 0) or per != e["date"][:7]:
                    v_rec += 1
            elif t == "reversal":
                tgt = ids.get(src.get("reverses"))
                reason = src.get("reason")
                if tgt is None or not reason or amt >= 0 or tgt is r:
                    v_rec += 1
                else:
                    k = src.get("reverses")
                    reversed_amt[k] = reversed_amt.get(k, 0) + (-amt)
                    if reversed_amt[k] > tgt.get("amount", 0):
                        v_rec += 1
            else:
                v_other += 1
        except Exception:
            v_rec += 1
    v_rec += sum(1 for n in seen_ms.values() if n > 1)
    v_rec += sum(1 for n in seen_ev.values() if n > 1)
    ids_seen = set(r.get("id") for r in recs)
    if len(ids_seen) != len(recs):
        v_rec += 1
    for m in approvals:
        if seen_ms.get(m, 0) != 1:
            v_comp += 1
    for b, s in ev_tc_sum.items():
        if s > 0 and seen_ev.get(b, 0) != 1:
            v_comp += 1

    hourly_cap_ok = _iv(total_billed) <= _iv(NTE)
    ms_total = sum(MS[m] for m in ms_billed if m in MS)
    rev_ok = _iv(total_rev) <= _iv(FIXED + NTE)

    return {
        "invariants": [
            ("billing event dates", _iv(v_ev) == _iv(0)),
            ("milestone billing", _iv(v_ms) == _iv(0)),
            ("timecard billing", _iv(v_tc) == _iv(0)),
            ("not-to-exceed", hourly_cap_ok),
            ("milestones within fixed fee", _iv(ms_total) <= _iv(FIXED)),
            ("recognition lines", _iv(v_rec) == _iv(0)),
            ("no disallowed entries", _iv(v_other) == _iv(0)),
            ("completeness", _iv(v_comp) == _iv(0)),
            ("cumulative revenue cap", rev_ok),
        ],
        "unknown": [],
    }
