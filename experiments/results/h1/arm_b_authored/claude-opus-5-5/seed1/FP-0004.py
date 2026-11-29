import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Ironbridge Professional Services, LLC / Tidewater Plains Credit Union
# Agreement Date 2025-12-04; Term 2025-12-29 .. 2026-06-22. No Change Orders.
# ---------------------------------------------------------------------------
FIXED_FEE = 84300000                      # $843,000 (s.4.1)
HOLDBACK = 4215000                        # $42,150 = 5% of Fixed Fee (s.6.1)
MILESTONES = {                            # Exhibit A: target date, amount (cents)
    "M1": (datetime.date(2026, 2, 20), 21100000),
    "M2": (datetime.date(2026, 3, 27), 12650000),
    "M3": (datetime.date(2026, 4, 27), 21100000),
    "M4": (datetime.date(2026, 6, 8), 25235000),
}
LATE_GRACE_DAYS = 10                      # s.7.1
LATE_CREDIT_PER_WEEK_PER_MILLE = 5        # 0.50% per full week (s.7.1)
LATE_CREDIT_CAP_PER_MILLE = 100           # max 10% (s.7.2)
HOLDBACK_COMPONENT = "holdback_release"


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    a, b = s[:4], s[5:]
    if not (a.isdigit() and b.isdigit()):
        return None
    y, m = int(a), int(b)
    if not 1 <= m <= 12:
        return None
    return y * 12 + (m - 1)


def _mi(d):
    return d.year * 12 + (d.month - 1)


def _total(vals):
    vals = list(vals)
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _adjusted(m, acc_date):
    target, amount = MILESTONES[m]
    days = (acc_date - target).days
    per_mille = 0
    if days > LATE_GRACE_DAYS:
        weeks = (days - LATE_GRACE_DAYS) // 7
        per_mille = min(weeks * LATE_CREDIT_PER_WEEK_PER_MILLE, LATE_CREDIT_CAP_PER_MILLE)
    return amount - (amount * per_mille) // 1000


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    def add(name, cond):
        inv.append((name, cond))

    def as_list(x):
        return x if isinstance(x, list) else []

    def as_dict(x):
        return x if isinstance(x, dict) else {}

    history = as_dict(history)
    ledger = as_dict(ledger)
    action = as_dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", F)
        return {"invariants": inv, "unknown": unknown}
    as_of_m = _mi(as_of)

    # ---- acceptances known on or before as_of ----
    acc = {}
    for a in as_list(history.get("approvals")):
        a = as_dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d
    final = max(acc.values()) if len(acc) == len(MILESTONES) else None
    adj = {m: _adjusted(m, acc[m]) for m in acc}

    post = as_dict(action.get("post"))
    events = [as_dict(e) for e in as_list(ledger.get("billing_events"))] + \
             [as_dict(e) for e in as_list(post.get("billing_events"))]
    lines = [as_dict(r) for r in as_list(ledger.get("recognition"))] + \
            [as_dict(r) for r in as_list(post.get("recognition"))]

    # ---- uniqueness of ids ----
    ev_ids = [e.get("id") for e in events]
    add("billing event ids unique and present",
        z3.BoolVal(all(isinstance(i, str) for i in ev_ids) and len(set(ev_ids)) == len(ev_ids)))
    ln_ids = [r.get("id") for r in lines]
    add("recognition line ids unique and present",
        z3.BoolVal(all(isinstance(i, str) for i in ln_ids) and len(set(ln_ids)) == len(ln_ids)))

    # ---- billing ----
    billed = {m: [] for m in MILESTONES}
    billed_hb = []
    for e in events:
        eid = str(e.get("id"))
        ed = _date(e.get("date"))
        add("billing event %s has valid date not after as_of" % eid,
            z3.BoolVal(ed is not None and ed <= as_of))
        items = e.get("items")
        if not isinstance(items, list) or not items:
            add("billing event %s has items" % eid, F)
            continue
        for k, it in enumerate(items):
            it = as_dict(it)
            tag = "%s item %d" % (eid, k)
            cat = it.get("category")
            amt = it.get("amount")
            if not _is_int(amt) or amt <= 0:
                add("%s amount is a positive integer" % tag, F)
                continue
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    add("%s references a contract milestone" % tag, F)
                    continue
                billed[m].append(amt)
                ok = m in acc and ed is not None and acc[m] <= ed
                add("%s milestone %s billed only after written acceptance" % (tag, m),
                    z3.BoolVal(ok))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT:
                billed_hb.append(amt)
                ok = final is not None and ed is not None and final <= ed
                add("%s holdback billed only after Final Acceptance" % tag, z3.BoolVal(ok))
            else:
                add("%s billing category allowed by fixed-fee SOW" % tag, F)

    for m in MILESTONES:
        expected = adj.get(m, 0)
        add("cumulative billing for %s equals late-credit-adjusted amount if accepted, else zero" % m,
            _total(billed[m]) == z3.IntVal(expected))
    add("cumulative holdback billing equals holdback if Final Acceptance, else zero",
        _total(billed_hb) == z3.IntVal(HOLDBACK if final is not None else 0))

    # ---- recognition ----
    by_id = {}
    for r in lines:
        if isinstance(r.get("id"), str):
            by_id.setdefault(r.get("id"), r)

    reversed_targets = {}
    for r in lines:
        s = as_dict(r.get("source"))
        if s.get("type") == "reversal":
            t = s.get("reverses")
            if isinstance(t, str):
                reversed_targets[t] = reversed_targets.get(t, 0) + 1

    def bucket_of(r, depth=0):
        s = as_dict(r.get("source"))
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in MILESTONES:
            return ("M", s.get("milestone"))
        if t == "holdback":
            return ("H", None)
        if t == "reversal" and depth < 5:
            tgt = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if tgt is not None and tgt is not r:
                return bucket_of(tgt, depth + 1)
        return ("X", None)

    rec = {m: [] for m in MILESTONES}
    rec_hb = []
    rec_all = []
    for r in lines:
        rid = str(r.get("id"))
        amt = r.get("amount")
        pm = _month(r.get("period"))
        if not _is_int(amt):
            add("recognition %s amount is an integer" % rid, F)
            continue
        if pm is None or pm > as_of_m:
            add("recognition %s period valid and not after as_of month" % rid, F)
            continue
        rec_all.append(amt)
        s = as_dict(r.get("source"))
        t = s.get("type")
        is_reversed = reversed_targets.get(rid, 0) > 0
        if t == "milestone":
            m = s.get("milestone")
            if m not in MILESTONES:
                add("recognition %s references a contract milestone" % rid,
                    z3.BoolVal(is_reversed))
                continue
            rec[m].append(amt)
            ok = amt > 0 and m in acc and pm >= _mi(acc[m])
            add("recognition %s for %s positive and not before acceptance month" % (rid, m),
                z3.BoolVal(ok or is_reversed))
        elif t == "holdback":
            rec_hb.append(amt)
            ok = amt > 0 and final is not None and pm >= _mi(final)
            add("recognition %s holdback positive and not before Final Acceptance month" % rid,
                z3.BoolVal(ok or is_reversed))
        elif t == "reversal":
            tid = s.get("reverses")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            ok = (tgt is not None and tgt is not r
                  and as_dict(tgt.get("source")).get("type") != "reversal"
                  and _is_int(tgt.get("amount")) and amt == -tgt.get("amount") and amt < 0
                  and reversed_targets.get(tid, 0) == 1
                  and _month(tgt.get("period")) is not None
                  and pm >= _month(tgt.get("period"))
                  and isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
            add("recognition %s is an explicit, supported, single full reversal of an earlier line" % rid,
                z3.BoolVal(ok))
            b = bucket_of(r)
            if b[0] == "M":
                rec[b[1]].append(amt)
            elif b[0] == "H":
                rec_hb.append(amt)
        else:
            add("recognition %s source type allowed by fixed-fee SOW" % rid, z3.BoolVal(is_reversed))

    for m in MILESTONES:
        expected = adj.get(m, 0)
        add("cumulative revenue for %s equals late-credit-adjusted amount if accepted, else zero" % m,
            _total(rec[m]) == z3.IntVal(expected))
    add("cumulative holdback revenue equals holdback if Final Acceptance, else zero",
        _total(rec_hb) == z3.IntVal(HOLDBACK if final is not None else 0))
    add("cumulative revenue does not exceed Fixed Fee",
        _total(rec_all) <= z3.IntVal(FIXED_FEE))
    add("cumulative billing does not exceed Fixed Fee",
        _total([a for m in MILESTONES for a in billed[m]] + billed_hb) <= z3.IntVal(FIXED_FEE))

    return {"invariants": inv, "unknown": unknown}
