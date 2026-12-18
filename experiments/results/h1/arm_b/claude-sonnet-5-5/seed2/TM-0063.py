import z3
import datetime
import calendar

TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)
CAP = 83200000
BASE_RATES = {
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}
# Change Order 1: Senior Consultant, effective 2027-01-16
CO1_EFF = datetime.date(2027, 1, 16)
CO1_RATES = {"Senior Consultant": 22000}


def _d(s):
    return datetime.date.fromisoformat(s)


def _rate(role, day):
    if role in BASE_RATES:
        return BASE_RATES[role]
    if role in CO1_RATES and day >= CO1_EFF:
        return CO1_RATES[role]
    return None


def check(history, ledger, action):
    as_of_s = action.get("as_of", "1900-01-01")
    try:
        as_of = _d(as_of_s)
    except Exception:
        as_of = datetime.date(1900, 1, 1)
    post = action.get("post", {}) or {}
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    post_events = list(post.get("billing_events", []) or [])
    post_recs = list(post.get("recognition", []) or [])

    assigns = {a.get("id"): a for a in history.get("assignments", [])}
    tcs = {t.get("id"): t for t in history.get("timecards", [])}

    def tc_day(tc, i):
        ws = _d(tc["week_start"])
        return ws + datetime.timedelta(days=i), tc["hours_q"][i]

    def tc_role(tc):
        return assigns[tc["assignment"]]["role"]

    ok_item = True
    ok_cat = True
    ok_dup = True
    ok_amt_total = True
    counts = {}
    total = 0
    for ev in events:
        for it in ev.get("items", []) or []:
            try:
                total += int(it.get("amount", 0))
            except Exception:
                ok_amt_total = False
            if it.get("category") != "Timecard":
                ok_cat = False
                continue
            try:
                tc = tcs.get(it["timecard"])
                if tc is None or tc.get("status") != "Approved" or not tc.get("billable"):
                    ok_item = False
                    continue
                role = tc_role(tc)
                wf, wt = _d(it["work_from"]), _d(it["work_to"])
                ws = _d(tc["week_start"])
                if wf > wt or wf < ws or wt > ws + datetime.timedelta(days=6):
                    ok_item = False
                    continue
                hq = 0
                amt = 0
                rates = set()
                d = wf
                while d <= wt:
                    h = tc["hours_q"][(d - ws).days]
                    if h > 0:
                        r = _rate(role, d)
                        if r is None or d < TERM_START or d > TERM_END or d > as_of:
                            ok_item = False
                            r = 0
                        hq += h
                        amt += h * r // 4
                        rates.add(r)
                        counts[(it["timecard"], d)] = counts.get((it["timecard"], d), 0) + 1
                    d += datetime.timedelta(days=1)
                if hq != it["hours_q"] or amt != it["amount"]:
                    ok_item = False
                if rates:
                    if len(rates) != 1 or it["rate"] not in rates:
                        ok_item = False
                    elif it["hours_q"] * it["rate"] != 4 * it["amount"]:
                        ok_item = False
            except Exception:
                ok_item = False
    if any(v > 1 for v in counts.values()):
        ok_dup = False

    # omissions
    eligible_total = 0
    missing = False
    for tc in history.get("timecards", []):
        try:
            if tc.get("status") != "Approved" or not tc.get("billable"):
                continue
            role = tc_role(tc)
            for i in range(7):
                d, h = tc_day(tc, i)
                if h <= 0 or d < TERM_START or d > TERM_END or d > as_of:
                    continue
                r = _rate(role, d)
                if r is None:
                    continue
                eligible_total += h * r // 4
                if counts.get((tc["id"], d), 0) < 1:
                    missing = True
        except Exception:
            pass
    ok_omit = not (missing and eligible_total <= CAP)

    # dates
    ok_dates = True
    try:
        last = calendar.monthrange(as_of.year, as_of.month)[1]
        if as_of != datetime.date(as_of.year, as_of.month, last):
            ok_dates = False
    except Exception:
        ok_dates = False
    for ev in post_events:
        if ev.get("date") != as_of_s:
            ok_dates = False
    ids = [e.get("id") for e in events]
    if len(ids) != len(set(ids)):
        ok_dates = False

    # recognition
    ok_rec = True
    ev_amt = {}
    ev_month = {}
    for ev in events:
        try:
            ev_amt[ev["id"]] = sum(int(i.get("amount", 0)) for i in ev.get("items", []))
            ev_month[ev["id"]] = ev["date"][:7]
        except Exception:
            ok_rec = False
    rsum = {}
    for r in recs:
        try:
            src = r.get("source", {}) or {}
            if src.get("type") != "timecard" or src.get("billing_event") not in ev_amt:
                ok_rec = False
                continue
            be = src["billing_event"]
            if r["period"] != ev_month[be]:
                ok_rec = False
            rsum[be] = rsum.get(be, 0) + r["amount"]
        except Exception:
            ok_rec = False
    for be, a in ev_amt.items():
        if rsum.get(be, 0) != a:
            ok_rec = False
    rids = [r.get("id") for r in recs]
    if len(rids) != len(set(rids)):
        ok_rec = False
    for r in post_recs:
        if r.get("period") != as_of_s[:7]:
            ok_rec = False

    B = z3.BoolVal
    return {
        "invariants": [
            ("only timecard billing", B(ok_cat)),
            ("timecard items valid (approved, rate, hours, amount, term)", B(ok_item)),
            ("no duplicate billing of time", B(ok_dup)),
            ("not-to-exceed cap", z3.And(B(ok_amt_total), z3.IntVal(total) <= z3.IntVal(CAP))),
            ("no omitted billable hours", B(ok_omit)),
            ("invoice dates and ids", B(ok_dates)),
            ("revenue equals invoiced, same period, no other lines", B(ok_rec)),
        ],
        "unknown": [],
    }
