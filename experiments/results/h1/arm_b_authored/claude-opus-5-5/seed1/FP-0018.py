import z3
import datetime

# ---------------- Contract constants ----------------
AGREEMENT_DATE = datetime.date(2026, 5, 4)
TERM_START = datetime.date(2026, 5, 25)
TERM_END = datetime.date(2026, 10, 16)
CO1_EFFECTIVE = datetime.date(2026, 7, 1)

BASE_MILESTONES = {"M1": 15000000, "M2": 10000000, "M3": 7500000}
CO1_MILESTONES = {"M4": 5400000}
BASE_FIXED_FEE = 32500000
CO1_FEE_INCREASE = 5400000

ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_REC_SOURCES = {"milestone", "reversal"}


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _schedule(as_of):
    sch = dict(BASE_MILESTONES)
    fee = BASE_FIXED_FEE
    if as_of is not None and as_of >= CO1_EFFECTIVE:
        sch.update(CO1_MILESTONES)
        fee += CO1_FEE_INCREASE
    return sch, fee


def _effective_from(m):
    return CO1_EFFECTIVE if m in CO1_MILESTONES else AGREEMENT_DATE


def _sum(vals):
    return z3.Sum([z3.IntVal(v) for v in vals] + [z3.IntVal(0)])


def _check(history, ledger, action):
    inv = []
    unknown = []
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _pd(action.get("as_of"))
    inv.append(("valid as_of date", T if as_of is not None else F))
    if as_of is None:
        return {"invariants": inv, "unknown": unknown}
    as_of_month = as_of.strftime("%Y-%m")

    sched, fee = _schedule(as_of)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    def _lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v] if isinstance(v, list) else []

    old_be = [e for e in _lst(ledger, "billing_events")]
    new_be = [e for e in _lst(post, "billing_events")]
    old_rec = [r for r in _lst(ledger, "recognition")]
    new_rec = [r for r in _lst(post, "recognition")]

    # ---------- accepted milestones ----------
    accepted = {}
    for a in _lst(history, "approvals"):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if d is None or m not in sched:
            continue
        if d > as_of:
            continue
        if d < _effective_from(m) or d > TERM_END:
            continue
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    # ---------- structural checks on posted entries ----------
    ok_struct = True
    for e in new_be + new_rec:
        if not isinstance(e, dict):
            ok_struct = False
    inv.append(("posted entries well-formed", T if ok_struct else F))
    new_be = [e for e in new_be if isinstance(e, dict)]
    new_rec = [r for r in new_rec if isinstance(r, dict)]
    old_be = [e for e in old_be if isinstance(e, dict)]
    old_rec = [r for r in old_rec if isinstance(r, dict)]

    # unique ids
    be_ids = [e.get("id") for e in old_be + new_be]
    rec_ids = [r.get("id") for r in old_rec + new_rec]
    inv.append(("billing event ids unique",
                T if len(be_ids) == len(set(map(str, be_ids))) else F))
    inv.append(("recognition ids unique",
                T if len(rec_ids) == len(set(map(str, rec_ids))) else F))

    # ---------- billing ----------
    all_be = old_be + new_be
    billed = {m: [] for m in sched}
    bad_cat = False
    bad_ms = False
    bad_amt_vals = []
    for e in all_be:
        items = e.get("items")
        if not isinstance(items, list):
            bad_cat = True
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_cat = True
                continue
            if it.get("category") not in ALLOWED_BILLING_CATEGORIES:
                bad_cat = True
                continue
            m = it.get("milestone")
            amt = _int(it.get("amount"))
            if m not in sched or amt is None:
                bad_ms = True
                continue
            billed[m].append(amt)
            bad_amt_vals.append((m, amt))
    inv.append(("only milestone invoice items allowed", T if not bad_cat else F))
    inv.append(("invoiced milestone exists in schedule", T if not bad_ms else F))

    for m, amt in bad_amt_vals:
        inv.append(("invoice amount equals milestone amount %s" % m,
                    z3.IntVal(amt) == z3.IntVal(sched[m])))

    for m in sched:
        expected_count = 1 if m in accepted else 0
        inv.append(("milestone %s invoiced exactly once iff accepted" % m,
                    z3.IntVal(len(billed[m])) == z3.IntVal(expected_count)))

    # posted billing event dates
    for e in new_be:
        d = _pd(e.get("date"))
        if d is None:
            inv.append(("billing event date valid %s" % e.get("id"), F))
            continue
        inv.append(("billing event not after as_of %s" % e.get("id"),
                    z3.IntVal(d.toordinal()) <= z3.IntVal(as_of.toordinal())))
        items = e.get("items") if isinstance(e.get("items"), list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            m = it.get("milestone")
            if m in accepted:
                inv.append(("invoice not before acceptance %s" % m,
                            z3.IntVal(accepted[m].toordinal()) <= z3.IntVal(d.toordinal())))
            elif it.get("category") == "Milestone":
                inv.append(("invoice only for accepted milestone %s" % m, F))

    # ---------- recognition ----------
    all_rec = old_rec + new_rec
    by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, (str, int)) and rid not in by_id:
            by_id[rid] = r

    def _src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    # posted lines: period must be as_of month
    for r in new_rec:
        inv.append(("recognition period is action month %s" % r.get("id"),
                    T if r.get("period") == as_of_month else F))

    bad_src = False
    net = {m: [] for m in sched}
    reversed_targets = []
    for r in all_rec:
        s = _src(r)
        t = s.get("type")
        amt = _int(r.get("amount"))
        if t not in ALLOWED_REC_SOURCES or amt is None:
            bad_src = True
            continue
        if t == "milestone":
            m = s.get("milestone")
            if m not in sched:
                bad_src = True
                continue
            inv.append(("milestone recognition positive %s" % r.get("id"),
                        z3.IntVal(amt) > z3.IntVal(0)))
            net[m].append(amt)
            if m not in accepted:
                inv.append(("revenue only on acceptance %s" % m, F))
            else:
                per = r.get("period")
                ok = isinstance(per, str) and per >= accepted[m].strftime("%Y-%m")
                inv.append(("revenue not before acceptance month %s" % r.get("id"),
                            T if ok else F))
        else:  # reversal
            tgt_id = s.get("reverses")
            reason = s.get("reason")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, (str, int)) else None
            if tgt is None or tgt is r:
                inv.append(("reversal references existing line %s" % r.get("id"), F))
                continue
            ts = _src(tgt)
            tamt = _int(tgt.get("amount"))
            if ts.get("type") != "milestone" or tamt is None or ts.get("milestone") not in sched:
                inv.append(("reversal targets a milestone line %s" % r.get("id"), F))
                continue
            inv.append(("reversal has reason %s" % r.get("id"),
                        T if isinstance(reason, str) and reason.strip() else F))
            inv.append(("reversal amount negates original %s" % r.get("id"),
                        z3.IntVal(amt) == z3.IntVal(-tamt)))
            reversed_targets.append(str(tgt_id))
            net[ts.get("milestone")].append(amt)
    inv.append(("only milestone recognition sources allowed", T if not bad_src else F))
    inv.append(("each line reversed at most once",
                T if len(reversed_targets) == len(set(reversed_targets)) else F))

    for m in sched:
        expected = sched[m] if m in accepted else 0
        inv.append(("net revenue for %s equals earned amount" % m,
                    _sum(net[m]) == z3.IntVal(expected)))

    total = []
    for m in sched:
        total.extend(net[m])
    inv.append(("cumulative revenue within fixed fee",
                z3.And(_sum(total) <= z3.IntVal(fee), _sum(total) >= z3.IntVal(0))))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input could not be evaluated", z3.BoolVal(False))],
                "unknown": []}
