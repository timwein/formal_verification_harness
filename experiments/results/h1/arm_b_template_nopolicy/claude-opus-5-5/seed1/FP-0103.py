import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Billing System Replacement
# Provider: Quorum Peak Technologies, Inc.  Client: Tidewater Plains Credit Union
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 3, 13)
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 11, 20)

CO1_EFFECTIVE = datetime.date(2026, 5, 1)    # M1/M3 revised, M7 added, fee +121,000, holdback +12,100
CO2_EFFECTIVE = datetime.date(2026, 6, 26)   # M3 -> 107,000, M5 -> 135,500
CO3_EFFECTIVE = datetime.date(2026, 8, 17)   # target dates only (no billing/revenue effect)

TOTAL_FEE_ORIGINAL = 62600000
TOTAL_FEE_CO1 = 74700000
HOLDBACK_ORIGINAL = 6260000
HOLDBACK_CO1 = 7470000

ORIGINAL_MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6"]
ALL_MILESTONES = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]

HOLDBACK_KEY = "__HOLDBACK__"


def milestone_exists(m, d):
    """Whether milestone m is part of the contract on date d."""
    if m in ORIGINAL_MILESTONES:
        return True
    if m == "M7":
        return d >= CO1_EFFECTIVE
    return False


def milestone_amount(m, d):
    """Milestone amount (cents) under the terms in effect on acceptance date d."""
    if m == "M1":
        return 5650000 if d < CO1_EFFECTIVE else 3900000
    if m == "M2":
        return 11250000
    if m == "M3":
        if d < CO1_EFFECTIVE:
            return 11250000
        if d < CO2_EFFECTIVE:
            return 13000000
        return 10700000
    if m == "M4":
        return 8450000
    if m == "M5":
        return 11250000 if d < CO2_EFFECTIVE else 13550000
    if m == "M6":
        return 8490000
    if m == "M7":
        return 10890000 if d >= CO1_EFFECTIVE else None
    return None


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if not (1 <= m <= 12):
        return None
    return (y, m)


def _di(d):
    return d.year * 10000 + d.month * 100 + d.day


def _pi(p):
    return p[0] * 100 + p[1]


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _all(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


T = z3.BoolVal(True)
F = z3.BoolVal(False)


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    inv = []
    unknown = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_i = _di(as_of)
    as_of_p = (as_of.year, as_of.month)
    as_of_pi = _pi(as_of_p)

    post = _dict(action.get("post"))
    old_be = [e for e in _list(ledger.get("billing_events"))]
    old_rl = [r for r in _list(ledger.get("recognition"))]
    new_be = [e for e in _list(post.get("billing_events"))]
    new_rl = [r for r in _list(post.get("recognition"))]
    all_be = old_be + new_be
    all_rl = old_rl + new_rl

    # ---------------- approvals known as of as_of ----------------
    approved = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if d is None or not isinstance(m, str) or d > as_of:
            continue
        if not milestone_exists(m, d):
            continue
        if m not in approved or d < approved[m]:
            approved[m] = d

    # Final Acceptance: every milestone in the contract has been accepted
    final_date = None
    holdback_amt = None
    if all(m in approved for m in ORIGINAL_MILESTONES):
        fd = max(approved[m] for m in ORIGINAL_MILESTONES)
        if fd < CO1_EFFECTIVE:
            final_date = fd
            holdback_amt = HOLDBACK_ORIGINAL
        elif "M7" in approved:
            final_date = max(fd, approved["M7"])
            holdback_amt = HOLDBACK_CO1

    # ---------------- well-formedness ----------------
    be_ok = all(isinstance(e, dict) for e in all_be)
    rl_ok = all(isinstance(r, dict) for r in all_rl)
    inv.append(("well-formed records", z3.BoolVal(be_ok and rl_ok)))
    all_be = [e for e in all_be if isinstance(e, dict)]
    all_rl = [r for r in all_rl if isinstance(r, dict)]
    new_be = [e for e in new_be if isinstance(e, dict)]
    new_rl = [r for r in new_rl if isinstance(r, dict)]

    # unique ids
    be_ids = [e.get("id") for e in all_be]
    rl_ids = [r.get("id") for r in all_rl]
    uniq = (len(set(map(repr, be_ids))) == len(be_ids)
            and len(set(map(repr, rl_ids))) == len(rl_ids)
            and all(isinstance(i, str) and i for i in be_ids + rl_ids))
    inv.append(("unique posting ids", z3.BoolVal(uniq)))

    # ---------------- new postings dated in the as_of month ----------------
    conds = []
    for e in new_be:
        d = _date(e.get("date"))
        if d is None:
            conds.append(F)
        else:
            conds.append(z3.And(z3.IntVal(_di(d)) <= z3.IntVal(as_of_i),
                                z3.IntVal(_pi((d.year, d.month))) == z3.IntVal(as_of_pi)))
    for r in new_rl:
        p = _period(r.get("period"))
        conds.append(F if p is None else z3.IntVal(_pi(p)) == z3.IntVal(as_of_pi))
    inv.append(("new postings dated in the as_of month", _all(conds)))

    # ---------------- billing items ----------------
    type_conds = []
    ms_amt_conds = []
    ms_after_accept = []
    hb_amt_conds = []
    hb_after_final = []
    ms_bill_count = {}
    hb_bill_count = 0
    bill_total = []
    for e in all_be:
        ed = _date(e.get("date"))
        items = e.get("items")
        if not isinstance(items, list):
            type_conds.append(F)
            continue
        for it in items:
            if not isinstance(it, dict):
                type_conds.append(F)
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is not None:
                bill_total.append(amt)
            if cat == "Milestone":
                m = it.get("milestone")
                if not isinstance(m, str) or m not in ALL_MILESTONES:
                    type_conds.append(F)
                    continue
                type_conds.append(T)
                ms_bill_count[m] = ms_bill_count.get(m, 0) + 1
                ad = approved.get(m)
                if ad is None or ed is None:
                    ms_after_accept.append(F)
                    ms_amt_conds.append(F if amt is None or ad is None else T)
                    continue
                ms_after_accept.append(z3.IntVal(_di(ad)) <= z3.IntVal(_di(ed)))
                exp = milestone_amount(m, ad)
                if amt is None or exp is None:
                    ms_amt_conds.append(F)
                else:
                    ms_amt_conds.append(z3.IntVal(amt) == z3.IntVal(exp))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                type_conds.append(T)
                hb_bill_count += 1
                if final_date is None or ed is None:
                    hb_after_final.append(F)
                else:
                    hb_after_final.append(z3.IntVal(_di(final_date)) <= z3.IntVal(_di(ed)))
                if amt is None or holdback_amt is None:
                    hb_amt_conds.append(F)
                else:
                    hb_amt_conds.append(z3.IntVal(amt) == z3.IntVal(holdback_amt))
            else:
                type_conds.append(F)
    inv.append(("only milestone and holdback billing allowed", _all(type_conds)))
    inv.append(("milestone billed at contract amount in effect at acceptance", _all(ms_amt_conds)))
    inv.append(("milestone billed only after written acceptance", _all(ms_after_accept)))
    inv.append(("milestone billed at most once",
                _all([z3.IntVal(c) <= z3.IntVal(1) for c in ms_bill_count.values()])))
    inv.append(("holdback billed at contract amount", _all(hb_amt_conds)))
    inv.append(("holdback billed only after final acceptance", _all(hb_after_final)))
    inv.append(("holdback billed at most once", z3.IntVal(hb_bill_count) <= z3.IntVal(1)))

    # ---------------- recognition lines ----------------
    by_id = {}
    for r in all_rl:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    src_conds = []
    rec_amt_conds = []
    rec_timing = []
    rev_conds = []
    rev_count = {}
    net = {k: [] for k in ALL_MILESTONES + [HOLDBACK_KEY]}

    def key_of(line):
        s = _dict(line.get("source"))
        t = s.get("type")
        if t == "milestone":
            m = s.get("milestone")
            return m if m in ALL_MILESTONES else None
        if t == "holdback":
            return HOLDBACK_KEY
        return None

    for r in all_rl:
        s = _dict(r.get("source"))
        t = s.get("type")
        amt = _int(r.get("amount"))
        p = _period(r.get("period"))
        if p is not None:
            rec_timing.append(z3.IntVal(_pi(p)) <= z3.IntVal(as_of_pi))
        else:
            rec_timing.append(F)
        if t == "milestone":
            m = s.get("milestone")
            if m not in ALL_MILESTONES:
                src_conds.append(F)
                continue
            src_conds.append(T)
            ad = approved.get(m)
            if ad is None or p is None:
                rec_timing.append(F)
            else:
                rec_timing.append(z3.IntVal(_pi((ad.year, ad.month))) <= z3.IntVal(_pi(p)))
            exp = milestone_amount(m, ad) if ad is not None else None
            if amt is None or exp is None:
                rec_amt_conds.append(F)
            else:
                rec_amt_conds.append(z3.IntVal(amt) == z3.IntVal(exp))
            if amt is not None:
                net[m].append(amt)
        elif t == "holdback":
            src_conds.append(T)
            if final_date is None or p is None:
                rec_timing.append(F)
            else:
                rec_timing.append(z3.IntVal(_pi((final_date.year, final_date.month))) <= z3.IntVal(_pi(p)))
            if amt is None or holdback_amt is None:
                rec_amt_conds.append(F)
            else:
                rec_amt_conds.append(z3.IntVal(amt) == z3.IntVal(holdback_amt))
            if amt is not None:
                net[HOLDBACK_KEY].append(amt)
        elif t == "reversal":
            src_conds.append(T)
            target_id = s.get("reverses")
            reason = s.get("reason")
            target = by_id.get(target_id) if isinstance(target_id, str) else None
            if target is None or target is r:
                rev_conds.append(F)
                continue
            tt = _dict(target.get("source")).get("type")
            tamt = _int(target.get("amount"))
            if tt == "reversal" or tamt is None or amt is None:
                rev_conds.append(F)
                continue
            rev_count[target_id] = rev_count.get(target_id, 0) + 1
            rev_conds.append(z3.And(z3.IntVal(amt) == z3.IntVal(-tamt),
                                    z3.IntVal(amt) < z3.IntVal(0),
                                    z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            k = key_of(target)
            if k is not None:
                net[k].append(amt)
        else:
            src_conds.append(F)

    for tid, c in rev_count.items():
        rev_conds.append(z3.IntVal(c) <= z3.IntVal(1))

    inv.append(("only milestone, holdback and reversal revenue allowed", _all(src_conds)))
    inv.append(("revenue recognised at contract amount", _all(rec_amt_conds)))
    inv.append(("revenue recognised only on or after acceptance", _all(rec_timing)))
    inv.append(("reversals are explicit, exact and single", _all(rev_conds)))

    # completeness & no duplicates: net revenue per obligation equals entitlement as of as_of
    comp = []
    for m in ALL_MILESTONES:
        ad = approved.get(m)
        exp = milestone_amount(m, ad) if ad is not None else 0
        if exp is None:
            exp = 0
        total = z3.Sum([z3.IntVal(a) for a in net[m]]) if net[m] else z3.IntVal(0)
        comp.append(total == z3.IntVal(exp))
    hb_exp = holdback_amt if holdback_amt is not None else 0
    hb_total = z3.Sum([z3.IntVal(a) for a in net[HOLDBACK_KEY]]) if net[HOLDBACK_KEY] else z3.IntVal(0)
    comp.append(hb_total == z3.IntVal(hb_exp))
    inv.append(("cumulative revenue equals accepted entitlement (no omission or duplicate)", _all(comp)))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
