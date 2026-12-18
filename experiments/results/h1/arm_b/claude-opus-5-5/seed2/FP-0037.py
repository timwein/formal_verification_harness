import z3
import datetime

# Contract constants: SOW (Fixed Fee), Meridian Ridge Solutions, LLC / Wexford Hollow University
AGREEMENT_DATE = "2025-09-09"
TERM_START = "2025-09-29"
TERM_END_ORIGINAL = "2026-01-19"
CO1_EFFECTIVE = "2025-12-05"
TERM_END_CO1 = "2026-03-05"          # Term extension by CO1. Recorded but not used as a posting limit.
TOTAL_FIXED_FEE = 61000000           # $610,000
MILESTONES = {"M1": 23200000, "M2": 17400000, "M3": 17350000}
HOLDBACK = 3050000                   # 5% of the fixed fee, earned on Final Acceptance
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"   # Judgment clause: Client determines substantial completion
ALLOWED_MISC_COMPONENTS = {"holdback_release"}


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    asof = _date(action.get("as_of"))
    inv.append(("as_of date is valid", z3.BoolVal(asof is not None)))
    if asof is None:
        asof = datetime.date(1900, 1, 1)
    asof_month = _month(asof)

    # ---------- facts known on or before as_of ----------
    acc = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= asof:
            if m not in acc or d < acc[m]:
                acc[m] = d

    # M2 substantial completion: only a recorded Client determination counts; a claim does not.
    sc_judgments = set()
    for c in _list(history.get("claims")):
        c = _dict(c)
        d = _date(c.get("claimed_date"))
        if c.get("milestone") == SUBSTANTIAL_COMPLETION_MILESTONE and d is not None and d <= asof:
            j = c.get("judgment")
            if isinstance(j, str):
                sc_judgments.add(j)
    decided = set()
    for det in _list(history.get("determinations")):
        det = _dict(det)
        j = det.get("judgment")
        d = _date(det.get("date"))
        if j in sc_judgments and d is not None and d <= asof:
            decided.add(j)
            if det.get("granted") is True:
                m = SUBSTANTIAL_COMPLETION_MILESTONE
                if m not in acc or d < acc[m]:
                    acc[m] = d
    pending_sc = (SUBSTANTIAL_COMPLETION_MILESTONE not in acc) and any(j not in decided for j in sc_judgments)

    final_acc = max(acc.values()) if all(m in acc for m in MILESTONES) else None

    # ---------- ledgers ----------
    led_be = [_dict(b) for b in _list(ledger.get("billing_events"))]
    led_rc = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_be = [_dict(b) for b in _list(post.get("billing_events"))]
    post_rc = [_dict(r) for r in _list(post.get("recognition"))]
    all_be = led_be + post_be
    all_rc = led_rc + post_rc

    # Unique ids
    led_be_ids = [b.get("id") for b in led_be]
    post_be_ids = [b.get("id") for b in post_be]
    ok = all(isinstance(i, str) for i in post_be_ids) and len(set(post_be_ids)) == len(post_be_ids) \
        and not (set(post_be_ids) & set(led_be_ids))
    inv.append(("billing event ids are unique", z3.BoolVal(ok)))
    led_rc_ids = [r.get("id") for r in led_rc]
    post_rc_ids = [r.get("id") for r in post_rc]
    ok = all(isinstance(i, str) for i in post_rc_ids) and len(set(post_rc_ids)) == len(post_rc_ids) \
        and not (set(post_rc_ids) & set(led_rc_ids))
    inv.append(("recognition ids are unique", z3.BoolVal(ok)))

    # Amount well-formedness of posted entries
    amt_ok = True
    for b in post_be:
        for it in _list(b.get("items")):
            if _int(_dict(it).get("amount")) is None:
                amt_ok = False
    for r in post_rc:
        if _int(r.get("amount")) is None:
            amt_ok = False
    inv.append(("posted amounts are integer cents", z3.BoolVal(amt_ok)))

    touches_m2_or_holdback = False

    # ---------- posted billing events ----------
    for b in post_be:
        bid = str(b.get("id"))
        bd = _date(b.get("date"))
        inv.append(("billing event %s dated in posting month" % bid,
                    z3.BoolVal(bd is not None and _month(bd) == asof_month and bd <= asof)))
        items = _list(b.get("items"))
        inv.append(("billing event %s has items" % bid, z3.BoolVal(len(items) > 0)))
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            a = z3.IntVal(amt if amt is not None else -1)
            if cat == "Milestone" and it.get("milestone") in MILESTONES:
                m = it.get("milestone")
                if m == SUBSTANTIAL_COMPLETION_MILESTONE:
                    touches_m2_or_holdback = True
                inv.append(("%s billed at contract amount" % m, a == z3.IntVal(MILESTONES[m])))
                inv.append(("%s billed only after written acceptance" % m,
                            z3.BoolVal(m in acc and bd is not None and bd >= acc[m])))
            elif cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_MISC_COMPONENTS:
                touches_m2_or_holdback = True
                inv.append(("holdback billed at contract amount", a == z3.IntVal(HOLDBACK)))
                inv.append(("holdback billed only after Final Acceptance",
                            z3.BoolVal(final_acc is not None and bd is not None and bd >= final_acc)))
            else:
                inv.append(("billing item category allowed by contract (%s)" % str(cat), z3.BoolVal(False)))

    # ---------- recognition source keys ----------
    by_id = {}
    for r in all_rc:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def key_of(r, depth=0):
        s = _dict(r.get("source"))
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in MILESTONES:
            return ("milestone", s.get("milestone"))
        if t == "holdback":
            return ("holdback",)
        if t == "reversal" and depth < 5:
            tgt = by_id.get(s.get("reverses"))
            if tgt is not None and tgt is not r:
                return key_of(tgt, depth + 1)
        return ("other",)

    # ---------- posted recognition lines ----------
    reversed_counts = {}
    for r in all_rc:
        s = _dict(r.get("source"))
        if s.get("type") == "reversal":
            reversed_counts[s.get("reverses")] = reversed_counts.get(s.get("reverses"), 0) + 1

    for r in post_rc:
        rid = str(r.get("id"))
        s = _dict(r.get("source"))
        t = s.get("type")
        amt = _int(r.get("amount"))
        a = z3.IntVal(amt if amt is not None else -1)
        per = r.get("period")
        inv.append(("recognition %s in posting month" % rid, z3.BoolVal(per == asof_month)))
        if t == "milestone" and s.get("milestone") in MILESTONES:
            m = s.get("milestone")
            if m == SUBSTANTIAL_COMPLETION_MILESTONE:
                touches_m2_or_holdback = True
            inv.append(("%s recognised at contract amount" % m, a == z3.IntVal(MILESTONES[m])))
            inv.append(("%s recognised only after written acceptance" % m,
                        z3.BoolVal(m in acc and isinstance(per, str) and per >= _month(acc[m]))))
        elif t == "holdback":
            touches_m2_or_holdback = True
            inv.append(("holdback recognised at contract amount", a == z3.IntVal(HOLDBACK)))
            inv.append(("holdback recognised only after Final Acceptance",
                        z3.BoolVal(final_acc is not None and isinstance(per, str) and per >= _month(final_acc))))
        elif t == "reversal":
            tid = s.get("reverses")
            tgt = by_id.get(tid)
            valid = (tgt is not None and tgt is not r
                     and _dict(tgt.get("source")).get("type") != "reversal"
                     and _int(tgt.get("amount")) is not None
                     and isinstance(s.get("reason"), str) and s.get("reason").strip() != ""
                     and reversed_counts.get(tid, 0) == 1)
            tamt = _int(tgt.get("amount")) if tgt is not None else None
            inv.append(("reversal %s is explicit and supported" % rid, z3.BoolVal(valid)))
            inv.append(("reversal %s negates the original amount" % rid,
                        a == z3.IntVal(-(tamt if tamt is not None else 0)) if tamt is not None else z3.BoolVal(False)))
            k = key_of(r)
            if k == ("holdback",) or k == ("milestone", SUBSTANTIAL_COMPLETION_MILESTONE):
                touches_m2_or_holdback = True
        else:
            inv.append(("recognition source type allowed by contract (%s)" % str(t), z3.BoolVal(False)))

    # ---------- cumulative positions ----------
    bill_by = {}
    bill_total = []
    for b in all_be:
        for it in _list(b.get("items")):
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is None:
                continue
            bill_total.append(z3.IntVal(amt))
            if it.get("category") == "Milestone" and it.get("milestone") in MILESTONES:
                bill_by.setdefault(("milestone", it.get("milestone")), []).append(z3.IntVal(amt))
            elif it.get("category") == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_MISC_COMPONENTS:
                bill_by.setdefault(("holdback",), []).append(z3.IntVal(amt))
    rec_by = {}
    rec_total = []
    for r in all_rc:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        rec_total.append(z3.IntVal(amt))
        rec_by.setdefault(key_of(r), []).append(z3.IntVal(amt))

    def S(lst):
        return z3.Sum(lst) if lst else z3.IntVal(0)

    for m, v in MILESTONES.items():
        due = v if m in acc else 0
        inv.append(("%s cumulative billing equals amount earned" % m,
                    S(bill_by.get(("milestone", m), [])) == z3.IntVal(due)))
        inv.append(("%s cumulative revenue equals amount earned" % m,
                    S(rec_by.get(("milestone", m), [])) == z3.IntVal(due)))
    hdue = HOLDBACK if final_acc is not None else 0
    inv.append(("holdback cumulative billing equals amount earned",
                S(bill_by.get(("holdback",), [])) == z3.IntVal(hdue)))
    inv.append(("holdback cumulative revenue equals amount earned",
                S(rec_by.get(("holdback",), [])) == z3.IntVal(hdue)))
    inv.append(("no revenue outside contract components", S(rec_by.get(("other",), [])) == z3.IntVal(0)))
    inv.append(("cumulative revenue within fixed fee", S(rec_total) <= z3.IntVal(TOTAL_FIXED_FEE)))
    inv.append(("cumulative billing within fixed fee", S(bill_total) <= z3.IntVal(TOTAL_FIXED_FEE)))
    inv.append(("cumulative revenue not negative", S(rec_total) >= z3.IntVal(0)))

    if pending_sc and touches_m2_or_holdback:
        unknown.append("M2 substantial completion claimed but no Client determination recorded; "
                       "M2 acceptance (and Final Acceptance for the holdback) needs a person's decision")

    return {"invariants": inv, "unknown": unknown}
