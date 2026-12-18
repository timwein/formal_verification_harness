import z3
import datetime


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


TERM_START = datetime.date(2025, 11, 24)
TERM_END = datetime.date(2026, 6, 29)
NTE = 54300000
CO1 = datetime.date(2026, 1, 7)
RATES_BASE = {"Engagement Manager": 28000, "Senior Consultant": 24000, "Project Coordinator": 10000}
RATES_CO1 = {"Engagement Manager": 29500, "Senior Consultant": 24000, "Project Coordinator": 11000}


def _rate(role, day):
    t = RATES_CO1 if day >= CO1 else RATES_BASE
    return t.get(role)


def _lst(x):
    return x if isinstance(x, list) else []


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of_s = action.get("as_of")
    as_of = _d(as_of_s) or datetime.date(1900, 1, 1)
    unknown = []

    old_ev = [e for e in _lst(ledger.get("billing_events")) if isinstance(e, dict)]
    new_ev = [e for e in _lst(post.get("billing_events")) if isinstance(e, dict)]
    events = old_ev + new_ev
    old_rec = [r for r in _lst(ledger.get("recognition")) if isinstance(r, dict)]
    new_rec = [r for r in _lst(post.get("recognition")) if isinstance(r, dict)]
    recs = old_rec + new_rec

    assigns = {a.get("id"): a for a in _lst(history.get("assignments")) if isinstance(a, dict)}
    tcs = {t.get("id"): t for t in _lst(history.get("timecards")) if isinstance(t, dict)}

    def tc_role(tc):
        a = assigns.get(tc.get("assignment"))
        return a.get("role") if a else None

    def tc_day_hours(tc):
        out = {}
        ws = _d(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            return out
        for i, h in enumerate(hq[:7]):
            out[ws + datetime.timedelta(days=i)] = _int(h)
        return out

    non_tc = 0
    bad_item = 0
    bad_hours = 0
    bad_rate = 0
    bad_amount = 0
    coverage = {}
    billed_total = 0
    event_time_total = {}
    for e in events:
        edate = _d(e.get("date"))
        for it in _lst(e.get("items")):
            if not isinstance(it, dict):
                non_tc += 1
                continue
            if it.get("category") != "Timecard":
                non_tc += 1
                continue
            amt = _int(it.get("amount"))
            billed_total += amt
            event_time_total[e.get("id")] = event_time_total.get(e.get("id"), 0) + amt
            tc = tcs.get(it.get("timecard"))
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            if tc is None or wf is None or wt is None or wf > wt or (wt - wf).days > 400 or edate is None:
                bad_item += 1
                continue
            ok = (tc.get("status") == "Approved" and tc.get("billable") is True
                  and wf >= TERM_START and wt <= TERM_END and wt <= edate and wt <= as_of)
            days = tc_day_hours(tc)
            ws = _d(tc.get("week_start"))
            if ws is None or wf < ws or wt > ws + datetime.timedelta(days=6):
                ok = False
            if not ok:
                bad_item += 1
            role = tc_role(tc)
            hsum = 0
            d = wf
            rate_ok = role is not None
            while d <= wt:
                hsum += days.get(d, 0)
                key = (it.get("timecard"), d)
                coverage[key] = coverage.get(key, 0) + 1
                if role is not None and _rate(role, d) != it.get("rate"):
                    rate_ok = False
                d += datetime.timedelta(days=1)
            if hsum != it.get("hours_q"):
                bad_hours += 1
            if not rate_ok:
                bad_rate += 1
            if amt * 4 != _int(it.get("hours_q")) * _int(it.get("rate")):
                bad_amount += 1

    # eligible work
    eligible_total = 0
    eligible = {}
    for tid, tc in tcs.items():
        role = tc_role(tc)
        for d, h in tc_day_hours(tc).items():
            if h <= 0:
                continue
            r = _rate(role, d) if role else None
            el = (tc.get("status") == "Approved" and tc.get("billable") is True
                  and TERM_START <= d <= TERM_END and d <= as_of and r is not None)
            eligible[(tid, d)] = el
            if el:
                eligible_total += h * r // 4

    cap_exact = eligible_total <= NTE
    cov_bad = 0
    for key, el in eligible.items():
        c = coverage.get(key, 0)
        if el:
            if c > 1 or (cap_exact and c != 1):
                cov_bad += 1
        elif c != 0:
            cov_bad += 1
    for key, c in coverage.items():
        if key not in eligible and c > 0:
            # days with zero hours: allowed once at most
            if c > 1:
                cov_bad += 1

    # NTE
    dets = [x for x in _lst(history.get("determinations"))
            if isinstance(x, dict) and (_d(x.get("date")) or datetime.date(2999, 1, 1)) <= as_of]
    granted = sum(_int(x.get("amount")) for x in dets if x.get("granted") is True)
    if billed_total > NTE and not dets:
        unknown.append("Billing exceeds Not-to-Exceed amount; completion-of-work-in-progress excess needs client agreement, none recorded")
        nte_ok = z3.BoolVal(True)
    else:
        limit = NTE + (granted if dets else 0)
        nte_ok = z3.IntVal(billed_total) <= z3.IntVal(limit)

    # billing dates / ids
    ids = [e.get("id") for e in events]
    bad_date = 0
    last_day = as_of + datetime.timedelta(days=1)
    if not (isinstance(as_of_s, str) and _d(as_of_s) and last_day.month != as_of.month):
        bad_date += 1
    for e in new_ev:
        if e.get("date") != as_of_s:
            bad_date += 1
    dup_ids = len(ids) - len(set(ids))

    # recognition
    rec_ids = [r.get("id") for r in recs]
    dup_rec = len(rec_ids) - len(set(rec_ids))
    bad_rec = 0
    rec_by_id = {r.get("id"): r for r in recs}
    ev_by_id = {e.get("id"): e for e in events}
    net = {}
    for r in recs:
        s = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = s.get("type")
        amt = _int(r.get("amount"))
        if t == "timecard":
            be = s.get("billing_event")
            ev = ev_by_id.get(be)
            if ev is None:
                bad_rec += 1
                continue
            ed = _d(ev.get("date"))
            if ed is None or r.get("period") != ed.strftime("%Y-%m"):
                bad_rec += 1
            net[be] = net.get(be, 0) + amt
        elif t == "reversal":
            tgt = rec_by_id.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or not isinstance(reason, str) or not reason.strip() or amt >= 0:
                bad_rec += 1
                continue
            ts = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            if ts.get("type") == "timecard":
                be = ts.get("billing_event")
                net[be] = net.get(be, 0) + amt
            else:
                bad_rec += 1
        else:
            bad_rec += 1
    for r in new_rec:
        if r.get("period") != (as_of.strftime("%Y-%m") if as_of_s else None):
            bad_rec += 1
    net_bad = 0
    for be in set(list(event_time_total.keys()) + list(net.keys())):
        if net.get(be, 0) != event_time_total.get(be, 0):
            net_bad += 1

    Z = z3.IntVal
    return {
        "invariants": [
            ("only hourly timecard items allowed", Z(non_tc) == 0),
            ("timecard approved, billable, in term and in range", Z(bad_item) == 0),
            ("hours match timecard", Z(bad_hours) == 0),
            ("rate matches role and work date", Z(bad_rate) == 0),
            ("amount equals hours times rate", Z(bad_amount) == 0),
            ("each eligible day billed exactly once, none ineligible", Z(cov_bad) == 0),
            ("not-to-exceed amount", nte_ok),
            ("billing date and unique ids", z3.And(Z(bad_date) == 0, Z(dup_ids) == 0)),
            ("recognition lines valid", z3.And(Z(bad_rec) == 0, Z(dup_rec) == 0)),
            ("revenue equals fees invoiced", Z(net_bad) == 0),
        ],
        "unknown": unknown,
    }
