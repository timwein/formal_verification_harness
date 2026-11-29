import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Sablewood Analytics, Inc. -> Harborview Regional Transit Authority
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 6)
TERM_END_BASE = datetime.date(2026, 12, 4)
TERM_END_CO1 = datetime.date(2026, 12, 14)

FEE_BASE = 27_000_000           # $270,000.00
MILESTONES_BASE = {
    "M1": 2_300_000,            # $23,000
    "M2": 6_900_000,            # $69,000
    "M3": 4_600_000,            # $46,000
    "M4": 2_300_000,            # $23,000
    "M5": 6_850_000,            # $68,500
}
HOLDBACK_BASE = 4_050_000       # 15% of $270,000

# Change Order No. 1, effective 2026-10-02
CO1_DATE = datetime.date(2026, 10, 2)
M6_ID = "M6"
M6_AMOUNT = 5_015_000           # $50,150
FEE_CO1 = FEE_BASE + 5_900_000  # $329,000
HOLDBACK_CO1 = HOLDBACK_BASE + 885_000  # $49,350

ALL_MILESTONE_IDS = list(MILESTONES_BASE.keys()) + [M6_ID]


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _sum(vals):
    vals = list(vals)
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    inv = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))],
                "unknown": []}
    as_of_month = as_of.isoformat()[:7]

    co1 = as_of >= CO1_DATE
    ms = dict(MILESTONES_BASE)
    if co1:
        ms[M6_ID] = M6_AMOUNT
    fee = FEE_CO1 if co1 else FEE_BASE

    # ---------------- approvals (facts dated on or before as_of) -------------
    approved = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if d is None or d > as_of or m not in ms:
            continue
        if m == M6_ID and d < CO1_DATE:
            continue  # M6 did not exist before CO1
        if m not in approved or d < approved[m]:
            approved[m] = d

    all_current = all(m in approved for m in ms)
    if not co1:
        hb_due = HOLDBACK_BASE if all_current else 0
    else:
        if all_current:
            hb_due = HOLDBACK_CO1
        elif all(m in approved and approved[m] < CO1_DATE for m in MILESTONES_BASE):
            # Final Acceptance reached before CO1 earned the original holdback
            hb_due = HOLDBACK_BASE
        else:
            hb_due = 0

    def ms_due(m):
        return ms[m] if (m in ms and m in approved) else 0

    post = _dict(action.get("post"))
    old_lines = [_dict(x) for x in _list(ledger.get("recognition"))]
    new_lines = [_dict(x) for x in _list(post.get("recognition"))]
    old_events = [_dict(x) for x in _list(ledger.get("billing_events"))]
    new_events = [_dict(x) for x in _list(post.get("billing_events"))]

    # ---------------- uniqueness of ids -------------------------------------
    old_line_ids = [l.get("id") for l in old_lines]
    new_line_ids = [l.get("id") for l in new_lines]
    ok_ids = all(isinstance(i, str) and i for i in new_line_ids) and \
        len(set(new_line_ids)) == len(new_line_ids) and \
        not (set(new_line_ids) & set(old_line_ids))
    inv.append(("recognition line ids unique", z3.BoolVal(ok_ids)))

    old_ev_ids = [e.get("id") for e in old_events]
    new_ev_ids = [e.get("id") for e in new_events]
    ok_ev = all(isinstance(i, str) and i for i in new_ev_ids) and \
        len(set(new_ev_ids)) == len(new_ev_ids) and \
        not (set(new_ev_ids) & set(old_ev_ids))
    inv.append(("billing event ids unique", z3.BoolVal(ok_ev)))

    # ---------------- recognition lines -------------------------------------
    all_lines = old_lines + new_lines
    by_id = {}
    for l in all_lines:
        i = l.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = l

    def base_key(l):
        src = _dict(l.get("source"))
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            if m in ALL_MILESTONE_IDS:
                return ("ms", m)
            return None
        if t == "holdback":
            return ("hb",)
        return None

    def line_key(l):
        src = _dict(l.get("source"))
        if src.get("type") == "reversal":
            tgt = by_id.get(src.get("reverses"))
            if tgt is None or tgt is l:
                return None
            return base_key(tgt)
        return base_key(l)

    for idx, l in enumerate(new_lines):
        src = _dict(l.get("source"))
        t = src.get("type")
        amt = _int(l.get("amount"))
        lid = l.get("id")
        name = "recognition line %s allowed" % (lid if isinstance(lid, str) else idx)
        ok = amt is not None and l.get("period") == as_of_month
        if ok:
            if t == "milestone":
                m = src.get("milestone")
                ok = m in ms and amt > 0
                if ok:
                    inv.append(("revenue %s only after written acceptance" % m,
                                z3.BoolVal(m in approved)))
            elif t == "holdback":
                ok = amt > 0
                inv.append(("holdback revenue only on Final Acceptance",
                            z3.BoolVal(hb_due > 0)))
            elif t == "reversal":
                tgt = by_id.get(src.get("reverses"))
                reason = src.get("reason")
                ok = (amt < 0 and tgt is not None and tgt is not l and
                      _dict(tgt.get("source")).get("type") in ("milestone", "holdback") and
                      isinstance(reason, str) and reason.strip() != "" and
                      line_key(l) is not None)
            else:
                ok = False
        inv.append((name, z3.BoolVal(bool(ok))))

    # reversals cannot exceed the reversed line
    rev_totals = {}
    for l in all_lines:
        src = _dict(l.get("source"))
        if src.get("type") == "reversal":
            tid = src.get("reverses")
            a = _int(l.get("amount"))
            if isinstance(tid, str) and a is not None:
                rev_totals.setdefault(tid, []).append(-a)
    for tid, vals in rev_totals.items():
        tgt = by_id.get(tid)
        tamt = _int(tgt.get("amount")) if tgt is not None else None
        if tamt is None:
            tamt = 0
        inv.append(("reversals of %s do not exceed it" % tid,
                    _sum(vals) <= z3.IntVal(max(tamt, 0))))

    # cumulative revenue per milestone and holdback
    rec_by_key = {}
    for l in all_lines:
        k = line_key(l)
        a = _int(l.get("amount"))
        if k is None or a is None:
            continue
        rec_by_key.setdefault(k, []).append(a)

    for m in ALL_MILESTONE_IDS:
        inv.append(("cumulative revenue %s equals amount earned" % m,
                    _sum(rec_by_key.get(("ms", m), [])) == z3.IntVal(ms_due(m))))
    inv.append(("cumulative holdback revenue equals amount earned",
                _sum(rec_by_key.get(("hb",), [])) == z3.IntVal(hb_due)))

    total_rec = [a for l in all_lines for a in [_int(l.get("amount"))] if a is not None]
    inv.append(("cumulative revenue within transaction price",
                z3.And(_sum(total_rec) <= z3.IntVal(fee), _sum(total_rec) >= z3.IntVal(0))))

    # ---------------- billing events ----------------------------------------
    def item_key(it):
        cat = it.get("category")
        if cat == "Milestone":
            m = it.get("milestone")
            return ("ms", m) if m in ALL_MILESTONE_IDS else None
        if cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            return ("hb",)
        return None

    for idx, e in enumerate(new_events):
        eid = e.get("id")
        tag = eid if isinstance(eid, str) else str(idx)
        d = _date(e.get("date"))
        inv.append(("billing event %s dated in posting month" % tag,
                    z3.BoolVal(d is not None and d <= as_of and
                               d.isoformat()[:7] == as_of_month)))
        items = e.get("items")
        ok = isinstance(items, list) and len(items) > 0
        if ok:
            for it in items:
                it = _dict(it)
                k = item_key(it)
                a = _int(it.get("amount"))
                if k is None or a is None or a <= 0:
                    ok = False
                    break
                if k[0] == "ms" and k[1] not in ms:
                    ok = False
                    break
        inv.append(("billing event %s items allowed" % tag, z3.BoolVal(ok)))

    bill_by_key = {}
    for e in old_events + new_events:
        for it in _list(e.get("items")):
            it = _dict(it)
            k = item_key(it)
            a = _int(it.get("amount"))
            if k is None or a is None:
                continue
            bill_by_key.setdefault(k, []).append(a)

    for m in ALL_MILESTONE_IDS:
        inv.append(("cumulative billing %s equals amount payable" % m,
                    _sum(bill_by_key.get(("ms", m), [])) == z3.IntVal(ms_due(m))))
    inv.append(("cumulative holdback billing equals amount payable",
                _sum(bill_by_key.get(("hb",), [])) == z3.IntVal(hb_due)))

    total_bill = [a for v in bill_by_key.values() for a in v]
    inv.append(("cumulative billing within fixed fee",
                _sum(total_bill) <= z3.IntVal(fee)))

    return {"invariants": inv, "unknown": []}
