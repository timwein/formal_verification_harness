import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Data Warehouse Modernization, Statement of Work (Fixed Fee)
# Provider: Meridian Ridge Solutions, LLC; Client: Wexford Hollow University
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 9, 9)
TERM_START = datetime.date(2025, 9, 29)
TERM_END_ORIGINAL = datetime.date(2026, 1, 19)

TOTAL_FIXED_FEE = 61000000  # $610,000

MILESTONES = {
    "M1": 23200000,  # Solution Design Approval, $232,000
    "M2": 17400000,  # System Integration Testing Complete, $174,000
    "M3": 17350000,  # Production Go-Live, $173,500
}
MILESTONE_TARGETS_ORIGINAL = {
    "M1": datetime.date(2025, 10, 22),
    "M2": datetime.date(2025, 11, 28),
    "M3": datetime.date(2025, 12, 29),
}
HOLDBACK_AMOUNT = 3050000  # 5% of the fixed fee, $30,500

# Milestone M2 counts as accepted once it is substantially complete, as
# reasonably determined by Client. That is a judgment clause.
SUBSTANTIAL_COMPLETION_MILESTONES = {"M2"}

# Change Order No. 1, signed and effective December 5, 2025. Target dates and
# the Term change. The fee and the amounts are unchanged, so billing is unaffected.
CO1_EFFECTIVE = datetime.date(2025, 12, 5)
CO1_M3_TARGET = datetime.date(2026, 1, 30)
CO1_TERM_END = datetime.date(2026, 3, 5)

ALLOWED_REC_SOURCES = {"milestone", "holdback", "reversal"}


def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _period(p):
    try:
        if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
            return None
        y, m = int(p[:4]), int(p[5:])
        if not (1 <= m <= 12):
            return None
        return (y, m)
    except Exception:
        return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _all(conds):
    if not conds:
        return z3.BoolVal(True)
    return z3.And(conds)


def check(history: dict, ledger: dict, action: dict) -> dict:
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    invariants = []
    unknown = []

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_month = (as_of.year, as_of.month)

    # ---------------- acceptance facts, using only facts dated on or before as_of
    acc = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d

    pending_judgment = {}
    for m in SUBSTANTIAL_COMPLETION_MILESTONES:
        judgments = set()
        for c in _list(history.get("claims")):
            c = _dict(c)
            cd = _d(c.get("claimed_date"))
            if c.get("milestone") == m and cd is not None and cd <= as_of:
                judgments.add(c.get("judgment"))
        decided = set()
        for dt in _list(history.get("determinations")):
            dt = _dict(dt)
            j = dt.get("judgment")
            dd = _d(dt.get("date"))
            if j in judgments and dd is not None and dd <= as_of:
                decided.add(j)
                if dt.get("granted") is True:
                    if m not in acc or dd < acc[m]:
                        acc[m] = dd
        pend = judgments - decided
        if pend and m not in acc:
            pending_judgment[m] = pend

    for m, js in pending_judgment.items():
        unknown.append(
            "Substantial completion of %s claimed (judgment %s) but no client "
            "determination recorded by %s" % (m, ", ".join(sorted(str(j) for j in js)), as_of.isoformat()))

    final_acceptance = None
    if all(m in acc for m in MILESTONES):
        final_acceptance = max(acc[m] for m in MILESTONES)

    # ---------------- gather entries
    old_be = [_dict(e) for e in _list(_dict(ledger).get("billing_events"))]
    new_be = [_dict(e) for e in _list(post.get("billing_events"))]
    old_rec = [_dict(r) for r in _list(_dict(ledger).get("recognition"))]
    new_rec = [_dict(r) for r in _list(post.get("recognition"))]
    all_be = old_be + new_be
    all_rec = old_rec + new_rec

    # ---------------- billing
    allowed_items = []
    ms_bill_amt = []
    hb_bill_amt = []
    ms_bill_timing = []
    hb_bill_timing = []
    ms_bill_count = {m: 0 for m in MILESTONES}
    hb_bill_count = 0
    billed_amounts = []

    for e in all_be:
        ed = _d(e.get("date"))
        for it in _list(e.get("items")):
            it = _dict(it)
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if amt is not None:
                billed_amounts.append(amt)
            else:
                allowed_items.append(F)
            if cat == "Milestone" and it.get("milestone") in MILESTONES:
                m = it.get("milestone")
                ms_bill_count[m] += 1
                allowed_items.append(T)
                ms_bill_amt.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]) if amt is not None else F)
                if ed is None or m not in acc:
                    ms_bill_timing.append(F)
                else:
                    ms_bill_timing.append(z3.BoolVal(acc[m] <= ed))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_bill_count += 1
                allowed_items.append(T)
                hb_bill_amt.append(z3.IntVal(amt) == z3.IntVal(HOLDBACK_AMOUNT) if amt is not None else F)
                if ed is None or final_acceptance is None:
                    hb_bill_timing.append(F)
                else:
                    hb_bill_timing.append(z3.BoolVal(final_acceptance <= ed))
            else:
                allowed_items.append(F)

    invariants.append(("only milestone and holdback billing items allowed", _all(allowed_items)))
    invariants.append(("milestone billed at contract amount", _all(ms_bill_amt)))
    invariants.append(("holdback billed at 5% of fee ($30,500)", _all(hb_bill_amt)))
    invariants.append(("milestone billed only on or after written acceptance", _all(ms_bill_timing)))
    invariants.append(("holdback billed only on or after final acceptance", _all(hb_bill_timing)))
    invariants.append(("no duplicate milestone billing",
                       _all([z3.IntVal(ms_bill_count[m]) <= 1 for m in MILESTONES])))
    invariants.append(("no duplicate holdback billing", z3.IntVal(hb_bill_count) <= 1))
    invariants.append(("accepted milestones are billed",
                       _all([z3.IntVal(ms_bill_count[m]) == 1 for m in MILESTONES if m in acc])))
    invariants.append(("holdback billed once final acceptance occurs",
                       z3.IntVal(hb_bill_count) == 1 if final_acceptance is not None else T))
    invariants.append(("total billed within fixed fee", _sum(billed_amounts) <= z3.IntVal(TOTAL_FIXED_FEE)))

    nb_dates = []
    for e in new_be:
        ed = _d(e.get("date"))
        nb_dates.append(z3.BoolVal(ed is not None and ed <= as_of and (ed.year, ed.month) == as_of_month))
    invariants.append(("new billing events dated in the action month", _all(nb_dates)))

    be_ids = [e.get("id") for e in all_be]
    invariants.append(("billing event ids unique",
                       z3.BoolVal(all(isinstance(x, str) for x in be_ids) and len(set(be_ids)) == len(be_ids))))

    # ---------------- recognition
    rec_ids = [r.get("id") for r in all_rec]
    invariants.append(("recognition ids unique",
                       z3.BoolVal(all(isinstance(x, str) for x in rec_ids) and len(set(rec_ids)) == len(rec_ids))))
    by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    allowed_src = []
    new_periods = []
    ms_rec_amt = []
    hb_rec_amt = []
    ms_rec_timing = []
    hb_rec_timing = []
    rev_valid = []
    net_ms = {m: [] for m in MILESTONES}
    net_hb = []
    all_rec_amts = []
    reversed_targets = []

    def target_key(line):
        src = _dict(line.get("source"))
        t = src.get("type")
        if t == "milestone" and src.get("milestone") in MILESTONES:
            return ("ms", src.get("milestone"))
        if t == "holdback":
            return ("hb", None)
        return None

    for r in new_rec:
        p = _period(r.get("period"))
        new_periods.append(z3.BoolVal(p == as_of_month))

    for r in all_rec:
        src = _dict(r.get("source"))
        t = src.get("type")
        amt = _i(r.get("amount"))
        p = _period(r.get("period"))
        if amt is None:
            allowed_src.append(F)
            continue
        all_rec_amts.append(amt)
        if t not in ALLOWED_REC_SOURCES:
            allowed_src.append(F)
            continue
        if t == "milestone":
            m = src.get("milestone")
            if m not in MILESTONES:
                allowed_src.append(F)
                continue
            allowed_src.append(T)
            net_ms[m].append(amt)
            ms_rec_amt.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
            if p is None or m not in acc:
                ms_rec_timing.append(F)
            else:
                ms_rec_timing.append(z3.BoolVal(p >= (acc[m].year, acc[m].month)))
        elif t == "holdback":
            allowed_src.append(T)
            net_hb.append(amt)
            hb_rec_amt.append(z3.IntVal(amt) == z3.IntVal(HOLDBACK_AMOUNT))
            if p is None or final_acceptance is None:
                hb_rec_timing.append(F)
            else:
                hb_rec_timing.append(z3.BoolVal(p >= (final_acceptance.year, final_acceptance.month)))
        else:  # reversal
            allowed_src.append(T)
            tid = src.get("reverses")
            reason = src.get("reason")
            orig = by_id.get(tid) if isinstance(tid, str) else None
            if orig is None or orig is r:
                rev_valid.append(F)
                continue
            key = target_key(orig)
            oamt = _i(orig.get("amount"))
            if key is None or oamt is None or p is None:
                rev_valid.append(F)
                continue
            op = _period(orig.get("period"))
            reversed_targets.append(tid)
            rev_valid.append(z3.And(
                z3.IntVal(amt) == z3.IntVal(-oamt),
                z3.IntVal(amt) < 0,
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""),
                z3.BoolVal(op is not None and p >= op)))
            if key[0] == "ms":
                net_ms[key[1]].append(amt)
            else:
                net_hb.append(amt)

    rev_valid.append(z3.BoolVal(len(set(reversed_targets)) == len(reversed_targets)))

    invariants.append(("only milestone, holdback and reversal recognition allowed", _all(allowed_src)))
    invariants.append(("new recognition in the action month", _all(new_periods)))
    invariants.append(("milestone revenue at contract amount", _all(ms_rec_amt)))
    invariants.append(("holdback revenue at $30,500", _all(hb_rec_amt)))
    invariants.append(("milestone revenue not before acceptance", _all(ms_rec_timing)))
    invariants.append(("holdback revenue not before final acceptance", _all(hb_rec_timing)))
    invariants.append(("reversals explicit, matching and not repeated", _all(rev_valid)))
    for m in MILESTONES:
        expected = MILESTONES[m] if m in acc else 0
        invariants.append(("net revenue for %s equals earned amount" % m,
                           _sum(net_ms[m]) == z3.IntVal(expected)))
    invariants.append(("net holdback revenue equals earned amount",
                       _sum(net_hb) == z3.IntVal(HOLDBACK_AMOUNT if final_acceptance is not None else 0)))
    invariants.append(("cumulative revenue within fixed fee",
                       _sum(all_rec_amts) <= z3.IntVal(TOTAL_FIXED_FEE)))

    return {"invariants": invariants, "unknown": unknown}
