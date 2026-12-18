import z3
import datetime
import calendar

# ---- Contract constants (Statement of Work, Change Order No. 1) ----
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 2, 26)
NTE_CENTS = 83200000  # $832,000

BASE_RATE_CENTS = {
    "Solution Architect": 29500,
    "Engagement Manager": 28000,
    "Developer": 20500,
    "Consultant": 15500,
    "Project Coordinator": 12000,
}
CO1_ROLE = "Senior Consultant"
CO1_RATE_CENTS = 22000
CO1_EFFECTIVE = datetime.date(2027, 1, 16)

ALLOWED_BILLING_CATEGORY = "Timecard"
ALLOWED_RECOGNITION_SOURCES = {"timecard", "reversal"}

N_ASOF = "as_of is a month end"
N_EVDATE = "billing events dated at a month end on or before as_of"
N_POSTDATE = "posted billing events dated as_of"
N_EVID = "billing event ids are unique"
N_CAT = "billing limited to Timecard items under this SOW"
N_TCOK = "billed timecard is approved and billable"
N_RANGE = "billed work inside term and not after invoice date"
N_HOURS = "billed hours equal timecard hours in the work range"
N_RATE = "billed rate is the role rate on each day worked"
N_AMOUNT = "billed amount equals hours times rate over days worked"
N_OVERLAP = "no timecard hours invoiced twice"
N_NTE = "billed fees within not-to-exceed amount"
N_COMPLETE = "all approved billable hours through as_of are invoiced"
N_RECSRC = "recognition sources allowed under this SOW"
N_RECPER = "recognition periods are months not after as_of"
N_RECID = "recognition ids are unique"
N_REVNET = "revenue recognised equals billing per event"
N_REVERSAL = "reversals reverse an existing line exactly and state a reason"
N_RECNTE = "recognised revenue within not-to-exceed amount"
N_WELLFORMED = "entries are well formed"

NAMES = [
    N_ASOF, N_EVDATE, N_POSTDATE, N_EVID, N_CAT, N_TCOK, N_RANGE, N_HOURS,
    N_RATE, N_AMOUNT, N_OVERLAP, N_NTE, N_COMPLETE, N_RECSRC, N_RECPER,
    N_RECID, N_REVNET, N_REVERSAL, N_RECNTE, N_WELLFORMED,
]


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
        if 1 <= m <= 12:
            return datetime.date(y, m, 1)
    except Exception:
        return None
    return None


def _rate_on(role, day):
    """Rate in cents per hour for a role on a given day, or None if not billable."""
    if not isinstance(role, str) or day is None:
        return None
    if day < TERM_START or day > TERM_END:
        return None
    if role in BASE_RATE_CENTS:
        return BASE_RATE_CENTS[role]
    if role == CO1_ROLE and day >= CO1_EFFECTIVE:
        return CO1_RATE_CENTS
    return None


def _tc_days(tc):
    ws = _d(tc.get("week_start"))
    hq = tc.get("hours_q")
    if ws is None or not isinstance(hq, list) or len(hq) != 7:
        return None
    if not all(_int(h) and h >= 0 for h in hq):
        return None
    return [(ws + datetime.timedelta(days=i), hq[i]) for i in range(7)]


def _item_hours(item):
    h = item.get("hours_q")
    if _int(h):
        return h
    if isinstance(h, list) and h and all(_int(x) for x in h):
        return sum(h)
    return None


def _role_of(tc, assignments):
    a = assignments.get(tc.get("assignment")) if isinstance(tc.get("assignment"), str) else None
    if not isinstance(a, dict):
        return None
    return a.get("role")


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    as_of = _d(action.get("as_of"))

    checks = {name: [] for name in NAMES}
    unknown = []
    malformed = False

    def add(name, cond):
        if z3.is_expr(cond):
            checks[name].append(cond)
        else:
            checks[name].append(z3.BoolVal(bool(cond)))

    def dicts(x):
        nonlocal malformed
        if x is None:
            return []
        if not isinstance(x, list):
            malformed = True
            return []
        out = []
        for e in x:
            if isinstance(e, dict):
                out.append(e)
            else:
                malformed = True
        return out

    timecards = {}
    for t in dicts(history.get("timecards")):
        if isinstance(t.get("id"), str):
            timecards.setdefault(t["id"], t)
    assignments = {}
    for a in dicts(history.get("assignments")):
        if isinstance(a.get("id"), str):
            assignments.setdefault(a["id"], a)

    events = dicts(ledger.get("billing_events")) + dicts(post.get("billing_events"))
    post_events = dicts(post.get("billing_events"))
    recs = dicts(ledger.get("recognition")) + dicts(post.get("recognition"))

    # ---- Billing event dating and identity ----
    add(N_ASOF, as_of is not None and _month_end(as_of))
    for e in events:
        ed = _d(e.get("date"))
        add(N_EVDATE, ed is not None and as_of is not None and _month_end(ed) and ed <= as_of)
    for e in post_events:
        ed = _d(e.get("date"))
        add(N_POSTDATE, ed is not None and as_of is not None and ed == as_of)
    ev_ids = [e.get("id") for e in events]
    add(N_EVID, all(isinstance(i, str) for i in ev_ids) and len(set(ev_ids)) == len(ev_ids))

    events_by_id = {}
    for e in events:
        if isinstance(e.get("id"), str):
            events_by_id.setdefault(e["id"], e)

    # ---- Billing items ----
    billed_total = 0
    event_sums = {}
    timecard_ranges = {}
    for e in events:
        ed = _d(e.get("date"))
        items_raw = e.get("items")
        if items_raw is None:
            items_raw = []
        if not isinstance(items_raw, list):
            malformed = True
            items_raw = []
        ev_sum = 0
        for item in items_raw:
            if not isinstance(item, dict):
                malformed = True
                add(N_CAT, False)
                continue
            if item.get("category") != ALLOWED_BILLING_CATEGORY:
                add(N_CAT, False)
                continue

            tc_id = item.get("timecard")
            tc = timecards.get(tc_id) if isinstance(tc_id, str) else None
            if tc is None:
                add(N_TCOK, False)
                add(N_RANGE, False)
                add(N_HOURS, False)
                add(N_RATE, False)
                add(N_AMOUNT, False)
                amt = item.get("amount")
                if _int(amt):
                    ev_sum += amt
                    billed_total += amt
                else:
                    malformed = True
                continue

            add(N_TCOK, tc.get("status") == "Approved" and tc.get("billable") is True)

            wf = _d(item.get("work_from"))
            wt = _d(item.get("work_to"))
            ok_range = (wf is not None and wt is not None and ed is not None
                        and wf <= wt and wf >= TERM_START and wt <= TERM_END and wt <= ed)
            add(N_RANGE, ok_range)
            if wf is not None and wt is not None and wf <= wt:
                timecard_ranges.setdefault(tc_id, []).append((wf, wt))

            days = _tc_days(tc)
            amount = item.get("amount")
            rate = item.get("rate")
            if days is None or wf is None or wt is None:
                add(N_HOURS, False)
                add(N_RATE, False)
                add(N_AMOUNT, False)
            else:
                in_range = [(d, h) for d, h in days if wf <= d <= wt]
                expected_h = sum(h for _, h in in_range)
                hint = _item_hours(item)
                add(N_HOURS, hint is not None and hint == expected_h)

                role = _role_of(tc, assignments)
                worked = [(d, h) for d, h in in_range if h > 0]
                rates = set(_rate_on(role, d) for d, _ in worked)
                if len(worked) == 0:
                    rate_ok = _int(rate)
                else:
                    rate_ok = (None not in rates and len(rates) == 1
                               and _int(rate) and rate in rates)
                add(N_RATE, rate_ok)

                money4 = 0
                for d, h in worked:
                    r = _rate_on(role, d)
                    if r is None:
                        money4 = None
                        break
                    money4 += h * r
                if money4 is None or not _int(amount):
                    add(N_AMOUNT, False)
                else:
                    add(N_AMOUNT, z3.IntVal(amount) * 4 == z3.IntVal(money4))

            if _int(amount):
                ev_sum += amount
                billed_total += amount
            else:
                malformed = True
        if isinstance(e.get("id"), str):
            event_sums[e["id"]] = event_sums.get(e["id"], 0) + ev_sum

    # No hours invoiced twice: item work ranges for one timecard must be disjoint.
    for lst in timecard_ranges.values():
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a_f, a_t = lst[i]
                b_f, b_t = lst[j]
                add(N_OVERLAP, a_t < b_f or b_t < a_f)

    add(N_NTE, z3.IntVal(billed_total) <= z3.IntVal(NTE_CENTS))

    # ---- Completeness: approved billable hours through as_of are invoiced, up to NTE ----
    eligible4 = 0
    if as_of is not None:
        for tc in timecards.values():
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            days = _tc_days(tc)
            if days is None:
                continue
            role = _role_of(tc, assignments)
            for d, h in days:
                if h > 0 and d <= as_of and TERM_START <= d <= TERM_END:
                    r = _rate_on(role, d)
                    if r is not None:
                        eligible4 += h * r
    billed4 = 4 * billed_total
    target4 = min(4 * NTE_CENTS, eligible4)
    add(N_COMPLETE, as_of is not None and z3.IntVal(billed4) == z3.IntVal(target4))

    # ---- Recognition ----
    rec_ids = [r.get("id") for r in recs]
    add(N_RECID, all(isinstance(i, str) for i in rec_ids) and len(set(rec_ids)) == len(rec_ids))
    rec_by_id = {}
    for r in recs:
        if isinstance(r.get("id"), str):
            rec_by_id.setdefault(r["id"], r)

    reversed_count = {}
    for r in recs:
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if src.get("type") == "reversal" and isinstance(src.get("reverses"), str):
            reversed_count[src["reverses"]] = reversed_count.get(src["reverses"], 0) + 1

    tc_lines = {}
    net = 0
    for r in recs:
        amt = r.get("amount")
        if not _int(amt):
            malformed = True
            add(N_RECSRC, False)
            continue
        net += amt
        pd = _period(r.get("period"))
        add(N_RECPER, pd is not None and as_of is not None and pd <= as_of.replace(day=1))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        stype = src.get("type")
        if stype == "timecard":
            bid = src.get("billing_event")
            ev = events_by_id.get(bid) if isinstance(bid, str) else None
            if ev is None or not isinstance(ev.get("date"), str):
                add(N_REVNET, False)
            else:
                # period must be the invoice month; checked per line
                add(N_REVNET, r.get("period") == ev["date"][:7])
                tc_lines.setdefault(bid, []).append(amt)
        elif stype == "reversal":
            tgt_id = src.get("reverses")
            tgt = rec_by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = src.get("reason")
            ok = (tgt is not None and tgt is not r and amt < 0
                  and isinstance(reason, str) and reason.strip() != ""
                  and isinstance(tgt.get("source"), dict)
                  and tgt["source"].get("type") != "reversal"
                  and _int(tgt.get("amount")) and tgt["amount"] == -amt
                  and reversed_count.get(tgt_id, 0) == 1)
            add(N_REVERSAL, ok)
            if tgt is not None and isinstance(tgt.get("source"), dict) \
                    and tgt["source"].get("type") == "timecard":
                unknown.append("reversal of recognised timecard revenue: whether the client is credited "
                               "and the billing corrected is not recorded")
        else:
            add(N_RECSRC, False)

    # Recognition equals billing for each event, one line per event.
    for eid, s in event_sums.items():
        lines = [x for x in tc_lines.get(eid, []) if _int(x)]
        R = sum(lines)
        add(N_REVNET, len(tc_lines.get(eid, [])) <= 1 and z3.IntVal(R) == z3.IntVal(s))
    for eid in tc_lines:
        if eid not in event_sums:
            add(N_REVNET, False)

    add(N_RECNTE, z3.IntVal(net) <= z3.IntVal(NTE_CENTS))

    add(N_WELLFORMED, not malformed)

    invariants = [(name, z3.And([z3.BoolVal(True)] + checks[name])) for name in NAMES]

    seen = set()
    unk = []
    for u in unknown:
        if u not in seen:
            seen.add(u)
            unk.append(u)

    return {"invariants": invariants, "unknown": unk}
