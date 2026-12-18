import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Customer Portal Redesign
# Alder & Finch Consulting, LLP  /  Coppermine Logistics, Inc.
# Statement of Work (Fixed Fee), dated 2025-12-05, as amended by Change Order 1
# ---------------------------------------------------------------------------
PROVIDER = "Alder & Finch Consulting, LLP"
CLIENT = "Coppermine Logistics, Inc."
AGREEMENT_DATE = datetime.date(2025, 12, 5)
TERM_START = datetime.date(2025, 12, 22)
TERM_END = datetime.date(2026, 5, 28)

FIXED_FEE = 56100000      # $561,000.00 total fixed fee
HOLDBACK = 5610000        # $56,100.00, 10% of the fixed fee, payable on Final Acceptance

# Original milestone amounts
MILESTONES_BASE = {
    "M1": 21650000,       # UAT Sign-off, $216,500
    "M2": 7200000,        # Production Go-Live, $72,000
    "M3": 21640000,       # Hypercare Complete, $216,400
}

# Change Order No. 1: signed 2026-02-18, effective 2026-02-20
CO1_EFFECTIVE = datetime.date(2026, 2, 20)
CO1_MILESTONES = {
    "M2": 10750000,       # $107,500
    "M3": 18090000,       # $180,900
}

MILESTONE_IDS = ("M1", "M2", "M3")


def _milestone_amount(m, accept_date):
    """Amount payable for milestone m, accepted on accept_date.

    A Change Order applies only from its effective date, so the amount is
    the one in force on the date the milestone is accepted.
    """
    if accept_date is not None and accept_date >= CO1_EFFECTIVE and m in CO1_MILESTONES:
        return CO1_MILESTONES[m]
    return MILESTONES_BASE[m]


def _pd(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _di(d):
    return d.year * 10000 + d.month * 100 + d.day


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _period_int(p):
    if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
        return None
    try:
        y = int(p[:4])
        mo = int(p[5:])
    except Exception:
        return None
    if mo < 1 or mo > 12:
        return None
    return y * 100 + mo


def _check(history, ledger, action):
    inv = []

    def add(name, expr):
        inv.append((name, expr))

    I = z3.IntVal
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = _pd(action.get("as_of"))
    if as_of is None:
        add("valid as_of date", F)
        as_of = datetime.date(1900, 1, 1)
    as_of_i = _di(as_of)
    as_of_period = as_of.year * 100 + as_of.month

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}
        add("post is well formed", F)

    # ---------------- history: acceptances known at as_of ----------------
    appr = {}
    for a in history.get("approvals", []) or []:
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if m in MILESTONE_IDS and d is not None and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    final_acc = max(appr.values()) if all(m in appr for m in MILESTONE_IDS) else None

    def lst(x):
        return x if isinstance(x, list) else []

    old_be = lst(ledger.get("billing_events"))
    new_be = lst(post.get("billing_events"))
    old_rl = lst(ledger.get("recognition"))
    new_rl = lst(post.get("recognition"))

    # ---------------- unique ids ----------------
    be_ids = [e.get("id") for e in old_be + new_be if isinstance(e, dict)]
    rl_ids = [r.get("id") for r in old_rl + new_rl if isinstance(r, dict)]
    add("billing event ids unique", z3.BoolVal(len(be_ids) == len(set(map(str, be_ids)))))
    add("recognition line ids unique", z3.BoolVal(len(rl_ids) == len(set(map(str, rl_ids)))))

    # ---------------- billing ----------------
    ms_bill_count = {m: 0 for m in MILESTONE_IDS}
    ms_bill_terms = {m: [] for m in MILESTONE_IDS}
    hb_bill_count = 0
    bill_terms = []

    for idx, ev in enumerate(old_be + new_be):
        is_new = idx >= len(old_be)
        if not isinstance(ev, dict):
            if is_new:
                add("billing event well formed", F)
            continue
        eid = str(ev.get("id"))
        ed = _pd(ev.get("date"))
        items = ev.get("items")
        if not isinstance(items, list):
            items = []
            if is_new:
                add("billing event items present [%s]" % eid, F)
        if is_new:
            if not isinstance(ev.get("id"), str):
                add("billing event has id", F)
            if ed is None:
                add("billing event date valid [%s]" % eid, F)
            else:
                add("billing event dated in action month, not after as_of [%s]" % eid,
                    z3.And(I(_di(ed)) <= I(as_of_i),
                           I(ed.year * 100 + ed.month) == I(as_of_period)))
            add("billing event not empty [%s]" % eid, z3.BoolVal(len(items) > 0))

        for it in items:
            if not isinstance(it, dict):
                if is_new:
                    add("billing item well formed [%s]" % eid, F)
                continue
            cat = it.get("category")
            amt = it.get("amount")
            amt_ok = _isint(amt)
            amt_v = amt if amt_ok else 0
            if cat == "Milestone" and it.get("milestone") in MILESTONE_IDS:
                m = it.get("milestone")
                ms_bill_count[m] += 1
                ms_bill_terms[m].append(amt_v)
                bill_terms.append(amt_v)
                if is_new:
                    if not amt_ok:
                        add("milestone billing amount is integer cents [%s %s]" % (eid, m), F)
                    elif m not in appr or ed is None:
                        add("milestone billed only after written acceptance [%s %s]" % (eid, m), F)
                    else:
                        add("milestone billed only after written acceptance [%s %s]" % (eid, m),
                            I(_di(appr[m])) <= I(_di(ed)))
                        add("milestone billed at contract amount [%s %s]" % (eid, m),
                            I(amt_v) == I(_milestone_amount(m, appr[m])))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hb_bill_count += 1
                bill_terms.append(amt_v)
                if is_new:
                    if not amt_ok:
                        add("holdback billing amount is integer cents [%s]" % eid, F)
                    elif final_acc is None or ed is None:
                        add("holdback billed only after Final Acceptance [%s]" % eid, F)
                    else:
                        add("holdback billed only after Final Acceptance [%s]" % eid,
                            I(_di(final_acc)) <= I(_di(ed)))
                        add("holdback billed at contract amount [%s]" % eid,
                            I(amt_v) == I(HOLDBACK))
            else:
                if amt_ok:
                    bill_terms.append(amt_v)
                if is_new:
                    add("billing item category allowed by contract [%s]" % eid, F)

    for m in MILESTONE_IDS:
        add("milestone billed at most once [%s]" % m, I(ms_bill_count[m]) <= I(1))
        if m in appr:
            add("accepted milestone is billed [%s]" % m, I(ms_bill_count[m]) == I(1))
            add("milestone cumulative billing equals contract amount [%s]" % m,
                z3.Sum([I(0)] + [I(x) for x in ms_bill_terms[m]]) == I(_milestone_amount(m, appr[m])))
        else:
            add("unaccepted milestone not billed [%s]" % m, I(ms_bill_count[m]) == I(0))
    add("holdback billed at most once", I(hb_bill_count) <= I(1))
    if final_acc is not None:
        add("holdback billed after Final Acceptance", I(hb_bill_count) == I(1))
    else:
        add("holdback not billed before Final Acceptance", I(hb_bill_count) == I(0))
    add("cumulative billing within fixed fee",
        z3.Sum([I(0)] + [I(x) for x in bill_terms]) <= I(FIXED_FEE))

    # ---------------- recognition ----------------
    lines = {}           # id -> (key, amount, is_reversal)
    reversal_count = {}
    net = {m: [] for m in MILESTONE_IDS}
    net["HB"] = []
    all_terms = []

    for idx, rl in enumerate(old_rl + new_rl):
        is_new = idx >= len(old_rl)
        if not isinstance(rl, dict):
            if is_new:
                add("recognition line well formed", F)
            continue
        rid = rl.get("id")
        rid_s = str(rid)
        amt = rl.get("amount")
        amt_ok = _isint(amt)
        amt_v = amt if amt_ok else 0
        src = rl.get("source")
        if not isinstance(src, dict):
            src = {}
        st = src.get("type")
        key = None
        is_rev = False

        if is_new:
            if not isinstance(rid, str):
                add("recognition line has id", F)
            if not amt_ok:
                add("recognition amount is integer cents [%s]" % rid_s, F)
            pi = _period_int(rl.get("period"))
            if pi is None:
                add("recognition period valid [%s]" % rid_s, F)
            else:
                add("recognition period is action month [%s]" % rid_s, I(pi) == I(as_of_period))

        if st == "milestone" and src.get("milestone") in MILESTONE_IDS:
            m = src.get("milestone")
            key = m
            if is_new:
                add("milestone revenue positive [%s]" % rid_s, I(amt_v) > I(0))
                if m in appr:
                    add("milestone revenue only after acceptance [%s]" % rid_s,
                        I(_di(appr[m])) <= I(as_of_i))
                else:
                    add("milestone revenue only after acceptance [%s]" % rid_s, F)
        elif st == "holdback":
            key = "HB"
            if is_new:
                add("holdback revenue positive [%s]" % rid_s, I(amt_v) > I(0))
                if final_acc is not None:
                    add("holdback revenue only after Final Acceptance [%s]" % rid_s,
                        I(_di(final_acc)) <= I(as_of_i))
                else:
                    add("holdback revenue only after Final Acceptance [%s]" % rid_s, F)
        elif st == "reversal":
            is_rev = True
            tgt = src.get("reverses")
            t = lines.get(tgt) if isinstance(tgt, str) else None
            if t is not None and not t[2]:
                key = t[0]
                reversal_count[tgt] = reversal_count.get(tgt, 0) + 1
            if is_new:
                if t is None or t[2]:
                    add("reversal targets an earlier revenue line [%s]" % rid_s, F)
                else:
                    add("reversal exactly undoes its target [%s]" % rid_s,
                        I(amt_v) == I(-t[1]))
                reason = src.get("reason")
                add("reversal has a reason [%s]" % rid_s,
                    z3.BoolVal(isinstance(reason, str) and reason.strip() != ""))
        else:
            if is_new:
                add("recognition source allowed by contract [%s]" % rid_s, F)

        if isinstance(rid, str) and rid not in lines:
            lines[rid] = (key, amt_v, is_rev)
        if key is not None:
            net[key].append(amt_v)
        all_terms.append(amt_v)

    for tgt, c in reversal_count.items():
        add("line reversed at most once [%s]" % tgt, I(c) <= I(1))

    for m in MILESTONE_IDS:
        s = z3.Sum([I(0)] + [I(x) for x in net[m]])
        if m in appr:
            add("accepted milestone revenue fully recognised [%s]" % m,
                s == I(_milestone_amount(m, appr[m])))
        else:
            add("no revenue for unaccepted milestone [%s]" % m, s == I(0))
    s = z3.Sum([I(0)] + [I(x) for x in net["HB"]])
    if final_acc is not None:
        add("holdback revenue recognised on Final Acceptance", s == I(HOLDBACK))
    else:
        add("no holdback revenue before Final Acceptance", s == I(0))
    add("cumulative revenue within fixed fee",
        z3.Sum([I(0)] + [I(x) for x in all_terms]) <= I(FIXED_FEE))

    if not inv:
        inv.append(("no checks", T))
    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input well formed", z3.BoolVal(False))], "unknown": []}
