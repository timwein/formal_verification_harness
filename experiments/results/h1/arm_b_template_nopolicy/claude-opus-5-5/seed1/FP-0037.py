import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Data Warehouse Modernization (Meridian Ridge / Wexford
# Hollow University). Fixed-fee SOW dated 2025-09-09, plus Change Order No. 1
# effective 2025-12-05.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2025, 9, 9)
TERM_START = datetime.date(2025, 9, 29)
TERM_END_ORIGINAL = datetime.date(2026, 1, 19)
CO1_EFFECTIVE = datetime.date(2025, 12, 5)
TERM_END_CO1 = datetime.date(2026, 3, 5)

TOTAL_FIXED_FEE = 61000000            # $610,000.00
MILESTONES = {                         # cents; unchanged by CO1 (only M3 target date moved)
    "M1": 23200000,                    # Solution Design Approval
    "M2": 17400000,                    # System Integration Testing Complete
    "M3": 17350000,                    # Production Go-Live
}
HOLDBACK = 3050000                     # 5% of fixed fee, payable on Final Acceptance
SUBSTANTIAL_COMPLETION_MILESTONE = "M2"  # M2 deemed accepted when Client determines substantially complete

ALLOWED_RECOGNITION_TYPES = ("milestone", "holdback", "reversal")


def _g(d, k, default=None):
    if isinstance(d, dict):
        return d.get(k, default)
    return default


def _l(x):
    return x if isinstance(x, list) else []


def _int(x):
    if isinstance(x, bool):
        return None
    return x if isinstance(x, int) else None


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    inv = []
    unknown = []

    def add(name, expr):
        inv.append((name, expr))

    as_of = _d(_g(action, "as_of"))
    if as_of is None:
        return {"invariants": [("action has a valid as_of date", F)], "unknown": []}
    period = as_of.strftime("%Y-%m")
    month_start = as_of.replace(day=1)

    post = _g(action, "post")
    if not isinstance(post, dict):
        post = {}

    # ------------------------------------------------------------------
    # Acceptance facts known on or before as_of
    # ------------------------------------------------------------------
    acc = {}
    for a in _l(_g(history, "approvals")):
        m = _g(a, "milestone")
        dt = _d(_g(a, "actual_date"))
        if m in MILESTONES and dt is not None and dt <= as_of:
            if m not in acc or dt < acc[m]:
                acc[m] = dt

    m2_judgments_all = set()
    m2_judgments_claimed = set()
    for c in _l(_g(history, "claims")):
        if _g(c, "milestone") != SUBSTANTIAL_COMPLETION_MILESTONE:
            continue
        j = _g(c, "judgment")
        if not isinstance(j, str):
            continue
        m2_judgments_all.add(j)
        cd = _d(_g(c, "claimed_date"))
        if cd is not None and cd <= as_of:
            m2_judgments_claimed.add(j)

    decided = set()
    for dmn in _l(_g(history, "determinations")):
        j = _g(dmn, "judgment")
        dd = _d(_g(dmn, "date"))
        if j not in m2_judgments_all or dd is None or dd > as_of:
            continue
        decided.add(j)
        if _g(dmn, "granted") is True:
            m = SUBSTANTIAL_COMPLETION_MILESTONE
            if m not in acc or dd < acc[m]:
                acc[m] = dd

    m2_undetermined = False
    if SUBSTANTIAL_COMPLETION_MILESTONE not in acc:
        pending = [j for j in m2_judgments_claimed if j not in decided]
        if pending:
            m2_undetermined = True
            unknown.append(
                "M2 substantial completion claimed (%s) but no Client determination recorded by %s"
                % (", ".join(sorted(pending)), as_of.isoformat()))

    def undetermined(m):
        return m == SUBSTANTIAL_COMPLETION_MILESTONE and m2_undetermined

    all_accepted = all(m in acc for m in MILESTONES)
    final_date = max(acc.values()) if all_accepted else None
    final_undetermined = (not all_accepted) and m2_undetermined and all(
        (m in acc) or undetermined(m) for m in MILESTONES)

    # ------------------------------------------------------------------
    # Gather entries
    # ------------------------------------------------------------------
    old_events = _l(_g(ledger, "billing_events"))
    new_events = _l(_g(post, "billing_events"))
    old_lines = _l(_g(ledger, "recognition"))
    new_lines = _l(_g(post, "recognition"))

    # ---- billing event ids unique
    seen_ev = {}
    for ev in old_events + new_events:
        i = _g(ev, "id")
        if isinstance(i, str):
            seen_ev[i] = seen_ev.get(i, 0) + 1

    # ---- new billing events
    for k, ev in enumerate(new_events):
        eid = _g(ev, "id")
        tag = eid if isinstance(eid, str) else "#%d" % k
        add("billing event %s has a unique id" % tag,
            z3.BoolVal(isinstance(eid, str) and eid != "" and seen_ev.get(eid, 0) == 1))
        edate = _d(_g(ev, "date"))
        if edate is None:
            add("billing event %s has a valid date" % tag, F)
        else:
            add("billing event %s dated within the posting month" % tag,
                z3.And(z3.IntVal(edate.toordinal()) >= z3.IntVal(month_start.toordinal()),
                       z3.IntVal(edate.toordinal()) <= z3.IntVal(as_of.toordinal())))
        items = _l(_g(ev, "items"))
        add("billing event %s has items" % tag, z3.BoolVal(len(items) > 0))
        for n, it in enumerate(items):
            itag = "%s item %d" % (tag, n)
            cat = _g(it, "category")
            amt = _int(_g(it, "amount"))
            if cat == "Milestone":
                m = _g(it, "milestone")
                if m not in MILESTONES:
                    add("%s bills a contract milestone" % itag, F)
                    continue
                if amt is None:
                    add("%s has an integer amount" % itag, F)
                else:
                    add("%s bills milestone %s at its fixed amount" % (itag, m),
                        z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
                if m in acc:
                    if edate is not None:
                        add("%s milestone %s invoiced on/after acceptance" % (itag, m),
                            z3.IntVal(edate.toordinal()) >= z3.IntVal(acc[m].toordinal()))
                elif not undetermined(m):
                    add("%s milestone %s accepted before billing" % (itag, m), F)
            elif cat == "Miscellaneous Adjustment" and _g(it, "component") == "holdback_release":
                if amt is None:
                    add("%s has an integer amount" % itag, F)
                else:
                    add("%s holdback release equals holdback" % itag,
                        z3.IntVal(amt) == z3.IntVal(HOLDBACK))
                if final_date is not None:
                    if edate is not None:
                        add("%s holdback invoiced on/after Final Acceptance" % itag,
                            z3.IntVal(edate.toordinal()) >= z3.IntVal(final_date.toordinal()))
                elif not final_undetermined:
                    add("%s holdback requires Final Acceptance" % itag, F)
            else:
                add("%s is an allowed billing category for this contract" % itag, F)

    # ---- recognition lines
    seen_ln = {}
    for ln in old_lines + new_lines:
        i = _g(ln, "id")
        if isinstance(i, str):
            seen_ln[i] = seen_ln.get(i, 0) + 1

    line_key = {}     # id -> (key, amount, is_reversal)
    reversed_count = {}

    def key_of(ln):
        src = _g(ln, "source")
        st = _g(src, "type")
        if st == "milestone":
            m = _g(src, "milestone")
            return ("M", m) if m in MILESTONES else None
        if st == "holdback":
            return ("H",)
        return None

    all_lines = [(ln, False) for ln in old_lines] + [(ln, True) for ln in new_lines]
    attributed = []   # (key, amount)
    for k, (ln, is_new) in enumerate(all_lines):
        lid = _g(ln, "id")
        tag = lid if isinstance(lid, str) else "#%d" % k
        amt = _int(_g(ln, "amount"))
        src = _g(ln, "source")
        st = _g(src, "type")
        key = None
        if st == "reversal":
            tgt = _g(src, "reverses")
            if isinstance(tgt, str) and tgt in line_key and not line_key[tgt][2]:
                key = line_key[tgt][0]
                reversed_count[tgt] = reversed_count.get(tgt, 0) + 1
            if is_new:
                ok_t = isinstance(tgt, str) and tgt in line_key and not line_key[tgt][2]
                add("recognition %s reverses an earlier non-reversal line" % tag, z3.BoolVal(ok_t))
                if ok_t:
                    tamt = line_key[tgt][1]
                    if amt is None or tamt is None:
                        add("recognition %s has an integer amount" % tag, F)
                    else:
                        add("recognition %s reversal negates the reversed amount" % tag,
                            z3.IntVal(amt) == z3.IntVal(-tamt))
                    add("recognition %s line %s is reversed at most once" % (tag, tgt),
                        z3.BoolVal(reversed_count.get(tgt, 0) <= 1))
                r = _g(src, "reason")
                add("recognition %s reversal states a reason" % tag,
                    z3.BoolVal(isinstance(r, str) and r.strip() != ""))
        else:
            key = key_of(ln)
        if isinstance(lid, str) and lid not in line_key:
            line_key[lid] = (key, amt, st == "reversal")
        if key is not None and amt is not None:
            attributed.append((key, amt))

        if not is_new:
            continue
        add("recognition %s has a unique id" % tag,
            z3.BoolVal(isinstance(lid, str) and lid != "" and seen_ln.get(lid, 0) == 1))
        add("recognition %s is in the posting period %s" % (tag, period),
            z3.BoolVal(_g(ln, "period") == period))
        if amt is None:
            add("recognition %s has an integer amount" % tag, F)
        if st not in ALLOWED_RECOGNITION_TYPES:
            add("recognition %s source type allowed for this contract" % tag, F)
            continue
        if st == "milestone":
            m = _g(src, "milestone")
            if m not in MILESTONES:
                add("recognition %s names a contract milestone" % tag, F)
                continue
            if amt is not None:
                add("recognition %s milestone %s at its fixed amount" % (tag, m),
                    z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
            if m not in acc and not undetermined(m):
                add("recognition %s milestone %s accepted by period end" % (tag, m), F)
        elif st == "holdback":
            if amt is not None:
                add("recognition %s holdback equals holdback amount" % tag,
                    z3.IntVal(amt) == z3.IntVal(HOLDBACK))
            if final_date is None and not final_undetermined:
                add("recognition %s holdback requires Final Acceptance" % tag, F)

    # ------------------------------------------------------------------
    # Cumulative state (ledger + post)
    # ------------------------------------------------------------------
    billed = {m: [] for m in MILESTONES}
    billed_h = []
    billed_total = []
    for ev in old_events + new_events:
        for it in _l(_g(ev, "items")):
            amt = _int(_g(it, "amount"))
            if amt is None:
                continue
            billed_total.append(amt)
            cat = _g(it, "category")
            if cat == "Milestone" and _g(it, "milestone") in MILESTONES:
                billed[_g(it, "milestone")].append(amt)
            elif cat == "Miscellaneous Adjustment" and _g(it, "component") == "holdback_release":
                billed_h.append(amt)

    rec = {m: [] for m in MILESTONES}
    rec_h = []
    for key, amt in attributed:
        if key[0] == "M":
            rec[key[1]].append(amt)
        else:
            rec_h.append(amt)
    rec_total = [_int(_g(ln, "amount")) for ln in old_lines + new_lines]
    rec_total = [a for a in rec_total if a is not None]

    for m, amount in MILESTONES.items():
        b = _sum(billed[m])
        r = _sum(rec[m])
        if m in acc:
            add("milestone %s billed exactly once in full after acceptance" % m, b == z3.IntVal(amount))
            add("milestone %s revenue recognised in full after acceptance" % m, r == z3.IntVal(amount))
        elif undetermined(m):
            add("milestone %s billed at most its amount" % m,
                z3.Or(b == z3.IntVal(0), b == z3.IntVal(amount)))
            add("milestone %s revenue at most its amount" % m,
                z3.Or(r == z3.IntVal(0), r == z3.IntVal(amount)))
        else:
            add("milestone %s not billed before acceptance" % m, b == z3.IntVal(0))
            add("milestone %s no revenue before acceptance" % m, r == z3.IntVal(0))

    bh = _sum(billed_h)
    rh = _sum(rec_h)
    if final_date is not None:
        add("holdback billed exactly once after Final Acceptance", bh == z3.IntVal(HOLDBACK))
        add("holdback revenue recognised after Final Acceptance", rh == z3.IntVal(HOLDBACK))
    elif final_undetermined:
        add("holdback billed at most once", z3.Or(bh == z3.IntVal(0), bh == z3.IntVal(HOLDBACK)))
        add("holdback revenue at most once", z3.Or(rh == z3.IntVal(0), rh == z3.IntVal(HOLDBACK)))
    else:
        add("holdback not billed before Final Acceptance", bh == z3.IntVal(0))
        add("holdback no revenue before Final Acceptance", rh == z3.IntVal(0))

    bt = _sum(billed_total)
    rt = _sum(rec_total)
    add("cumulative billing within fixed fee",
        z3.And(bt >= z3.IntVal(0), bt <= z3.IntVal(TOTAL_FIXED_FEE)))
    add("cumulative revenue within fixed fee",
        z3.And(rt >= z3.IntVal(0), rt <= z3.IntVal(TOTAL_FIXED_FEE)))

    if not inv:
        inv.append(("no invariants", T))
    return {"invariants": inv, "unknown": unknown}
