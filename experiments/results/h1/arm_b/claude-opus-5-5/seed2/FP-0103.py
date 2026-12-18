import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Billing System Replacement
# Provider: Quorum Peak Technologies, Inc.   Client: Tidewater Plains Credit Union
# Money is in integer cents.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 3, 13)
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 11, 20)
CO1_EFFECTIVE = datetime.date(2026, 5, 1)
CO2_EFFECTIVE = datetime.date(2026, 6, 26)
CO3_EFFECTIVE = datetime.date(2026, 8, 17)

# Versions of the terms, each applying from its effective date.
VERSIONS = [
    {   # Original SOW
        "start": AGREEMENT_DATE,
        "fee": 62600000,
        "holdback": 6260000,
        "milestones": {"M1": 5650000, "M2": 11250000, "M3": 11250000,
                       "M4": 8450000, "M5": 11250000, "M6": 8490000},
    },
    {   # Change Order No. 1 (M1, M3 revised; M7 added; fee +121,000; holdback +12,100)
        "start": CO1_EFFECTIVE,
        "fee": 74700000,
        "holdback": 7470000,
        "milestones": {"M1": 3900000, "M2": 11250000, "M3": 13000000,
                       "M4": 8450000, "M5": 11250000, "M6": 8490000,
                       "M7": 10890000},
    },
    {   # Change Order No. 2 (M3, M5 revised)
        "start": CO2_EFFECTIVE,
        "fee": 74700000,
        "holdback": 7470000,
        "milestones": {"M1": 3900000, "M2": 11250000, "M3": 10700000,
                       "M4": 8450000, "M5": 13550000, "M6": 8490000,
                       "M7": 10890000},
    },
    {   # Change Order No. 3 (target dates only; amounts unchanged)
        "start": CO3_EFFECTIVE,
        "fee": 74700000,
        "holdback": 7470000,
        "milestones": {"M1": 3900000, "M2": 11250000, "M3": 10700000,
                       "M4": 8450000, "M5": 13550000, "M6": 8490000,
                       "M7": 10890000},
    },
]
ALL_MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
HOLDBACK_COMPONENT = "holdback_release"


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _iv(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _terms_at(d):
    if d is None or d < AGREEMENT_DATE:
        return None
    cur = None
    for v in VERSIONS:
        if v["start"] <= d:
            cur = v
    return cur


def _list(x):
    return x if isinstance(x, list) else []


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_month = as_of.strftime("%Y-%m")
    month_start = as_of.replace(day=1)

    # ---------------- earned facts as of as_of ----------------
    first = {}
    for a in _list(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        d = _pd(a.get("actual_date"))
        m = a.get("milestone")
        if d is None or d > as_of:
            continue
        t = _terms_at(d)
        if t is None or m not in t["milestones"]:
            continue
        if m not in first or d < first[m]:
            first[m] = d
    expected = {}
    for m in ALL_MILESTONES:
        if m in first:
            expected[m] = _terms_at(first[m])["milestones"][m]
        else:
            expected[m] = 0

    # Final Acceptance: every milestone in effect on that date accepted.
    cands = set(first.values())
    for v in VERSIONS:
        if v["start"] <= as_of:
            cands.add(v["start"])
    fa = None
    for d in sorted(cands):
        t = _terms_at(d)
        if t is None:
            continue
        if all(m in first and first[m] <= d for m in t["milestones"]):
            fa = d
            break
    H = _terms_at(fa)["holdback"] if fa else 0
    if fa is not None and fa < CO1_EFFECTIVE and as_of >= CO1_EFFECTIVE:
        unknown.append("Final Acceptance occurred before Change Order 1 added M7 and "
                       "increased the holdback; treatment of the holdback needs a decision")

    terms_now = _terms_at(as_of)
    fee_now = terms_now["fee"] if terms_now else 0

    # ---------------- gather ledger + post ----------------
    old_be = _list(ledger.get("billing_events"))
    new_be = _list(post.get("billing_events"))
    old_rl = _list(ledger.get("recognition"))
    new_rl = _list(post.get("recognition"))

    structure_ok = True
    # ids unique
    be_ids = [e.get("id") for e in old_be + new_be if isinstance(e, dict)]
    rl_ids = [r.get("id") for r in old_rl + new_rl if isinstance(r, dict)]
    ids_ok = (len(be_ids) == len(set(map(str, be_ids))) and
              len(rl_ids) == len(set(map(str, rl_ids))) and
              all(i is not None for i in be_ids + rl_ids))
    inv.append(("unique billing event and recognition line ids", z3.BoolVal(ids_ok)))

    # ---------------- billing ----------------
    billed = {m: [] for m in ALL_MILESTONES}
    billed_hb = []
    billed_total = []
    for idx, e in enumerate(old_be + new_be):
        is_new = idx >= len(old_be)
        if not isinstance(e, dict):
            if is_new:
                structure_ok = False
            continue
        ed = _pd(e.get("date"))
        if is_new:
            ok = ed is not None and month_start <= ed <= as_of
            inv.append(("billing event %s dated in posting month" % e.get("id"),
                        z3.BoolVal(ok)))
        items = e.get("items")
        if not isinstance(items, list) or (is_new and len(items) == 0):
            if is_new:
                structure_ok = False
            continue
        for it in items:
            if not isinstance(it, dict):
                if is_new:
                    structure_ok = False
                continue
            amt = _iv(it.get("amount"))
            cat = it.get("category")
            if amt is None:
                if is_new:
                    structure_ok = False
                continue
            billed_total.append(amt)
            if cat == "Milestone" and it.get("milestone") in ALL_MILESTONES:
                m = it.get("milestone")
                billed[m].append(amt)
                if is_new:
                    acc = first.get(m)
                    ok_time = acc is not None and ed is not None and acc <= ed
                    inv.append(("%s billed only after written acceptance (%s)" % (m, e.get("id")),
                                z3.Or(z3.BoolVal(ok_time), z3.IntVal(amt) < 0)))
                    inv.append(("%s billed amount matches contract (%s)" % (m, e.get("id")),
                                z3.Or(z3.IntVal(amt) == z3.IntVal(expected[m]),
                                      z3.IntVal(amt) < 0)))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == HOLDBACK_COMPONENT:
                billed_hb.append(amt)
                if is_new:
                    ok_time = fa is not None and ed is not None and fa <= ed
                    inv.append(("holdback billed only after Final Acceptance (%s)" % e.get("id"),
                                z3.Or(z3.BoolVal(ok_time), z3.IntVal(amt) < 0)))
                    inv.append(("holdback billed amount matches contract (%s)" % e.get("id"),
                                z3.Or(z3.IntVal(amt) == z3.IntVal(H), z3.IntVal(amt) < 0)))
            else:
                if is_new:
                    inv.append(("billing item category allowed by contract (%s: %s/%s)"
                                % (e.get("id"), cat, it.get("component") or it.get("milestone")),
                                F))

    # ---------------- recognition ----------------
    lines = {}
    for r in old_rl + new_rl:
        if isinstance(r, dict) and r.get("id") is not None:
            lines.setdefault(str(r.get("id")), r)

    def key_of(r, depth=0):
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        if t == "milestone" and src.get("milestone") in ALL_MILESTONES:
            return ("ms", src.get("milestone"))
        if t == "holdback":
            return ("hb", None)
        return ("other", t)

    rec = {m: [] for m in ALL_MILESTONES}
    rec_hb = []
    rec_total = []
    reversed_sum = {}
    for idx, r in enumerate(old_rl + new_rl):
        is_new = idx >= len(old_rl)
        if not isinstance(r, dict):
            if is_new:
                structure_ok = False
            continue
        amt = _iv(r.get("amount"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        rid = r.get("id")
        if amt is None:
            if is_new:
                structure_ok = False
            continue
        if is_new:
            inv.append(("recognition %s in posting period %s" % (rid, as_of_month),
                        z3.BoolVal(r.get("period") == as_of_month)))
        if st == "reversal":
            tgt = lines.get(str(src.get("reverses")))
            tgt_ok = (tgt is not None and isinstance(tgt.get("source"), dict)
                      and tgt["source"].get("type") != "reversal"
                      and _iv(tgt.get("amount")) is not None
                      and str(tgt.get("id")) != str(rid))
            if is_new:
                inv.append(("reversal %s references an existing line and is negative" % rid,
                            z3.And(z3.BoolVal(tgt_ok), z3.IntVal(amt) < 0)))
            if not tgt_ok:
                rec_total.append(amt)
                continue
            tk = str(tgt.get("id"))
            reversed_sum.setdefault(tk, []).append(amt)
            k = key_of(tgt)
            rec_total.append(amt)
            if k[0] == "ms":
                rec[k[1]].append(amt)
            elif k[0] == "hb":
                rec_hb.append(amt)
            continue
        rec_total.append(amt)
        if st == "milestone" and src.get("milestone") in ALL_MILESTONES:
            m = src.get("milestone")
            rec[m].append(amt)
            if is_new:
                inv.append(("%s recognised only after acceptance, at contract amount (%s)" % (m, rid),
                            z3.And(z3.BoolVal(m in first),
                                   z3.IntVal(amt) == z3.IntVal(expected[m]))))
        elif st == "holdback":
            rec_hb.append(amt)
            if is_new:
                inv.append(("holdback recognised only on Final Acceptance, at contract amount (%s)" % rid,
                            z3.And(z3.BoolVal(fa is not None),
                                   z3.IntVal(amt) == z3.IntVal(H))))
        else:
            if is_new:
                inv.append(("recognition source type allowed by contract (%s: %s)" % (rid, st), F))

    for tk, amts in reversed_sum.items():
        tamt = _iv(lines[tk].get("amount")) or 0
        inv.append(("reversals of %s do not exceed the original line" % tk,
                    z3.And(z3.IntVal(tamt) > 0, _sum(amts) + z3.IntVal(tamt) >= 0)))

    inv.append(("posting records well formed", z3.BoolVal(structure_ok)))

    # ---------------- cumulative completeness and no duplicates ----------------
    for m in ALL_MILESTONES:
        inv.append(("%s cumulative billing equals amount earned to date" % m,
                    _sum(billed[m]) == z3.IntVal(expected[m])))
        inv.append(("%s cumulative revenue equals amount earned to date" % m,
                    _sum(rec[m]) == z3.IntVal(expected[m])))
    inv.append(("holdback cumulative billing equals amount earned to date",
                _sum(billed_hb) == z3.IntVal(H)))
    inv.append(("holdback cumulative revenue equals amount earned to date",
                _sum(rec_hb) == z3.IntVal(H)))
    inv.append(("cumulative revenue within total fixed fee",
                _sum(rec_total) <= z3.IntVal(fee_now)))
    inv.append(("cumulative billing within total fixed fee",
                _sum(billed_total) <= z3.IntVal(fee_now)))

    return {"invariants": inv, "unknown": unknown}
