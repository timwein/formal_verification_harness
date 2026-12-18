import z3
import datetime


def _d(s):
    return datetime.date.fromisoformat(s)


TERM_START = "2026-02-09"
TERM_END = "2026-06-04"
NTE = 35600000
THRESH_Q = 1370 * 4
BASE = {"Engagement Manager": 315, "Senior Consultant": 210, "Consultant": 180,
        "Business Analyst": 130, "Project Coordinator": 120}


def _rate_dollars(role, day):
    if role not in BASE:
        return None
    r = BASE[role]
    if day >= "2026-03-13":
        if role == "Senior Consultant":
            r = 225
        elif role == "Consultant":
            r = 185
        elif role == "Business Analyst":
            r = 135
    if day >= "2026-05-20":
        # CO2 senior consultant rate does not override CO1 clause 1 (no express override)
        if role == "Business Analyst":
            r = 145
    return r


def _day_amount(role, day, q, cum):
    """returns amount cents, rate set for this day, new cum"""
    r = _rate_dollars(role, day)
    full_q = max(0, min(q, THRESH_Q - cum))
    disc_q = q - full_q
    dr = (r * 95) // 100
    amt = full_q * r * 100 // 4 + disc_q * dr * 100 // 4
    rates = set()
    if full_q:
        rates.add(r * 100)
    if disc_q:
        rates.add(dr * 100)
    return amt, rates, cum + q


def check(history, ledger, action):
    inv = []
    unknown = []
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    try:
        _d(as_of)
    except Exception:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}

    roles = {}
    for a in history.get("assignments", []) or []:
        roles[a.get("id")] = a.get("role")
    hours = {}
    week_of = {}
    elig_tc = set()
    for tc in history.get("timecards", []) or []:
        try:
            ws = _d(tc["week_start"])
            tid = tc["id"]
            week_of[tid] = tc
            if tc.get("status") == "Approved" and tc.get("billable") is True \
                    and tc.get("assignment") in roles:
                elig_tc.add(tid)
            for i, q in enumerate(tc.get("hours_q", [])):
                hours[(tid, (ws + datetime.timedelta(days=i)).isoformat())] = q
        except Exception:
            pass

    def role_of(tid):
        return roles.get(week_of[tid].get("assignment"))

    coverage = {}
    cum = [0]
    ok_flags = {"item": [], "rate": [], "amount": [], "cover": [], "kind": []}

    def process(item, is_new):
        try:
            tid = item["timecard"]
            f, t = item["work_from"], item["work_to"]
            fd, td = _d(f), _d(t)
            if tid not in week_of or fd > td:
                return False, 0, None
            ws = _d(week_of[tid]["week_start"])
            if fd < ws or td > ws + datetime.timedelta(days=6):
                return False, 0, None
            valid = tid in elig_tc
            role = role_of(tid)
            total_amt = 0
            tot_h = 0
            rates = set()
            day_ok = True
            d = fd
            while d <= td:
                ds = d.isoformat()
                q = hours.get((tid, ds), 0)
                if q > 0:
                    if ds < TERM_START or ds > TERM_END or ds > as_of:
                        day_ok = False
                    coverage[(tid, ds)] = coverage.get((tid, ds), 0) + 1
                    if _rate_dollars(role, ds) is None:
                        return False, 0, None
                    a, rs, cum[0] = _day_amount(role, ds, q, cum[0])
                    total_amt += a
                    rates |= rs
                    tot_h += q
                d += datetime.timedelta(days=1)
            good = valid and day_ok
            if is_new:
                good = good and item.get("hours_q") == tot_h and tot_h > 0
                ok_flags["amount"].append(z3.IntVal(item.get("amount")) == z3.IntVal(total_amt))
                if len(rates) == 1:
                    ok_flags["rate"].append(z3.IntVal(item.get("rate")) == z3.IntVal(list(rates)[0]))
            return good, total_amt, tot_h
        except Exception:
            return False, 0, None

    # ledger
    ledger_total = 0
    ids = []
    event_amt = {}
    event_month = {}
    for be in ledger.get("billing_events", []) or []:
        ids.append(be.get("id"))
        s = 0
        for it in be.get("items", []) or []:
            s += it.get("amount", 0) if isinstance(it.get("amount"), int) else 0
            if it.get("category") == "Timecard":
                try:
                    cum[0] += it.get("hours_q", 0)
                    tid = it["timecard"]
                    fd, td = _d(it["work_from"]), _d(it["work_to"])
                    d = fd
                    while d <= td:
                        if hours.get((tid, d.isoformat()), 0) > 0:
                            k = (tid, d.isoformat())
                            coverage[k] = coverage.get(k, 0) + 1
                        d += datetime.timedelta(days=1)
                except Exception:
                    pass
        event_amt[be.get("id")] = s
        event_month[be.get("id")] = str(be.get("date", ""))[:7]
        ledger_total += s

    # post
    post_total = 0
    for be in post.get("billing_events", []) or []:
        ids.append(be.get("id"))
        ok_flags["item"].append(z3.BoolVal(str(be.get("date")) == as_of))
        s = 0
        for it in be.get("items", []) or []:
            if it.get("category") != "Timecard":
                ok_flags["kind"].append(z3.BoolVal(False))
                continue
            good, exp, h = process(it, True)
            ok_flags["item"].append(z3.BoolVal(bool(good)))
            a = it.get("amount")
            s += a if isinstance(a, int) else 0
        event_amt[be.get("id")] = s
        event_month[be.get("id")] = str(be.get("date", ""))[:7]
        post_total += s

    inv.append(("only eligible timecard items on correct date",
                z3.And(z3.BoolVal(True), *ok_flags["item"], *ok_flags["kind"])))
    inv.append(("amount matches rate, hours, discount",
                z3.And(z3.BoolVal(True), *ok_flags["amount"])))
    inv.append(("rate matches role and date",
                z3.And(z3.BoolVal(True), *ok_flags["rate"])))
    inv.append(("unique billing event ids",
                z3.BoolVal(len(ids) == len(set(ids)))))
    inv.append(("no hours invoiced twice",
                z3.BoolVal(all(v <= 1 for v in coverage.values()))))
    inv.append(("not-to-exceed cap",
                z3.IntVal(ledger_total) + z3.IntVal(post_total) <= z3.IntVal(NTE)))

    # completeness
    eligible = []
    for (tid, ds), q in hours.items():
        if tid in elig_tc and q > 0 and TERM_START <= ds <= TERM_END and ds <= as_of \
                and _rate_dollars(role_of(tid), ds) is not None:
            eligible.append((ds, tid, q))
    eligible.sort()
    c = 0
    full = 0
    for ds, tid, q in eligible:
        a, _, c = _day_amount(role_of(tid), ds, q, c)
        full += a
    if full <= NTE:
        inv.append(("all approved billable hours invoiced",
                    z3.BoolVal(all(coverage.get((tid, ds), 0) >= 1 for ds, tid, q in eligible))))
    else:
        inv.append(("invoiced up to cap only", z3.BoolVal(True)))

    # recognition
    rec_sum = {}
    rec_ok = []
    for line in (ledger.get("recognition", []) or []) + (post.get("recognition", []) or []):
        src = line.get("source") or {}
        if src.get("type") != "timecard":
            rec_ok.append(z3.BoolVal(False))
            continue
        be = src.get("billing_event")
        if be not in event_amt:
            rec_ok.append(z3.BoolVal(False))
            continue
        a = line.get("amount")
        if not isinstance(a, int):
            rec_ok.append(z3.BoolVal(False))
            continue
        rec_sum[be] = rec_sum.get(be, 0) + a
        rec_ok.append(z3.BoolVal(line.get("period") == event_month[be]))
    inv.append(("recognition lines valid and in invoice month", z3.And(z3.BoolVal(True), *rec_ok)))
    inv.append(("revenue equals amount invoiced per event",
                z3.And(z3.BoolVal(True),
                       *[z3.IntVal(rec_sum.get(k, 0)) == z3.IntVal(v) for k, v in event_amt.items()])))
    rid = [l.get("id") for l in (ledger.get("recognition", []) or []) + (post.get("recognition", []) or [])]
    inv.append(("unique recognition ids", z3.BoolVal(len(rid) == len(set(rid)))))
    inv.append(("cumulative revenue within cap",
                z3.IntVal(sum(rec_sum.values())) <= z3.IntVal(NTE)))
    return {"invariants": inv, "unknown": unknown}
