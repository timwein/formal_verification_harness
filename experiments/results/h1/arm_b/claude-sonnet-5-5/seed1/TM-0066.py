import z3
from datetime import date, timedelta

NTE = 75100000
TERM_START = "2026-01-12"
TERM_END = "2026-07-10"
BASE = {"Solution Architect": 28500, "Senior Consultant": 24000, "Developer": 17000,
        "QA Analyst": 14000, "Project Coordinator": 11500}
# (effective date, role, rate in cents)
CHANGES = [("2026-03-15", "Senior Consultant", 25500), ("2026-03-15", "Developer", 19000),
           ("2026-03-15", "QA Analyst", 15000), ("2026-05-16", "Developer", 21000),
           ("2026-05-16", "QA Analyst", 15500)]
TC_TYPES = {"timecard", "reversal"}


def rate_for(role, d):
    if role not in BASE:
        return None
    r = BASE[role]
    for eff, ro, rt in sorted(CHANGES):
        if ro == role and d >= eff:
            r = rt
    return r


def _pd(s):
    try:
        return date.fromisoformat(s)
    except Exception:
        return None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    period = as_of[:7]
    I = z3.IntVal

    tcs = {t.get("id"): t for t in history.get("timecards", []) or []}
    asg = {a.get("id"): a for a in history.get("assignments", []) or []}

    def role_of(t):
        a = asg.get(t.get("assignment"))
        return a.get("role") if a else None

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    new_events = list(post.get("billing_events", []) or [])
    new_recs = list(post.get("recognition", []) or [])

    bad_items = 0
    bad_amount = 0
    bad_hours = 0
    bad_rate = 0
    bad_window = 0
    bad_cat = 0
    day_count = {}
    total_billed = 0
    event_total = {}

    for ev in events:
        et = 0
        for it in ev.get("items", []) or []:
            try:
                amt = int(it.get("amount", 0))
            except Exception:
                amt = 0
            et += amt
            total_billed += amt
            if it.get("category") != "Timecard":
                bad_cat += 1
                continue
            t = tcs.get(it.get("timecard"))
            f = _pd(str(it.get("work_from")))
            e = _pd(str(it.get("work_to")))
            ws = _pd(str(t.get("week_start"))) if t else None
            role = role_of(t) if t else None
            if t is None or f is None or e is None or ws is None or role not in BASE or e < f \
                    or (e - f).days > 400:
                bad_items += 1
                continue
            if t.get("status") != "Approved" or t.get("billable") is not True:
                bad_items += 1
            if str(e) > as_of and str(e) > str(ev.get("date", "")):
                bad_window += 1
            hrs = 0
            amount = 0
            rates = set()
            d = f
            hq = t.get("hours_q") or [0] * 7
            while d <= e:
                idx = (d - ws).days
                h = hq[idx] if 0 <= idx < 7 else None
                if h is None:
                    bad_window += 1
                elif h > 0:
                    ds = str(d)
                    if ds < TERM_START or ds > TERM_END:
                        bad_window += 1
                    r = rate_for(role, ds)
                    hrs += h
                    amount += h * r // 4
                    rates.add(r)
                    k = (t.get("id"), ds)
                    day_count[k] = day_count.get(k, 0) + 1
                d += timedelta(days=1)
            if str(e) > as_of:
                bad_window += 1
            if hrs != it.get("hours_q"):
                bad_hours += 1
            if amount != amt:
                bad_amount += 1
            if len(rates) == 1 and it.get("rate") not in rates:
                bad_rate += 1
        event_total[ev.get("id")] = et

    overlaps = sum(1 for v in day_count.values() if v > 1)

    # eligible work per history
    elig_total = 0
    elig_days = set()
    for tid, t in tcs.items():
        role = role_of(t)
        ws = _pd(str(t.get("week_start")))
        if role not in BASE or ws is None:
            continue
        if t.get("status") != "Approved" or t.get("billable") is not True:
            continue
        for i, h in enumerate(t.get("hours_q") or []):
            ds = str(ws + timedelta(days=i))
            if h > 0 and TERM_START <= ds <= TERM_END and ds <= as_of:
                elig_total += h * rate_for(role, ds) // 4
                elig_days.add((tid, ds))
    expected_total = min(NTE, elig_total)
    missing = 0 if elig_total > NTE else len(elig_days - set(day_count.keys()))

    # recognition
    line_event = {}
    for r in recs:
        s = r.get("source") or {}
        if s.get("type") == "timecard":
            line_event[r.get("id")] = s.get("billing_event")
    bad_rec = 0
    net = {}
    total_rec = 0
    for r in recs:
        s = r.get("source") or {}
        ty = s.get("type")
        try:
            a = int(r.get("amount", 0))
        except Exception:
            a = 0
        total_rec += a
        if ty not in TC_TYPES:
            bad_rec += 1
        elif ty == "timecard":
            net[s.get("billing_event")] = net.get(s.get("billing_event"), 0) + a
            if s.get("billing_event") not in event_total:
                bad_rec += 1
        else:
            tgt = s.get("reverses")
            if tgt not in line_event or not s.get("reason") or a >= 0:
                bad_rec += 1
            else:
                be = line_event[tgt]
                net[be] = net.get(be, 0) + a
    for r in new_recs:
        if r.get("period") != period:
            bad_rec += 1
    unmatched = sum(1 for k, v in event_total.items() if net.get(k, 0) != v)

    bad_dates = sum(1 for ev in new_events if ev.get("date") != as_of)
    ids = [ev.get("id") for ev in events]
    dup_ids = len(ids) - len(set(ids))
    rids = [r.get("id") for r in recs]
    dup_ids += len(rids) - len(set(rids))
    lastday = as_of[8:10] if len(as_of) == 10 else ""
    nm = _pd(as_of)
    month_end = nm is not None and (nm + timedelta(days=1)).day == 1

    return {"invariants": [
        ("only timecard fee items", I(bad_cat) == 0),
        ("items on approved billable timecards", I(bad_items) == 0),
        ("work dates in term and not future", I(bad_window) == 0),
        ("hours match timecard", I(bad_hours) == 0),
        ("rate matches role and work date", I(bad_rate) == 0),
        ("amount matches hours times rate", I(bad_amount) == 0),
        ("no double billing of work", I(overlaps) == 0),
        ("not-to-exceed cap", I(total_billed) <= I(NTE)),
        ("billed total equals eligible work up to cap", I(total_billed) == I(expected_total)),
        ("no approved work omitted", I(missing) == 0),
        ("recognition lines valid", I(bad_rec) == 0),
        ("revenue equals invoiced per event", I(unmatched) == 0),
        ("total revenue equals total billed", I(total_rec) == I(total_billed)),
        ("posting dated at as_of month end", z3.And(I(bad_dates) == 0, z3.BoolVal(month_end))),
        ("unique ids", I(dup_ids) == 0),
    ], "unknown": []}
