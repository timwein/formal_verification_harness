import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Tessera Systems Integration, LLC / Harborview Regional
# Transit Authority. PSA Rollout, Fixed Fee SOW.
# ---------------------------------------------------------------------------
PROVIDER = "Tessera Systems Integration, LLC"
CLIENT = "Harborview Regional Transit Authority"
AGREEMENT_DATE = datetime.date(2026, 6, 19)
TERM_START = datetime.date(2026, 7, 6)
TERM_END = datetime.date(2027, 3, 12)
FIXED_FEE = 19400000            # $194,000.00 in cents
DEPOSIT = 4800000               # $48,000.00 in cents

MILESTONES = {                  # amount in cents; target dates are informational
    "M1": 3700000,   # Solution Design Approval, target 2026-08-21
    "M2": 5550000,   # Data Migration Dry Run Complete, target 2026-09-11
    "M3": 2750000,   # System Integration Testing Complete, target 2026-11-03
    "M4": 1850000,   # User Acceptance Testing Sign-off, target 2026-11-30
    "M5": 1850000,   # Production Go-Live, target 2027-01-05
    "M6": 3700000,   # Hypercare Complete, target 2027-02-05
}
MILESTONE_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6"]
ALLOWED_RECOG_TYPES = ("milestone", "reversal")
CHANGE_ORDERS = []              # none signed


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str):
        return None
    try:
        d = datetime.datetime.strptime(s + "-01", "%Y-%m-%d").date()
        if d.strftime("%Y-%m") != s:
            return None
        return s
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    invs = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, expr):
        invs.append((name, expr))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action as_of date is valid", F)
        return {"invariants": invs, "unknown": unknown}
    as_of_period = as_of.strftime("%Y-%m")
    month_start = as_of.replace(day=1)
    post = _dict(action.get("post"))

    # ---------------- approvals known at as_of ----------------
    approved = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    # deposit credit in order of acceptance (ties broken by milestone number)
    order = sorted(approved.keys(), key=lambda m: (approved[m], MILESTONE_ORDER.index(m)))
    credit = {}
    remaining = DEPOSIT
    for m in order:
        c = min(MILESTONES[m], remaining)
        credit[m] = c
        remaining -= c

    # ---------------- billing events ----------------
    events = []
    for e in _list(ledger.get("billing_events")):
        events.append((_dict(e), False))
    for e in _list(post.get("billing_events")):
        events.append((_dict(e), True))

    ev_ids = []
    ms_bill_count = {m: 0 for m in MILESTONES}
    deposit_pos_count = 0

    for idx, (e, is_post) in enumerate(events):
        eid = e.get("id")
        ev_ids.append(eid)
        label = str(eid) if eid is not None else "#%d" % idx
        ed = _date(e.get("date"))
        items = e.get("items")
        if ed is None or not isinstance(items, list):
            add("billing event %s well-formed" % label, F)
            continue
        add("billing event %s dated on or before as_of" % label,
            z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal()))

        has_dep_pos = False
        ms_amounts = []
        dep_credits = []
        expected_net = 0
        net_known = True
        for j, it in enumerate(items):
            it = _dict(it)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            iname = "billing event %s item %d" % (label, j)
            if amt is None:
                add(iname + " has integer amount", F)
                net_known = False
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    add(iname + " milestone is defined in contract", F)
                    net_known = False
                    continue
                ms_bill_count[m] += 1
                if m not in approved:
                    add(iname + " milestone %s accepted in writing before billing" % m, F)
                    net_known = False
                    continue
                add(iname + " milestone %s billed on/after acceptance" % m,
                    z3.IntVal(ed.toordinal()) >= z3.IntVal(approved[m].toordinal()))
                full = MILESTONES[m]
                cr = credit[m]
                a = z3.IntVal(amt)
                add(iname + " milestone %s amount (gross or net of deposit credit)" % m,
                    z3.Or(a == z3.IntVal(full), a == z3.IntVal(full - cr)))
                ms_amounts.append(amt)
                expected_net += full - cr
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                if amt > 0:
                    has_dep_pos = True
                    deposit_pos_count += 1
                    add(iname + " deposit amount equals contract deposit",
                        z3.IntVal(amt) == z3.IntVal(DEPOSIT))
                    add(iname + " deposit invoiced on Agreement Date",
                        z3.IntVal(ed.toordinal()) == z3.IntVal(AGREEMENT_DATE.toordinal()))
                elif amt < 0:
                    dep_credits.append(amt)
                else:
                    add(iname + " deposit item nonzero", F)
            else:
                add(iname + " category/component allowed by contract", F)

        if dep_credits and not ms_amounts:
            add("billing event %s deposit credit only against milestone invoice" % label, F)
        if ms_amounts and net_known:
            add("billing event %s milestone net of deposit credit" % label,
                z3.Sum([z3.IntVal(x) for x in ms_amounts + dep_credits] + [z3.IntVal(0)])
                == z3.IntVal(expected_net))

        if is_post:
            ok = ed >= month_start or (has_dep_pos and ed == AGREEMENT_DATE)
            add("billing event %s dated within the action month" % label, z3.BoolVal(ok))

    add("billing event ids unique",
        z3.BoolVal(all(i is not None for i in ev_ids) and len(set(map(str, ev_ids))) == len(ev_ids)))

    for m in MILESTONES:
        cnt = z3.IntVal(ms_bill_count[m])
        if m in approved:
            add("milestone %s billed exactly once after acceptance" % m, cnt == z3.IntVal(1))
        else:
            add("milestone %s not billed before acceptance" % m, cnt == z3.IntVal(0))

    if as_of >= AGREEMENT_DATE:
        add("deposit invoiced exactly once", z3.IntVal(deposit_pos_count) == z3.IntVal(1))
    else:
        add("no deposit before Agreement Date", z3.IntVal(deposit_pos_count) == z3.IntVal(0))

    # ---------------- recognition ----------------
    lines = []
    for r in _list(ledger.get("recognition")):
        lines.append((_dict(r), False))
    for r in _list(post.get("recognition")):
        lines.append((_dict(r), True))

    rid_list = [r.get("id") for r, _ in lines]
    add("recognition ids unique",
        z3.BoolVal(all(i is not None for i in rid_list) and len(set(map(str, rid_list))) == len(rid_list)))

    by_id = {}
    for r, _ in lines:
        if r.get("id") is not None:
            by_id.setdefault(str(r.get("id")), r)

    reversed_count = {}
    for r, _ in lines:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = str(src.get("reverses"))
            reversed_count[t] = reversed_count.get(t, 0) + 1

    ms_net = {m: [] for m in MILESTONES}
    all_amounts = []

    for idx, (r, is_post) in enumerate(lines):
        rid = r.get("id")
        label = str(rid) if rid is not None else "#%d" % idx
        amt = _int(r.get("amount"))
        per = _period(r.get("period"))
        src = _dict(r.get("source"))
        st = src.get("type")
        if amt is None or per is None:
            add("recognition %s well-formed" % label, F)
            continue
        all_amounts.append(amt)
        add("recognition %s period not after as_of" % label, z3.BoolVal(per <= as_of_period))
        if is_post:
            add("recognition %s period is the action month" % label,
                z3.BoolVal(per == as_of_period))
        if st not in ALLOWED_RECOG_TYPES:
            add("recognition %s source type allowed by contract" % label, F)
            continue
        if st == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                add("recognition %s milestone defined" % label, F)
                continue
            if m not in approved:
                add("recognition %s milestone %s accepted before revenue" % (label, m), F)
                continue
            add("recognition %s milestone %s amount" % (label, m),
                z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
            add("recognition %s milestone %s in month of acceptance" % (label, m),
                z3.BoolVal(per == approved[m].strftime("%Y-%m")))
            if reversed_count.get(str(rid), 0) == 0:
                ms_net[m].append(amt)
        else:  # reversal
            t = src.get("reverses")
            reason = src.get("reason")
            target = by_id.get(str(t)) if t is not None else None
            if target is None or str(t) == str(rid):
                add("recognition %s reverses an existing line" % label, F)
                continue
            tsrc = _dict(target.get("source"))
            tamt = _int(target.get("amount"))
            tper = _period(target.get("period"))
            ok = (tsrc.get("type") != "reversal" and tamt is not None and tper is not None
                  and per >= tper and isinstance(reason, str) and reason.strip() != ""
                  and reversed_count.get(str(t), 0) == 1)
            add("recognition %s reversal is explicit, supported and single" % label, z3.BoolVal(ok))
            if tamt is not None:
                add("recognition %s reversal negates original amount" % label,
                    z3.IntVal(amt) == z3.IntVal(-tamt))

    for m in MILESTONES:
        s = z3.Sum([z3.IntVal(x) for x in ms_net[m]] + [z3.IntVal(0)])
        if m in approved:
            add("milestone %s revenue recognised once in full on acceptance" % m,
                s == z3.IntVal(MILESTONES[m]))
        else:
            add("milestone %s no revenue before acceptance" % m, s == z3.IntVal(0))

    total_rev = z3.Sum([z3.IntVal(x) for x in all_amounts] + [z3.IntVal(0)])
    add("cumulative revenue within fixed fee", total_rev <= z3.IntVal(FIXED_FEE))
    add("cumulative revenue non-negative", total_rev >= z3.IntVal(0))

    return {"invariants": invs, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input could be evaluated", z3.BoolVal(False))], "unknown": []}
