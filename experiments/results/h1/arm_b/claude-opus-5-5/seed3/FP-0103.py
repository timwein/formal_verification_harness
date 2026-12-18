import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Billing System Replacement, Quorum Peak Technologies,
# Inc. for Tidewater Plains Credit Union. SOW (Fixed Fee) dated 2026-03-13.
# All money is in integer cents.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = "2026-03-13"
TERM_START = "2026-03-30"
TERM_END = "2026-11-20"

BASE_MILESTONES = {
    "M1": 5650000,    # Solution Design Approval            $56,500
    "M2": 11250000,   # Configuration Complete              $112,500
    "M3": 11250000,   # Data Migration Dry Run Complete     $112,500
    "M4": 8450000,    # System Integration Testing Complete $84,500
    "M5": 11250000,   # UAT Sign-off                        $112,500
    "M6": 8490000,    # Hypercare Complete                  $84,900
}
BASE_HOLDBACK = 6260000    # 10% of the fixed fee, $62,600
BASE_FEE = 62600000        # $626,000

# Change Order No. 1: signed 2026-04-30, effective 2026-05-01
CO1_EFFECTIVE = "2026-05-01"
CO1_MILESTONES = {"M1": 3900000, "M3": 13000000, "M7": 10890000}
CO1_HOLDBACK = 7470000     # $62,600 + $12,100
CO1_FEE = 74700000         # $626,000 + $121,000

# Change Order No. 2: signed and effective 2026-06-26
CO2_EFFECTIVE = "2026-06-26"
CO2_MILESTONES = {"M3": 10700000, "M5": 13550000}

# Change Order No. 3 (effective 2026-08-17) changes target dates only.
CO3_EFFECTIVE = "2026-08-17"

ALL_MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]


def _terms(d):
    """Return the milestones, holdback and fee in effect on date d."""
    ms = dict(BASE_MILESTONES)
    hb = BASE_HOLDBACK
    fee = BASE_FEE
    if d >= CO1_EFFECTIVE:
        ms.update(CO1_MILESTONES)
        hb = CO1_HOLDBACK
        fee = CO1_FEE
    if d >= CO2_EFFECTIVE:
        ms.update(CO2_MILESTONES)
    return ms, hb, fee


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(x):
    if not isinstance(x, str):
        return None
    try:
        datetime.date.fromisoformat(x)
    except Exception:
        return None
    if len(x) != 10:
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    def add(name, expr):
        inv.append((name, expr))

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        add("action has a valid as_of date", z3.BoolVal(False))
        return {"invariants": inv, "unknown": unknown}
    as_of_month = as_of[:7]

    # ---------------- acceptances known as of the action date ----------------
    accepted = {}  # milestone -> earliest valid written acceptance date <= as_of
    for ap in _list(history.get("approvals")):
        ap = _dict(ap)
        m = ap.get("milestone")
        d = _date(ap.get("actual_date"))
        if not isinstance(m, str) or d is None or d > as_of:
            continue
        ms_at, _, _ = _terms(d)
        if m not in ms_at:
            continue  # milestone did not exist under the contract on that date
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    expected_ms = {}
    for m, d in accepted.items():
        ms_at, _, _ = _terms(d)
        expected_ms[m] = ms_at[m]

    # Final Acceptance: earliest date on which every milestone then in effect
    # had been accepted.
    final_acceptance = None
    for d in sorted(set(accepted.values())):
        ms_at, _, _ = _terms(d)
        if all(m in accepted and accepted[m] <= d for m in ms_at):
            final_acceptance = d
            break
    holdback_expected = None
    if final_acceptance is not None:
        _, holdback_expected, _ = _terms(final_acceptance)

    # ---------------- ledger and posting ----------------
    post = _dict(action.get("post"))
    old_be = [_dict(e) for e in _list(ledger.get("billing_events"))]
    new_be = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rl = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_rl = [_dict(r) for r in _list(post.get("recognition"))]

    # ---------------- billing events ----------------
    old_be_ids = set()
    for e in old_be:
        if isinstance(e.get("id"), str):
            old_be_ids.add(e.get("id"))
    seen_new_be = set()
    for idx, e in enumerate(new_be):
        eid = e.get("id")
        label = eid if isinstance(eid, str) else "#%d" % idx
        ok_id = isinstance(eid, str) and eid not in old_be_ids and eid not in seen_new_be
        add("billing event %s has a unique id" % label, z3.BoolVal(ok_id))
        if isinstance(eid, str):
            seen_new_be.add(eid)
        ed = _date(e.get("date"))
        add("billing event %s dated within the posting month" % label,
            z3.BoolVal(ed is not None and ed[:7] == as_of_month and ed <= as_of))
        items = e.get("items")
        add("billing event %s has items" % label,
            z3.BoolVal(isinstance(items, list) and len(items) > 0))
        for j, it in enumerate(_list(items)):
            it = _dict(it)
            iname = "billing %s item %d" % (label, j)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if not isinstance(m, str) or m not in accepted:
                    add("%s: milestone %s accepted in writing before billing" % (iname, m),
                        z3.BoolVal(False))
                    continue
                add("%s: milestone %s billed on or after acceptance" % (iname, m),
                    z3.BoolVal(ed is not None and accepted[m] <= ed))
                if amt is None:
                    add("%s: amount is an integer" % iname, z3.BoolVal(False))
                else:
                    add("%s: milestone %s amount" % (iname, m),
                        z3.IntVal(amt) == z3.IntVal(expected_ms[m]))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                if final_acceptance is None:
                    add("%s: holdback billed only after Final Acceptance" % iname,
                        z3.BoolVal(False))
                    continue
                add("%s: holdback billed on or after Final Acceptance" % iname,
                    z3.BoolVal(ed is not None and final_acceptance <= ed))
                if amt is None:
                    add("%s: amount is an integer" % iname, z3.BoolVal(False))
                else:
                    add("%s: holdback amount" % iname,
                        z3.IntVal(amt) == z3.IntVal(holdback_expected))
            else:
                add("%s: billing category/component allowed by contract" % iname,
                    z3.BoolVal(False))

    # cumulative billing per milestone and holdback
    billed_ms = {m: [] for m in ALL_MILESTONES}
    billed_hb = []
    for e in old_be + new_be:
        for it in _list(e.get("items")):
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            if it.get("category") == "Milestone" and it.get("milestone") in billed_ms:
                billed_ms[it.get("milestone")].append(amt)
            elif (it.get("category") == "Miscellaneous Adjustment"
                  and it.get("component") == "holdback_release"):
                billed_hb.append(amt)
    for m in ALL_MILESTONES:
        exp = expected_ms.get(m, 0)
        add("cumulative billing for %s equals amount earned" % m,
            _sum(billed_ms[m]) == z3.IntVal(exp))
    add("cumulative holdback billing equals amount earned",
        _sum(billed_hb) == z3.IntVal(holdback_expected if holdback_expected is not None else 0))

    # ---------------- recognition ----------------
    lines_by_id = {}
    for r in old_rl:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in lines_by_id:
            lines_by_id[rid] = r
    old_rl_ids = set(lines_by_id.keys())

    seen_new_rl = set()
    for idx, r in enumerate(new_rl):
        rid = r.get("id")
        label = rid if isinstance(rid, str) else "#%d" % idx
        ok_id = isinstance(rid, str) and rid not in old_rl_ids and rid not in seen_new_rl
        add("recognition line %s has a unique id" % label, z3.BoolVal(ok_id))
        add("recognition line %s is in the posting month" % label,
            z3.BoolVal(r.get("period") == as_of_month))
        amt = _int(r.get("amount"))
        src = _dict(r.get("source"))
        st = src.get("type")
        if amt is None:
            add("recognition line %s amount is an integer" % label, z3.BoolVal(False))
        elif st == "milestone":
            m = src.get("milestone")
            if not isinstance(m, str) or m not in accepted:
                add("recognition %s: milestone %s accepted before revenue" % (label, m),
                    z3.BoolVal(False))
            else:
                add("recognition %s: milestone %s amount" % (label, m),
                    z3.IntVal(amt) == z3.IntVal(expected_ms[m]))
        elif st == "holdback":
            if final_acceptance is None:
                add("recognition %s: holdback only after Final Acceptance" % label,
                    z3.BoolVal(False))
            else:
                add("recognition %s: holdback amount" % label,
                    z3.IntVal(amt) == z3.IntVal(holdback_expected))
        elif st == "reversal":
            target_id = src.get("reverses")
            reason = src.get("reason")
            target = lines_by_id.get(target_id) if isinstance(target_id, str) else None
            add("recognition %s: reversal references an earlier line" % label,
                z3.BoolVal(target is not None))
            add("recognition %s: reversal has a stated reason" % label,
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
            if target is not None:
                tsrc = _dict(target.get("source"))
                add("recognition %s: reversal does not reverse a reversal" % label,
                    z3.BoolVal(tsrc.get("type") != "reversal"))
                tamt = _int(target.get("amount"))
                if tamt is None:
                    add("recognition %s: reversed line amount is an integer" % label,
                        z3.BoolVal(False))
                else:
                    add("recognition %s: reversal amount negates reversed line" % label,
                        z3.IntVal(amt) == z3.IntVal(-tamt))
        else:
            add("recognition %s: revenue source allowed by contract" % label,
                z3.BoolVal(False))
        if isinstance(rid, str):
            seen_new_rl.add(rid)
            if rid not in lines_by_id:
                lines_by_id[rid] = r

    # each line reversed at most once
    rev_count = {}
    for r in old_rl + new_rl:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal" and isinstance(src.get("reverses"), str):
            rev_count[src.get("reverses")] = rev_count.get(src.get("reverses"), 0) + 1
    for tid, c in sorted(rev_count.items()):
        add("line %s reversed at most once" % tid, z3.IntVal(c) <= z3.IntVal(1))

    # cumulative recognition per milestone and holdback (net of reversals)
    rec_ms = {m: [] for m in ALL_MILESTONES}
    rec_hb = []

    def _bucket(line):
        s = _dict(line.get("source"))
        if s.get("type") == "milestone" and s.get("milestone") in rec_ms:
            return ("ms", s.get("milestone"))
        if s.get("type") == "holdback":
            return ("hb", None)
        return None

    for r in old_rl + new_rl:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            tid = src.get("reverses")
            target = lines_by_id.get(tid) if isinstance(tid, str) else None
            b = _bucket(target) if target is not None else None
        else:
            b = _bucket(r)
        if b is None:
            continue
        if b[0] == "ms":
            rec_ms[b[1]].append(amt)
        else:
            rec_hb.append(amt)
    for m in ALL_MILESTONES:
        exp = expected_ms.get(m, 0)
        add("cumulative revenue for %s equals amount earned" % m,
            _sum(rec_ms[m]) == z3.IntVal(exp))
    add("cumulative holdback revenue equals amount earned",
        _sum(rec_hb) == z3.IntVal(holdback_expected if holdback_expected is not None else 0))

    return {"invariants": inv, "unknown": unknown}
