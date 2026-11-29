import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Provider: Quorum Peak Technologies, Inc.  Client: City of Easton Falls
# Agreement date 2025-07-21; Term 2025-07-28 .. 2026-04-27
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 7, 21)
TERM_START = datetime.date(2025, 7, 28)
TERM_END = datetime.date(2026, 4, 27)

BASE_FIXED_FEE = 53200000  # $532,000 in cents

BASE_MILESTONES = {
    "M1": 8400000,   # Discovery and Requirements Sign-off
    "M2": 8400000,   # Solution Design Approval
    "M3": 8400000,   # Configuration Complete
    "M4": 8400000,   # System Integration Testing Complete
    "M5": 5600000,   # User Acceptance Testing Sign-off
    "M6": 14000000,  # Production Go-Live
}

# Change Order No. 1, effective 2025-09-26: adds M7 for $52,000 and raises the fee by $52,000
CO1_EFFECTIVE = datetime.date(2025, 9, 26)
CO1_MILESTONE = "M7"
CO1_AMOUNT = 5200000

# Change Order No. 2, effective 2025-12-29: changes only target dates (M3, M5, M6).
# Amounts and the fee are unchanged. Target dates do not affect billing or recognition.
CO2_EFFECTIVE = datetime.date(2025, 12, 29)


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _period(s):
    try:
        if not isinstance(s, str) or len(s) != 7:
            return None
        d = datetime.datetime.strptime(s + "-01", "%Y-%m-%d").date()
        return (d.year, d.month)
    except Exception:
        return None


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _milestones_at(d):
    ms = dict(BASE_MILESTONES)
    if d is not None and d >= CO1_EFFECTIVE:
        ms[CO1_MILESTONE] = CO1_AMOUNT
    return ms


def _fee_at(d):
    fee = BASE_FIXED_FEE
    if d is not None and d >= CO1_EFFECTIVE:
        fee += CO1_AMOUNT
    return fee


def _list(x):
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, expr):
        inv.append((name, expr))

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", F)
        return {"invariants": inv, "unknown": unknown}
    as_of_period = (as_of.year, as_of.month)

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    ms_now = _milestones_at(as_of)
    fee_now = _fee_at(as_of)

    # ---------------- approvals (facts dated on or before as_of) ----------------
    approved = {}  # milestone -> earliest valid approval date
    for a in _list(history.get("approvals")):
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if d is None or d > as_of or not isinstance(m, str):
            continue
        if m not in _milestones_at(d):
            continue  # e.g. M7 "approved" before CO1 was effective
        if m not in approved or d < approved[m]:
            approved[m] = d

    # ---------------- billing ----------------
    old_events = _list(ledger.get("billing_events"))
    new_events_raw = post.get("billing_events")
    if new_events_raw is not None and not isinstance(new_events_raw, list):
        add("post billing_events is a list", F)
    new_events_raw = new_events_raw if isinstance(new_events_raw, list) else []
    new_events = []
    for i, e in enumerate(new_events_raw):
        if not isinstance(e, dict):
            add("billing event %d is a record" % i, F)
        else:
            new_events.append(e)

    old_ev_ids = set(e.get("id") for e in old_events)
    seen = set()
    for i, e in enumerate(new_events):
        eid = e.get("id")
        ok = isinstance(eid, str) and eid != "" and eid not in old_ev_ids and eid not in seen
        seen.add(eid)
        add("billing event %s has a new unique id" % (eid if isinstance(eid, str) else i),
            z3.BoolVal(bool(ok)))

    ms_bill_count = {m: [] for m in ms_now}
    total_billed = []

    def collect_billing(e, is_new):
        eid = e.get("id")
        tag = eid if isinstance(eid, str) else "?"
        ed = _date(e.get("date"))
        items = e.get("items")
        if is_new:
            add("billing event %s date valid and in the as_of month" % tag,
                z3.BoolVal(ed is not None and ed <= as_of and (ed.year, ed.month) == as_of_period))
            add("billing event %s has items" % tag,
                z3.BoolVal(isinstance(items, list) and len(items) > 0))
        if not isinstance(items, list):
            return
        for j, it in enumerate(items):
            if not isinstance(it, dict):
                if is_new:
                    add("billing event %s item %d is a record" % (tag, j), F)
                continue
            cat = it.get("category")
            m = it.get("milestone")
            amt = it.get("amount")
            if _is_int(amt):
                total_billed.append(amt)
            if cat == "Milestone" and isinstance(m, str) and m in ms_bill_count:
                ms_bill_count[m].append(1)
            if not is_new:
                continue
            name = "billing %s item %d" % (tag, j)
            if cat != "Milestone":
                add(name + ": only milestone billing is allowed under this fixed-fee SOW", F)
                continue
            ms_ev = _milestones_at(ed)
            if not isinstance(m, str) or m not in ms_ev:
                add(name + ": milestone exists in the contract at the billing date", F)
                continue
            if not _is_int(amt):
                add(name + ": amount is integer cents", F)
                continue
            add(name + ": %s amount equals contract amount" % m,
                z3.IntVal(amt) == z3.IntVal(ms_ev[m]))
            ad = approved.get(m)
            add(name + ": %s accepted in writing on or before billing date" % m,
                z3.BoolVal(ad is not None and ed is not None and ad <= ed))

    for e in old_events:
        collect_billing(e, False)
    for e in new_events:
        collect_billing(e, True)

    for m, amt in ms_now.items():
        cnt = z3.Sum([z3.IntVal(c) for c in ms_bill_count[m]]) if ms_bill_count[m] else z3.IntVal(0)
        add("milestone %s billed at most once" % m, cnt <= 1)
        if m in approved:
            add("accepted milestone %s has been billed" % m, cnt == 1)
        else:
            add("unaccepted milestone %s not billed" % m, cnt == 0)

    tb = z3.Sum([z3.IntVal(x) for x in total_billed]) if total_billed else z3.IntVal(0)
    add("cumulative billing within fixed fee", tb <= z3.IntVal(fee_now))

    # ---------------- recognition ----------------
    old_lines = _list(ledger.get("recognition"))
    new_lines_raw = post.get("recognition")
    if new_lines_raw is not None and not isinstance(new_lines_raw, list):
        add("post recognition is a list", F)
    new_lines_raw = new_lines_raw if isinstance(new_lines_raw, list) else []
    new_lines = []
    for i, l in enumerate(new_lines_raw):
        if not isinstance(l, dict):
            add("recognition line %d is a record" % i, F)
        else:
            new_lines.append(l)

    all_lines = old_lines + new_lines
    by_id = {}
    for l in all_lines:
        lid = l.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = l

    old_line_ids = set(l.get("id") for l in old_lines)
    seen = set()
    for i, l in enumerate(new_lines):
        lid = l.get("id")
        ok = isinstance(lid, str) and lid != "" and lid not in old_line_ids and lid not in seen
        seen.add(lid)
        add("recognition line %s has a new unique id" % (lid if isinstance(lid, str) else i),
            z3.BoolVal(bool(ok)))

    def src(l):
        s = l.get("source")
        return s if isinstance(s, dict) else {}

    def line_milestone(l, depth=0):
        s = src(l)
        t = s.get("type")
        if t == "milestone":
            return s.get("milestone")
        if t == "reversal" and depth < 5:
            tgt = by_id.get(s.get("reverses"))
            if tgt is not None and tgt is not l:
                return line_milestone(tgt, depth + 1)
        return None

    # per-line checks on new lines
    for i, l in enumerate(new_lines):
        lid = l.get("id")
        tag = lid if isinstance(lid, str) else str(i)
        name = "recognition %s" % tag
        p = _period(l.get("period"))
        add(name + ": period is the as_of month", z3.BoolVal(p == as_of_period))
        amt = l.get("amount")
        if not _is_int(amt):
            add(name + ": amount is integer cents", F)
            continue
        s = src(l)
        t = s.get("type")
        if t == "milestone":
            m = s.get("milestone")
            if not isinstance(m, str) or m not in ms_now:
                add(name + ": milestone exists in the contract", F)
                continue
            add(name + ": %s amount equals contract amount" % m,
                z3.IntVal(amt) == z3.IntVal(ms_now[m]))
            add(name + ": %s accepted in writing on or before as_of" % m,
                z3.BoolVal(m in approved))
        elif t == "reversal":
            rid = s.get("reverses")
            tgt = by_id.get(rid) if isinstance(rid, str) else None
            reason = s.get("reason")
            add(name + ": reversal has a stated reason",
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            if tgt is None or tgt is l:
                add(name + ": reversal references an existing line", F)
                continue
            tt = src(tgt).get("type")
            add(name + ": reversal does not reverse a reversal", z3.BoolVal(tt != "reversal"))
            tamt = tgt.get("amount")
            if not _is_int(tamt):
                add(name + ": reversed line amount valid", F)
                continue
            add(name + ": reversal amount negates reversed line",
                z3.IntVal(amt) == z3.IntVal(-tamt))
            tp = _period(tgt.get("period"))
            add(name + ": reversed line is not in a later period",
                z3.BoolVal(tp is not None and p is not None and tp <= p))
        else:
            add(name + ": only milestone revenue and reversals are allowed under this SOW", F)

    # each line reversed at most once
    rev_counts = {}
    for l in all_lines:
        s = src(l)
        if s.get("type") == "reversal" and isinstance(s.get("reverses"), str):
            rev_counts[s["reverses"]] = rev_counts.get(s["reverses"], 0) + 1
    for rid, c in rev_counts.items():
        add("line %s reversed at most once" % rid, z3.IntVal(c) <= 1)

    # cumulative per milestone
    per_ms = {m: [] for m in ms_now}
    total_rev = []
    for l in all_lines:
        amt = l.get("amount")
        if not _is_int(amt):
            continue
        total_rev.append(amt)
        m = line_milestone(l)
        if isinstance(m, str) and m in per_ms:
            per_ms[m].append(amt)
    for m, amt in ms_now.items():
        net = z3.Sum([z3.IntVal(x) for x in per_ms[m]]) if per_ms[m] else z3.IntVal(0)
        if m in approved:
            add("accepted milestone %s recognised exactly once at contract amount" % m,
                net == z3.IntVal(amt))
        else:
            add("no revenue for unaccepted milestone %s" % m, net == 0)

    tr = z3.Sum([z3.IntVal(x) for x in total_rev]) if total_rev else z3.IntVal(0)
    add("cumulative revenue within transaction price", tr <= z3.IntVal(fee_now))
    add("cumulative revenue not negative", tr >= 0)

    return {"invariants": inv, "unknown": unknown}
