import z3
import datetime
import itertools

# ---------------------------------------------------------------------------
# Contract constants: Tessera Systems Integration, LLC / Harborview Regional
# Transit Authority, "Professional Services Automation Rollout" (fixed fee).
# No change orders have been provided.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 6, 19)
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 3, 12)
FIXED_FEE = 19400000                      # $194,000.00 in cents
DEPOSIT = 4800000                         # $48,000.00 in cents
DEPOSIT_MONTH = "2026-06"                 # deposit invoiced on the Agreement Date
DEPOSIT_DUE_BY = datetime.date(2026, 6, 30)  # month end of the Agreement Date
MILESTONE_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6"]
MILESTONES = {
    "M1": 3700000,   # Solution Design Approval
    "M2": 5550000,   # Data Migration Dry Run Complete
    "M3": 2750000,   # System Integration Testing Complete
    "M4": 1850000,   # User Acceptance Testing Sign-off
    "M5": 1850000,   # Production Go-Live
    "M6": 3700000,   # Hypercare Complete
}


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def _ieq(a, b):
    if _i(a) is None or _i(b) is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _credits(order):
    rem = DEPOSIT
    out = {}
    for m in order:
        c = min(rem, MILESTONES[m])
        out[m] = c
        rem -= c
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, expr):
        inv.append((name, expr))

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action has a valid as_of date", z3.BoolVal(False))],
                "unknown": []}
    as_of_month = as_of.strftime("%Y-%m")
    month_start = as_of.replace(day=1)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    led_be = _lst(ledger.get("billing_events"))
    led_rt = _lst(ledger.get("recognition"))
    post_be = _lst(post.get("billing_events"))
    post_rt = _lst(post.get("recognition"))
    if not isinstance(post.get("billing_events", []), list) or not isinstance(post.get("recognition", []), list):
        add("post is well formed", z3.BoolVal(False))

    # ---------------- approvals known as of the action date ----------------
    approved = {}
    for a in _lst(history.get("approvals")):
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if m in MILESTONES and dt is not None and dt <= as_of:
            if m not in approved or dt < approved[m]:
                approved[m] = dt

    base_order = sorted(approved, key=lambda m: (approved[m], MILESTONE_ORDER.index(m)))
    credit = _credits(base_order)
    net = {m: MILESTONES[m] - credit.get(m, 0) for m in MILESTONES}

    # Same-day acceptance making the deposit-credit order ambiguous
    groups = []
    for _, g in itertools.groupby(base_order, key=lambda m: approved[m]):
        groups.append(list(g))
    ambiguous = set()
    if any(len(g) > 1 for g in groups):
        perms = [list(itertools.permutations(g)) for g in groups]
        for combo in itertools.product(*perms):
            order = [m for g in combo for m in g]
            c = _credits(order)
            for m in order:
                if c[m] != credit[m]:
                    ambiguous.add(m)

    # ---------------- id uniqueness ----------------
    led_be_ids = [e.get("id") for e in led_be]
    for e in post_be:
        eid = e.get("id")
        ok = isinstance(eid, str) and eid not in led_be_ids and \
            sum(1 for x in post_be if x.get("id") == eid) == 1
        add("billing event id %s is new and unique" % eid, z3.BoolVal(ok))
    led_rt_ids = [r.get("id") for r in led_rt]
    for r in post_rt:
        rid = r.get("id")
        ok = isinstance(rid, str) and rid not in led_rt_ids and \
            sum(1 for x in post_rt if x.get("id") == rid) == 1
        add("recognition id %s is new and unique" % rid, z3.BoolVal(ok))

    # ---------------- billing: posted events ----------------
    post_ms_billed = set()
    for e in post_be:
        eid = e.get("id")
        ed = _d(e.get("date"))
        items = e.get("items")
        if ed is None or not isinstance(items, list):
            add("billing event %s has a valid date and items" % eid, z3.BoolVal(False))
            continue
        add("billing event %s dated within the action month" % eid,
            z3.And(z3.IntVal(ed.toordinal()) >= z3.IntVal(month_start.toordinal()),
                   z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal())))
        ms_sum = []
        neg_dep = []
        ms_in_event = []
        for it in items:
            if not isinstance(it, dict):
                add("billing event %s item is well formed" % eid, z3.BoolVal(False))
                continue
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES or amt is None:
                    add("billing event %s milestone item is a contract milestone" % eid,
                        z3.BoolVal(False))
                    continue
                post_ms_billed.add(m)
                ms_in_event.append(m)
                ms_sum.append(amt)
                if m not in approved:
                    add("%s billed only after written acceptance" % m, z3.BoolVal(False))
                    continue
                add("%s billed on or after its acceptance date" % m,
                    z3.IntVal(ed.toordinal()) >= z3.IntVal(approved[m].toordinal()))
                add("%s billed amount is the milestone fee (gross or net of deposit credit)" % m,
                    z3.Or(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]),
                          z3.IntVal(amt) == z3.IntVal(net[m])))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                if amt is None:
                    add("billing event %s deposit item has an integer amount" % eid,
                        z3.BoolVal(False))
                    continue
                if amt > 0:
                    add("deposit invoiced at $48,000",
                        z3.IntVal(amt) == z3.IntVal(DEPOSIT))
                    add("deposit invoiced in the Agreement Date month",
                        z3.BoolVal(ed.strftime("%Y-%m") == DEPOSIT_MONTH and ed >= AGREEMENT_DATE))
                elif amt < 0:
                    neg_dep.append(amt)
            else:
                add("billing event %s item category %s/%s allowed by contract"
                    % (eid, cat, it.get("component")), z3.BoolVal(False))
        expected = sum(net[m] for m in ms_in_event if m in approved)
        add("billing event %s milestone billing net of deposit credit is correct" % eid,
            z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in ms_sum + neg_dep]) == z3.IntVal(expected))

    if ambiguous & post_ms_billed:
        unknown.append("Milestones accepted on the same day; order of deposit credit not determined")

    # ---------------- billing: cumulative ----------------
    all_be = led_be + post_be
    ms_count = {m: 0 for m in MILESTONES}
    dep_pos = []
    total_billed = []
    for e in all_be:
        items = e.get("items") if isinstance(e.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            amt = _i(it.get("amount"))
            if amt is None:
                continue
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                ms_count[it.get("milestone")] += 1
                total_billed.append(amt)
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                total_billed.append(amt)
                if amt > 0:
                    dep_pos.append(amt)
    for m in MILESTONES:
        if m in approved:
            add("%s billed exactly once once accepted" % m, z3.IntVal(ms_count[m]) == z3.IntVal(1))
        else:
            add("%s not billed before acceptance" % m, z3.IntVal(ms_count[m]) == z3.IntVal(0))
    dep_total = z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in dep_pos])
    if as_of >= DEPOSIT_DUE_BY:
        add("deposit invoiced exactly once", dep_total == z3.IntVal(DEPOSIT))
    else:
        add("deposit not over-invoiced", dep_total <= z3.IntVal(DEPOSIT))
    add("cumulative billing within fixed fee",
        z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in total_billed]) <= z3.IntVal(FIXED_FEE))

    # ---------------- recognition: posted lines ----------------
    all_rt = led_rt + post_rt
    by_id = {}
    for r in all_rt:
        if isinstance(r.get("id"), str) and r.get("id") not in by_id:
            by_id[r.get("id")] = r
    for r in post_rt:
        rid = r.get("id")
        amt = _i(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        add("recognition %s is in the action period" % rid,
            z3.BoolVal(r.get("period") == as_of_month))
        if amt is None:
            add("recognition %s has an integer amount" % rid, z3.BoolVal(False))
            continue
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                add("recognition %s is for a contract milestone" % rid, z3.BoolVal(False))
                continue
            if m not in approved:
                add("%s revenue only after written acceptance" % m, z3.BoolVal(False))
                continue
            add("%s revenue recognised in its acceptance month" % m,
                z3.BoolVal(r.get("period") == approved[m].strftime("%Y-%m")))
            add("%s revenue equals milestone fee" % m,
                z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
        elif st == "reversal":
            tgt = by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or tgt is r or _i(tgt.get("amount")) is None:
                add("reversal %s reverses an existing line" % rid, z3.BoolVal(False))
                continue
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            add("reversal %s does not reverse a reversal" % rid,
                z3.BoolVal(tsrc.get("type") != "reversal"))
            add("reversal %s is explicit with a reason" % rid,
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            add("reversal %s exactly negates the reversed line" % rid,
                z3.IntVal(amt) == z3.IntVal(-tgt.get("amount")))
            n = sum(1 for x in all_rt
                    if isinstance(x.get("source"), dict)
                    and x["source"].get("type") == "reversal"
                    and x["source"].get("reverses") == src.get("reverses"))
            add("line %s reversed at most once" % src.get("reverses"),
                z3.IntVal(n) <= z3.IntVal(1))
        else:
            add("recognition %s source type %s allowed by contract" % (rid, st),
                z3.BoolVal(False))

    # ---------------- recognition: cumulative ----------------
    ms_rev = {m: [] for m in MILESTONES}
    total_rev = []
    for r in all_rt:
        amt = _i(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        if amt is None:
            continue
        total_rev.append(amt)
        m = None
        if src.get("type") == "milestone":
            m = src.get("milestone")
        elif src.get("type") == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is not None and isinstance(tgt.get("source"), dict) \
                    and tgt["source"].get("type") == "milestone":
                m = tgt["source"].get("milestone")
        if m in ms_rev:
            ms_rev[m].append(amt)
    for m in MILESTONES:
        s = z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in ms_rev[m]])
        exp = MILESTONES[m] if m in approved else 0
        add("%s net cumulative revenue correct as of action date" % m, s == z3.IntVal(exp))
    add("cumulative revenue within fixed fee",
        z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in total_rev]) <= z3.IntVal(FIXED_FEE))

    return {"invariants": inv, "unknown": unknown}
