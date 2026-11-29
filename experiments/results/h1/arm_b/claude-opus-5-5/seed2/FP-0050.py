import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) "Billing System Replacement"
# Provider: Sablewood Analytics, Inc.   Client: Larkspur Medical Devices, Inc.
# Agreement date 2025-08-22; Term 2025-09-01 .. 2026-02-03. No Change Orders.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Larkspur Medical Devices, Inc."
AGREEMENT_DATE = "2025-08-22"
TERM_START = "2025-09-01"
TERM_END = "2026-02-03"
TOTAL_FIXED_FEE = 39600000  # $396,000 in cents

# Each milestone is payable and earned when the Client accepts it in writing.
# Milestones may be accepted in any order.
MILESTONES = {
    "M1": 10800000,  # Solution Design Approval, target 2025-10-06
    "M2": 9000000,   # Configuration Complete, target 2025-10-29
    "M3": 9000000,   # System Integration Testing Complete, target 2025-11-26
    "M4": 10800000,  # Production Go-Live, target 2026-01-16
}
MILESTONE_TARGETS = {
    "M1": "2025-10-06",
    "M2": "2025-10-29",
    "M3": "2025-11-26",
    "M4": "2026-01-16",
}

ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_RECOGNITION_SOURCES = {"milestone", "reversal"}


def _ival(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date_ord(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s).toordinal()
    except Exception:
        return None


def _period_bounds(p):
    """Return (first_day_ordinal, last_day_ordinal) for 'YYYY-MM', or None."""
    if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
        return None
    try:
        y = int(p[:4])
        m = int(p[5:])
        if m < 1 or m > 12:
            return None
        last = calendar.monthrange(y, m)[1]
        return (datetime.date(y, m, 1).toordinal(), datetime.date(y, m, last).toordinal())
    except Exception:
        return None


def _zsum(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(v) for v in vals])


def _as_list(x):
    return x if isinstance(x, list) else []


def _as_dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []
    F = z3.BoolVal(False)
    T = z3.BoolVal(True)

    history = _as_dict(history)
    ledger = _as_dict(ledger)
    action = _as_dict(action)
    post = _as_dict(action.get("post"))

    as_of_s = action.get("as_of")
    as_of = _date_ord(as_of_s)
    if as_of is None:
        invariants.append(("valid as_of date", F))
        return {"invariants": invariants, "unknown": unknown}
    as_of_date = datetime.date.fromordinal(as_of)
    as_of_period = "%04d-%02d" % (as_of_date.year, as_of_date.month)
    month_start = datetime.date(as_of_date.year, as_of_date.month, 1).toordinal()
    AS_OF = z3.IntVal(as_of)
    MONTH_START = z3.IntVal(month_start)

    # ---- written acceptances known as of the action date (earliest per milestone)
    approval = {}
    for a in _as_list(history.get("approvals")):
        a = _as_dict(a)
        m = a.get("milestone")
        d = _date_ord(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in approval or d < approval[m]:
                approval[m] = d

    led_be = [_as_dict(b) for b in _as_list(ledger.get("billing_events"))]
    led_rt = [_as_dict(r) for r in _as_list(ledger.get("recognition"))]
    new_be = [_as_dict(b) for b in _as_list(post.get("billing_events"))]
    new_rt = [_as_dict(r) for r in _as_list(post.get("recognition"))]
    all_be = led_be + new_be
    all_rt = led_rt + new_rt

    # ---------------- uniqueness of ids ----------------
    be_ids = [b.get("id") for b in all_be]
    for i, b in enumerate(new_be):
        bid = b.get("id")
        idx = len(led_be) + i
        ok = isinstance(bid, str) and bid != "" and be_ids.count(bid) == 1
        invariants.append(("billing event id %s unique" % bid,
                           z3.IntVal(be_ids.count(bid) if isinstance(bid, str) else 2) == z3.IntVal(1) if ok or True else F))
        if not (isinstance(bid, str) and bid != ""):
            invariants.append(("billing event %d has an id" % idx, F))
    rt_ids = [r.get("id") for r in all_rt]
    for i, r in enumerate(new_rt):
        rid = r.get("id")
        cnt = rt_ids.count(rid) if isinstance(rid, str) and rid != "" else 2
        invariants.append(("recognition id %s unique" % rid, z3.IntVal(cnt) == z3.IntVal(1)))

    # ---------------- new billing events ----------------
    for b in new_be:
        bid = b.get("id")
        d = _date_ord(b.get("date"))
        if d is None:
            invariants.append(("billing %s valid date" % bid, F))
            d_val = None
        else:
            D = z3.IntVal(d)
            invariants.append(("billing %s dated in action month, not after as_of" % bid,
                               z3.And(D >= MONTH_START, D <= AS_OF)))
            d_val = d
        items = b.get("items")
        if not isinstance(items, list) or len(items) == 0:
            invariants.append(("billing %s has items" % bid, F))
            continue
        for k, it in enumerate(items):
            it = _as_dict(it)
            cat = it.get("category")
            if cat not in ALLOWED_BILLING_CATEGORIES:
                invariants.append(("billing %s item %d category %s allowed by contract" % (bid, k, cat), F))
                continue
            m = it.get("milestone")
            if m not in MILESTONES:
                invariants.append(("billing %s item %d milestone %s exists" % (bid, k, m), F))
                continue
            amt = _ival(it.get("amount"))
            if amt is None:
                invariants.append(("billing %s %s amount is integer cents" % (bid, m), F))
            else:
                invariants.append(("billing %s %s amount equals contract amount" % (bid, m),
                                   z3.IntVal(amt) == z3.IntVal(MILESTONES[m])))
            if m not in approval or d_val is None:
                invariants.append(("billing %s %s only after written acceptance" % (bid, m), F))
            else:
                invariants.append(("billing %s %s only after written acceptance" % (bid, m),
                                   z3.IntVal(approval[m]) <= z3.IntVal(d_val)))

    # ---------------- aggregate billing ----------------
    billed_amounts = []
    billed_count = {m: 0 for m in MILESTONES}
    for b in all_be:
        for it in _as_list(b.get("items")):
            it = _as_dict(it)
            a = _ival(it.get("amount"))
            if a is not None:
                billed_amounts.append(a)
            if it.get("category") == "Milestone" and it.get("milestone") in billed_count:
                billed_count[it.get("milestone")] += 1
    for m in MILESTONES:
        invariants.append(("milestone %s billed at most once" % m,
                           z3.IntVal(billed_count[m]) <= z3.IntVal(1)))
    invariants.append(("cumulative billing within fixed fee",
                       _zsum(billed_amounts) <= z3.IntVal(TOTAL_FIXED_FEE)))

    # ---------------- recognition lines ----------------
    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def src(r):
        return _as_dict(r.get("source"))

    prior_ids = set(r.get("id") for r in led_rt if isinstance(r.get("id"), str))
    for i, r in enumerate(new_rt):
        rid = r.get("id")
        s = src(r)
        st = s.get("type")
        if r.get("period") != as_of_period:
            invariants.append(("recognition %s period is the action month %s" % (rid, as_of_period), F))
        amt = _ival(r.get("amount"))
        if st not in ALLOWED_RECOGNITION_SOURCES:
            invariants.append(("recognition %s source %s allowed by contract" % (rid, st), F))
        elif st == "milestone":
            m = s.get("milestone")
            if m not in MILESTONES:
                invariants.append(("recognition %s milestone %s exists" % (rid, m), F))
            else:
                if amt is None:
                    invariants.append(("recognition %s amount is integer cents" % rid, F))
                else:
                    invariants.append(("recognition %s %s amount equals contract amount" % (rid, m),
                                       z3.IntVal(amt) == z3.IntVal(MILESTONES[m])))
                if m not in approval:
                    invariants.append(("recognition %s %s only after written acceptance" % (rid, m), F))
                else:
                    invariants.append(("recognition %s %s only after written acceptance" % (rid, m),
                                       z3.IntVal(approval[m]) <= AS_OF))
        else:  # reversal
            target_id = s.get("reverses")
            reason = s.get("reason")
            earlier = prior_ids | set(x.get("id") for x in new_rt[:i] if isinstance(x.get("id"), str))
            if not (isinstance(reason, str) and reason.strip()):
                invariants.append(("reversal %s has a stated reason" % rid, F))
            if not isinstance(target_id, str) or target_id not in earlier or target_id not in by_id:
                invariants.append(("reversal %s references an earlier line" % rid, F))
                continue
            tgt = by_id[target_id]
            if src(tgt).get("type") == "reversal":
                invariants.append(("reversal %s does not reverse a reversal" % rid, F))
                continue
            tamt = _ival(tgt.get("amount"))
            if amt is None or tamt is None:
                invariants.append(("reversal %s amount valid" % rid, F))
            else:
                invariants.append(("reversal %s negates the reversed line exactly" % rid,
                                   z3.And(z3.IntVal(amt) < z3.IntVal(0),
                                          z3.IntVal(amt) + z3.IntVal(tamt) == z3.IntVal(0))))

    # each line reversed at most once
    rev_count = {}
    for r in all_rt:
        s = src(r)
        if s.get("type") == "reversal":
            t = s.get("reverses")
            if isinstance(t, str):
                rev_count[t] = rev_count.get(t, 0) + 1
    for t, c in sorted(rev_count.items()):
        invariants.append(("line %s reversed at most once" % t, z3.IntVal(c) <= z3.IntVal(1)))

    # net recognised per milestone must equal amount if accepted by as_of, else zero
    net = {m: [] for m in MILESTONES}
    total = []
    for r in all_rt:
        a = _ival(r.get("amount"))
        if a is None:
            continue
        total.append(a)
        s = src(r)
        if s.get("type") == "milestone" and s.get("milestone") in net:
            net[s.get("milestone")].append(a)
        elif s.get("type") == "reversal":
            t = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if t is not None:
                ts = src(t)
                if ts.get("type") == "milestone" and ts.get("milestone") in net:
                    net[ts.get("milestone")].append(a)
    for m in MILESTONES:
        expected = MILESTONES[m] if m in approval else 0
        label = ("accepted milestone %s recognised exactly once in full" % m) if m in approval \
            else ("unaccepted milestone %s not recognised" % m)
        invariants.append((label, _zsum(net[m]) == z3.IntVal(expected)))

    invariants.append(("cumulative revenue within fixed fee",
                       z3.And(_zsum(total) <= z3.IntVal(TOTAL_FIXED_FEE),
                              _zsum(total) >= z3.IntVal(0))))

    return {"invariants": invariants, "unknown": unknown}
