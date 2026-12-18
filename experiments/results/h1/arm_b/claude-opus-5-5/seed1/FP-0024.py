import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Billing System Replacement
# Provider: Halcyon Wharf Partners, LLC; Client: Granite Basin Water District
# Agreement Date: 2026-06-26
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Granite Basin Water District"
AGREEMENT_DATE = datetime.date(2026, 6, 26)
TERM_START = datetime.date(2026, 7, 13)
TERM_END_ORIGINAL = datetime.date(2027, 2, 1)

FIXED_FEE = 65300000  # $653,000 in cents

# Original milestone schedule (cents)
MILESTONES_ORIGINAL = {
    "M1": 10050000,   # Discovery and Requirements Sign-off, target 2026-08-03
    "M2": 10050000,   # Data Migration Dry Run Complete, target 2026-09-02
    "M3": 15050000,   # System Integration Testing Complete, target 2026-10-28
    "M4": 15050000,   # UAT Sign-off, target 2026-12-07
    "M5": 15100000,   # Hypercare Complete, target 2027-01-13
}

# Change Order No. 1: signed 2026-12-09, effective 2026-12-18
CO1_ID = "CO1"
CO1_SIGNED = datetime.date(2026, 12, 9)
CO1_EFFECTIVE = datetime.date(2026, 12, 18)
CO1_MILESTONES = {
    "M1": 10050000,
    "M2": 10050000,
    "M3": 15050000,
    "M4": 12750000,   # revised, target 2027-01-28
    "M5": 17400000,   # revised, target 2027-02-12
}
CO1_TERM_END = datetime.date(2027, 3, 17)

MILESTONE_NAMES = ["M1", "M2", "M3", "M4", "M5"]


def _pd(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _schedule_at(d):
    if d is not None and d >= CO1_EFFECTIVE:
        return CO1_MILESTONES
    return MILESTONES_ORIGINAL


def _term_end_at(d):
    if d is not None and d >= CO1_EFFECTIVE:
        return CO1_TERM_END
    return TERM_END_ORIGINAL


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _pd(action.get("as_of"))
    inv.append(("action as_of is a valid date", T if as_of is not None else F))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    action_month = as_of.strftime("%Y-%m")
    month_start = as_of.replace(day=1)

    # ---------------- approvals known as of the action ----------------
    approval = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if m in MILESTONE_NAMES and d is not None and d <= as_of:
            if m not in approval or d < approval[m]:
                approval[m] = d

    # expected amounts, ordered by acceptance date, capped at the fixed fee
    expected = {}
    remaining = FIXED_FEE
    for m in sorted(approval.keys(), key=lambda k: (approval[k], k)):
        sched = _schedule_at(approval[m])[m]
        amt = max(0, min(sched, remaining))
        expected[m] = amt
        remaining -= amt

    in_term = {}
    for m, d in approval.items():
        in_term[m] = (TERM_START <= d <= _term_end_at(d))

    led_be = [_dict(b) for b in _list(ledger.get("billing_events"))]
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_be = [_dict(b) for b in _list(post.get("billing_events"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]

    # ---------------- unique ids ----------------
    be_ids = [b.get("id") for b in led_be + new_be]
    rec_ids = [r.get("id") for r in led_rec + new_rec]
    new_be_ids_ok = all(isinstance(b.get("id"), str) and b.get("id") for b in new_be)
    new_rec_ids_ok = all(isinstance(r.get("id"), str) and r.get("id") for r in new_rec)
    uniq_be = len([i for i in be_ids if i is not None]) == len(set(i for i in be_ids if i is not None))
    uniq_rec = len([i for i in rec_ids if i is not None]) == len(set(i for i in rec_ids if i is not None))
    inv.append(("billing event ids present and unique",
                T if (new_be_ids_ok and uniq_be) else F))
    inv.append(("recognition line ids present and unique",
                T if (new_rec_ids_ok and uniq_rec) else F))

    # ---------------- new billing events ----------------
    posted_milestones = set()
    for b in new_be:
        bid = str(b.get("id"))
        bd = _pd(b.get("date"))
        inv.append(("billing event %s dated within action month" % bid,
                    T if (bd is not None and month_start <= bd <= as_of) else F))
        items = b.get("items")
        inv.append(("billing event %s has items" % bid,
                    T if (isinstance(items, list) and len(items) > 0) else F))
        for idx, it in enumerate(_list(items)):
            it = _dict(it)
            cat = it.get("category")
            m = it.get("milestone")
            amt = it.get("amount")
            ok = (cat == "Milestone" and m in MILESTONE_NAMES and _is_int(amt))
            inv.append(("billing %s item %d is an allowed milestone item" % (bid, idx),
                        T if ok else F))
            if not ok:
                continue
            posted_milestones.add(m)
            ad = approval.get(m)
            accepted = ad is not None and bd is not None and ad <= bd
            inv.append(("billing %s item %d milestone %s accepted before billing" % (bid, idx, m),
                        T if accepted else F))
            inv.append(("billing %s item %d amount nonzero" % (bid, idx),
                        z3.IntVal(amt) != 0))

    # ---------------- recognition lines ----------------
    all_rec_by_id = {}
    for r in led_rec + new_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in all_rec_by_id:
            all_rec_by_id[rid] = r

    def line_milestone(r, depth=0):
        src = _dict(r.get("source"))
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            return m if m in MILESTONE_NAMES else None
        if t == "reversal" and depth < 5:
            tgt = all_rec_by_id.get(src.get("reverses"))
            if tgt is not None:
                return line_milestone(tgt, depth + 1)
        return None

    reversal_counts = {}
    for r in led_rec + new_rec:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            k = src.get("reverses")
            reversal_counts[k] = reversal_counts.get(k, 0) + 1

    for r in new_rec:
        rid = str(r.get("id"))
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = r.get("amount")
        inv.append(("recognition %s period is action month" % rid,
                    T if r.get("period") == action_month else F))
        inv.append(("recognition %s amount is integer cents" % rid,
                    T if _is_int(amt) else F))
        if t == "milestone":
            m = src.get("milestone")
            ok = m in MILESTONE_NAMES
            inv.append(("recognition %s references a contract milestone" % rid,
                        T if ok else F))
            if ok:
                posted_milestones.add(m)
                ad = approval.get(m)
                inv.append(("recognition %s milestone %s accepted by period end" % (rid, m),
                            T if (ad is not None and ad <= as_of) else F))
            if _is_int(amt):
                inv.append(("recognition %s milestone amount positive" % rid,
                            z3.IntVal(amt) > 0))
        elif t == "reversal":
            tgt_id = src.get("reverses")
            tgt = all_rec_by_id.get(tgt_id)
            reason = src.get("reason")
            valid = (tgt is not None and tgt is not r
                     and _dict(tgt.get("source")).get("type") != "reversal")
            inv.append(("reversal %s references an existing recognised line" % rid,
                        T if valid else F))
            inv.append(("reversal %s has a stated reason" % rid,
                        T if (isinstance(reason, str) and reason.strip()) else F))
            inv.append(("reversal %s is the only reversal of its line" % rid,
                        T if reversal_counts.get(tgt_id, 0) <= 1 else F))
            if valid and _is_int(amt) and _is_int(tgt.get("amount")):
                inv.append(("reversal %s exactly negates the reversed line" % rid,
                            z3.And(z3.IntVal(amt) < 0,
                                   z3.IntVal(amt) == -z3.IntVal(tgt.get("amount")))))
            else:
                inv.append(("reversal %s amount well formed" % rid, F))
            m = line_milestone(r)
            if m is not None:
                posted_milestones.add(m)
        else:
            inv.append(("recognition %s source type allowed on this contract" % rid, F))

    # ---------------- cumulative per-milestone checks ----------------
    billed = {m: [] for m in MILESTONE_NAMES}
    for b in led_be + new_be:
        for it in _list(b.get("items")):
            it = _dict(it)
            if it.get("category") == "Milestone" and it.get("milestone") in billed \
                    and _is_int(it.get("amount")):
                billed[it["milestone"]].append(it["amount"])

    recog = {m: [] for m in MILESTONE_NAMES}
    for r in led_rec + new_rec:
        m = line_milestone(r)
        if m is not None and _is_int(r.get("amount")):
            recog[m].append(r["amount"])

    for m in MILESTONE_NAMES:
        bsum = _sum(billed[m])
        rsum = _sum(recog[m])
        if m not in approval:
            inv.append(("%s not billed before written acceptance" % m, bsum == 0))
            inv.append(("%s not recognised before written acceptance" % m, rsum == 0))
        else:
            e = z3.IntVal(expected[m])
            if in_term[m]:
                inv.append(("%s billed exactly once at contract amount" % m, bsum == e))
                inv.append(("%s recognised exactly once at contract amount" % m, rsum == e))
            else:
                inv.append(("%s billed amount valid" % m, z3.Or(bsum == 0, bsum == e)))
                inv.append(("%s recognised amount valid" % m, z3.Or(rsum == 0, rsum == e)))
                if m in posted_milestones:
                    unknown.append("%s accepted on %s outside the contract term; entitlement "
                                   "needs a person's decision" % (m, approval[m].isoformat()))

    all_b = [v for m in MILESTONE_NAMES for v in billed[m]]
    all_r = [v for m in MILESTONE_NAMES for v in recog[m]]
    inv.append(("cumulative billing within fixed fee",
                z3.And(_sum(all_b) <= z3.IntVal(FIXED_FEE), _sum(all_b) >= 0)))
    inv.append(("cumulative revenue within fixed fee",
                z3.And(_sum(all_r) <= z3.IntVal(FIXED_FEE), _sum(all_r) >= 0)))

    return {"invariants": inv, "unknown": unknown}
