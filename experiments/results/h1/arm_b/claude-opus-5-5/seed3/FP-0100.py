import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Customer Portal Redesign (Alder & Finch / Coppermine)
# Fixed-fee SOW dated 2025-12-05, as amended by Change Order No. 1
# ---------------------------------------------------------------------------
PROVIDER = "Alder & Finch Consulting, LLP"
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2025, 12, 22)
TERM_END = datetime.date(2026, 5, 28)

TOTAL_FEE = 56100000          # $561,000.00 in cents
HOLDBACK = 5610000            # $56,100.00 (10% of total fee), earned on Final Acceptance

MILESTONES_BASE = {"M1": 21650000, "M2": 7200000, "M3": 21640000}
CO1_EFFECTIVE = datetime.date(2026, 2, 20)
MILESTONES_CO1 = {"M1": 21650000, "M2": 10750000, "M3": 18090000}

MILESTONE_IDS = ("M1", "M2", "M3")


def _ms_amount(m, d):
    """Milestone amount in effect when the milestone is accepted (earned)."""
    if d is not None and d >= CO1_EFFECTIVE:
        return MILESTONES_CO1[m]
    return MILESTONES_BASE[m]


def _to_int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _parse_date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def _parse_period(s):
    try:
        if not isinstance(s, str) or len(s) < 7:
            return None
        y = int(s[0:4])
        m = int(s[5:7])
        if s[4] != "-" or m < 1 or m > 12:
            return None
        return y * 12 + (m - 1)
    except Exception:
        return None


def _month_idx(d):
    return d.year * 12 + (d.month - 1)


def _zsum(vals):
    acc = z3.IntVal(0)
    for v in vals:
        acc = acc + z3.IntVal(v)
    return acc


def _all(exprs):
    exprs = list(exprs)
    if not exprs:
        return z3.BoolVal(True)
    return z3.And(*exprs)


def _as_list(x):
    return x if isinstance(x, list) else []


def _as_dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _as_dict(history)
    ledger = _as_dict(ledger)
    action = _as_dict(action)
    unknown = []

    wf = []  # well-formedness

    as_of = _parse_date(action.get("as_of"))
    if as_of is None:
        wf.append(z3.BoolVal(False))
        as_of = datetime.date(1900, 1, 1)
    as_of_month = _month_idx(as_of)
    month_start = as_of.replace(day=1)

    post = _as_dict(action.get("post"))

    # ------------------------- approvals (as of as_of) ---------------------
    appr = {}
    for a in _as_list(history.get("approvals")):
        a = _as_dict(a)
        m = a.get("milestone")
        d = _parse_date(a.get("actual_date"))
        if m in MILESTONE_IDS and d is not None and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    final_acc = None
    if all(m in appr for m in MILESTONE_IDS):
        final_acc = max(appr[m] for m in MILESTONE_IDS)

    # ------------------------- billing events ------------------------------
    events = []
    for e in _as_list(ledger.get("billing_events")):
        events.append((_as_dict(e), False))
    for e in _as_list(post.get("billing_events")):
        events.append((_as_dict(e), True))

    be_ids = []
    be_date_ok = []
    bill_item_ok = []
    bill_allowed = []
    billed_ms = {m: [] for m in MILESTONE_IDS}
    billed_hb = []
    billed_all = []

    for e, is_new in events:
        eid = e.get("id")
        be_ids.append(eid)
        ed = _parse_date(e.get("date"))
        if ed is None:
            wf.append(z3.BoolVal(False))
            continue
        if is_new:
            be_date_ok.append(z3.And(
                z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal()),
                z3.IntVal(ed.toordinal()) >= z3.IntVal(month_start.toordinal())))
        else:
            be_date_ok.append(z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal()))
        items = e.get("items")
        if not isinstance(items, list):
            wf.append(z3.BoolVal(False))
            continue
        for it in items:
            it = _as_dict(it)
            amt = _to_int(it.get("amount"))
            if amt is None:
                wf.append(z3.BoolVal(False))
                continue
            billed_all.append(amt)
            cat = it.get("category")
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONE_IDS:
                    bill_allowed.append(z3.BoolVal(False))
                    continue
                billed_ms[m].append(amt)
                if m not in appr:
                    bill_item_ok.append(z3.BoolVal(False))
                    continue
                exp = _ms_amount(m, appr[m])
                bill_item_ok.append(z3.And(
                    z3.IntVal(appr[m].toordinal()) <= z3.IntVal(ed.toordinal()),
                    z3.Or(z3.IntVal(amt) == z3.IntVal(exp),
                          z3.IntVal(amt) == z3.IntVal(-exp))))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                billed_hb.append(amt)
                if final_acc is None:
                    bill_item_ok.append(z3.BoolVal(False))
                    continue
                bill_item_ok.append(z3.And(
                    z3.IntVal(final_acc.toordinal()) <= z3.IntVal(ed.toordinal()),
                    z3.Or(z3.IntVal(amt) == z3.IntVal(HOLDBACK),
                          z3.IntVal(amt) == z3.IntVal(-HOLDBACK))))
            else:
                bill_allowed.append(z3.BoolVal(False))

    be_unique = z3.BoolVal(len(be_ids) == len(set(map(repr, be_ids))) and
                           all(isinstance(i, str) and i for i in be_ids))

    billing_complete = []
    for m in MILESTONE_IDS:
        exp = _ms_amount(m, appr[m]) if m in appr else 0
        billing_complete.append(_zsum(billed_ms[m]) == z3.IntVal(exp))
    hb_bill_exp = HOLDBACK if final_acc is not None else 0
    holdback_billing = _zsum(billed_hb) == z3.IntVal(hb_bill_exp)
    total_billed = _zsum(billed_all)
    billing_cap = z3.And(total_billed <= z3.IntVal(TOTAL_FEE), total_billed >= z3.IntVal(0))

    # ------------------------- recognition ---------------------------------
    lines = []
    for r in _as_list(ledger.get("recognition")):
        lines.append((_as_dict(r), False))
    for r in _as_list(post.get("recognition")):
        lines.append((_as_dict(r), True))

    rt_ids = [r.get("id") for r, _ in lines]
    rt_unique = z3.BoolVal(len(rt_ids) == len(set(map(repr, rt_ids))) and
                           all(isinstance(i, str) and i for i in rt_ids))
    by_id = {}
    for r, _ in lines:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def key_of(r, depth=0):
        src = _as_dict(r.get("source"))
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            return ("ms", m) if m in MILESTONE_IDS else None
        if t == "holdback":
            return ("hb",)
        if t == "reversal" and depth == 0:
            tgt = by_id.get(src.get("reverses"))
            if tgt is None:
                return None
            return key_of(tgt, 1)
        return None

    rec_period_ok = []
    rec_allowed = []
    rec_line_ok = []
    rev_ok = []
    rev_count = {}
    net = {("ms", m): [] for m in MILESTONE_IDS}
    net[("hb",)] = []
    rec_all = []

    for r, is_new in lines:
        amt = _to_int(r.get("amount"))
        p = _parse_period(r.get("period"))
        if amt is None or p is None:
            wf.append(z3.BoolVal(False))
            continue
        rec_all.append(amt)
        if is_new:
            rec_period_ok.append(z3.IntVal(p) == z3.IntVal(as_of_month))
        else:
            rec_period_ok.append(z3.IntVal(p) <= z3.IntVal(as_of_month))
        src = _as_dict(r.get("source"))
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            if m not in MILESTONE_IDS:
                rec_allowed.append(z3.BoolVal(False))
                continue
            net[("ms", m)].append(amt)
            if m not in appr:
                rec_line_ok.append(z3.BoolVal(False))
                continue
            rec_line_ok.append(z3.And(
                z3.IntVal(_month_idx(appr[m])) <= z3.IntVal(p),
                z3.IntVal(amt) == z3.IntVal(_ms_amount(m, appr[m]))))
        elif t == "holdback":
            net[("hb",)].append(amt)
            if final_acc is None:
                rec_line_ok.append(z3.BoolVal(False))
                continue
            rec_line_ok.append(z3.And(
                z3.IntVal(_month_idx(final_acc)) <= z3.IntVal(p),
                z3.IntVal(amt) == z3.IntVal(HOLDBACK)))
        elif t == "reversal":
            tid = src.get("reverses")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            reason = src.get("reason")
            if tgt is None or tgt is r:
                rev_ok.append(z3.BoolVal(False))
                continue
            tsrc = _as_dict(tgt.get("source"))
            tamt = _to_int(tgt.get("amount"))
            tp = _parse_period(tgt.get("period"))
            k = key_of(r)
            if tsrc.get("type") == "reversal" or tamt is None or tp is None or k is None:
                rev_ok.append(z3.BoolVal(False))
                continue
            rev_count[tid] = rev_count.get(tid, 0) + 1
            net[k].append(amt)
            rev_ok.append(z3.And(
                z3.BoolVal(isinstance(reason, str) and reason.strip() != ""),
                z3.IntVal(amt) == z3.IntVal(-tamt),
                z3.IntVal(amt) < z3.IntVal(0),
                z3.IntVal(tp) <= z3.IntVal(p)))
        else:
            rec_allowed.append(z3.BoolVal(False))

    for tid, c in rev_count.items():
        rev_ok.append(z3.IntVal(c) <= z3.IntVal(1))

    rec_complete = []
    for m in MILESTONE_IDS:
        exp = _ms_amount(m, appr[m]) if m in appr else 0
        rec_complete.append(_zsum(net[("ms", m)]) == z3.IntVal(exp))
    hb_rec = _zsum(net[("hb",)]) == z3.IntVal(HOLDBACK if final_acc is not None else 0)
    total_rec = _zsum(rec_all)
    rec_cap = z3.And(total_rec <= z3.IntVal(TOTAL_FEE), total_rec >= z3.IntVal(0))

    invariants = [
        ("well_formed_records", _all(wf)),
        ("billing_event_ids_unique", be_unique),
        ("billing_event_dates_valid", _all(be_date_ok)),
        ("billing_items_allowed_by_contract", _all(bill_allowed)),
        ("billing_item_amount_and_timing", _all(bill_item_ok)),
        ("milestone_billing_matches_acceptance", _all(billing_complete)),
        ("holdback_billed_only_on_final_acceptance", holdback_billing),
        ("cumulative_billing_within_fixed_fee", billing_cap),
        ("recognition_ids_unique", rt_unique),
        ("recognition_period_valid", _all(rec_period_ok)),
        ("recognition_sources_allowed_by_contract", _all(rec_allowed)),
        ("recognition_line_amount_and_timing", _all(rec_line_ok)),
        ("reversals_explicit_and_supported", _all(rev_ok)),
        ("milestone_revenue_matches_acceptance", _all(rec_complete)),
        ("holdback_revenue_only_on_final_acceptance", hb_rec),
        ("cumulative_revenue_within_transaction_price", rec_cap),
    ]
    return {"invariants": invariants, "unknown": unknown}
