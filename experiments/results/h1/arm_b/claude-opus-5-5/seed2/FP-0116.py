import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics / Harborview RTA, ERP Financials Migration
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 4, 1)
TERM_START = datetime.date(2026, 4, 6)
TERM_END_ORIG = datetime.date(2026, 12, 4)

FEE_ORIG = 27000000          # $270,000.00 total fixed fee
HOLDBACK_ORIG = 4050000      # $40,500.00 (15% of the fixed fee)
MILESTONES_ORIG = {
    "M1": 2300000,
    "M2": 6900000,
    "M3": 4600000,
    "M4": 2300000,
    "M5": 6850000,
}

# Change Order No. 1, effective October 2, 2026
CO1_DATE = datetime.date(2026, 10, 2)
CO1_M6 = ("M6", 5015000)     # $50,150.00
CO1_FEE_INCREASE = 5900000   # $59,000.00
CO1_HOLDBACK_INCREASE = 885000  # $8,850.00
TERM_END_CO1 = datetime.date(2026, 12, 14)

FEE_CO1 = FEE_ORIG + CO1_FEE_INCREASE              # $329,000.00
HOLDBACK_CO1 = HOLDBACK_ORIG + CO1_HOLDBACK_INCREASE  # $49,350.00


# ---------------------------------------------------------------------------
# Safe helpers
# ---------------------------------------------------------------------------
def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _period_end(p):
    try:
        if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
            return None
        y, m = int(p[:4]), int(p[5:7])
        if not (1 <= m <= 12):
            return None
        return datetime.date(y, m, calendar.monthrange(y, m)[1])
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def S(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def B(b):
    return z3.BoolVal(bool(b))


def milestones_at(d):
    ms = dict(MILESTONES_ORIG)
    if d is not None and d >= CO1_DATE:
        ms[CO1_M6[0]] = CO1_M6[1]
    return ms


def fee_at(d):
    return FEE_CO1 if (d is not None and d >= CO1_DATE) else FEE_ORIG


# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    inv = []
    unknown = []

    as_of = _d(action.get("as_of"))
    inv.append(("action as_of is a valid date", B(as_of is not None)))
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    as_of_period = "%04d-%02d" % (as_of.year, as_of.month)
    as_of_is_month_end = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("action posted at a month end", B(as_of_is_month_end)))

    # ---- approvals (facts dated on or before as_of only) ----
    approvals = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if not isinstance(m, str) or dt is None or dt > as_of:
            continue
        if m == CO1_M6[0] and dt < CO1_DATE:
            continue  # M6 did not exist before CO1
        if m not in MILESTONES_ORIG and m != CO1_M6[0]:
            continue
        if m not in approvals or dt < approvals[m]:
            approvals[m] = dt

    def approved_by(m, d):
        dt = approvals.get(m)
        return dt is not None and d is not None and dt <= d

    def allowed_holdback(d):
        if d is None:
            return 0
        if d < CO1_DATE:
            return HOLDBACK_ORIG if all(approved_by(m, d) for m in MILESTONES_ORIG) else 0
        all_ms = list(MILESTONES_ORIG) + [CO1_M6[0]]
        if all(approved_by(m, d) for m in all_ms):
            return HOLDBACK_CO1
        pre = CO1_DATE - datetime.timedelta(days=1)
        if all(approved_by(m, pre) for m in MILESTONES_ORIG):
            return HOLDBACK_ORIG
        return 0

    # ---- gather ledger + post ----
    old_be = [_dict(x) for x in _list(_dict(ledger).get("billing_events"))]
    old_rl = [_dict(x) for x in _list(_dict(ledger).get("recognition"))]
    new_be = [_dict(x) for x in _list(post.get("billing_events"))]
    new_rl = [_dict(x) for x in _list(post.get("recognition"))]
    all_be = old_be + new_be
    all_rl = old_rl + new_rl

    # ---- id uniqueness ----
    old_be_ids = [x.get("id") for x in old_be]
    new_be_ids = [x.get("id") for x in new_be]
    ok = all(isinstance(i, str) and i for i in new_be_ids) and \
        len(set(new_be_ids)) == len(new_be_ids) and \
        not any(i in old_be_ids for i in new_be_ids)
    inv.append(("new billing event ids unique", B(ok)))
    old_rl_ids = [x.get("id") for x in old_rl]
    new_rl_ids = [x.get("id") for x in new_rl]
    ok = all(isinstance(i, str) and i for i in new_rl_ids) and \
        len(set(new_rl_ids)) == len(new_rl_ids) and \
        not any(i in old_rl_ids for i in new_rl_ids)
    inv.append(("new recognition ids unique", B(ok)))

    # ---- billing ----
    # flatten items: (event_date, item, is_new)
    items = []
    for ev in all_be:
        is_new = any(ev is n for n in new_be)
        ed = _d(ev.get("date"))
        for it in _list(ev.get("items")):
            items.append((ed, _dict(it), is_new))

    for ev in new_be:
        ed = _d(ev.get("date"))
        ok = ed is not None and ed <= as_of and ed.year == as_of.year and ed.month == as_of.month
        inv.append(("billing event %s dated within the action month" % ev.get("id"), B(ok)))
        inv.append(("billing event %s has items" % ev.get("id"),
                    B(len(_list(ev.get("items"))) > 0)))

    ms_bill = {}   # milestone -> list of amounts
    hb_bill = []   # (date, amount)
    for ed, it, is_new in items:
        cat = it.get("category")
        amt = _int(it.get("amount"))
        if cat == "Milestone":
            m = it.get("milestone")
            if is_new:
                valid_ms = isinstance(m, str) and m in milestones_at(ed)
                inv.append(("billed milestone %s exists under contract" % m, B(valid_ms)))
                inv.append(("billed milestone %s accepted by invoice date" % m,
                            B(valid_ms and approved_by(m, ed))))
                inv.append(("billed milestone %s amount exact" % m,
                            B(valid_ms and amt is not None and amt == milestones_at(ed).get(m))))
            if isinstance(m, str) and amt is not None:
                ms_bill.setdefault(m, []).append(amt)
        elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            if is_new:
                inv.append(("holdback release amount positive integer",
                            B(amt is not None and amt > 0)))
            if amt is not None:
                hb_bill.append((ed, amt))
        else:
            if is_new:
                inv.append(("billing item kind allowed by contract (%s/%s)"
                            % (cat, it.get("component")), B(False)))

    all_ms = list(MILESTONES_ORIG) + [CO1_M6[0]]
    for m in set(list(ms_bill.keys()) + all_ms):
        target = milestones_at(as_of).get(m, 0) if approved_by(m, as_of) else 0
        inv.append(("milestone %s billed exactly once when accepted" % m,
                    S(ms_bill.get(m, [])) == z3.IntVal(target)))

    # holdback billing: cumulative through each date within allowance; complete at as_of
    for ed, _a in hb_bill:
        cum = [a for d2, a in hb_bill if d2 is not None and ed is not None and d2 <= ed]
        inv.append(("holdback billed only after Final Acceptance",
                    z3.And(B(ed is not None),
                           S(cum) <= z3.IntVal(allowed_holdback(ed)))))
    inv.append(("holdback billed in full on Final Acceptance",
                S([a for _, a in hb_bill]) == z3.IntVal(allowed_holdback(as_of))))

    total_billed = [a for v in ms_bill.values() for a in v] + [a for _, a in hb_bill]
    inv.append(("cumulative billing within total fixed fee",
                S(total_billed) <= z3.IntVal(fee_at(as_of))))

    # ---- recognition ----
    by_id = {}
    for rl in all_rl:
        i = rl.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = rl

    def src(rl):
        return _dict(rl.get("source"))

    for rl in new_rl:
        rid = rl.get("id")
        inv.append(("recognition %s in the action month" % rid,
                    B(rl.get("period") == as_of_period)))
        amt = _int(rl.get("amount"))
        inv.append(("recognition %s amount is integer" % rid, B(amt is not None)))
        s = src(rl)
        t = s.get("type")
        pe = _period_end(rl.get("period"))
        if t == "milestone":
            m = s.get("milestone")
            valid = isinstance(m, str) and m in milestones_at(as_of)
            inv.append(("recognised milestone %s exists under contract" % m, B(valid)))
            inv.append(("recognised milestone %s accepted by period end" % m,
                        B(valid and pe is not None and approved_by(m, pe))))
            inv.append(("recognised milestone %s amount exact" % m,
                        B(valid and amt is not None and amt == milestones_at(as_of).get(m))))
        elif t == "holdback":
            inv.append(("holdback recognition positive", B(amt is not None and amt > 0)))
        elif t == "reversal":
            tgt_id = s.get("reverses")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            ok = tgt is not None and tgt is not rl and src(tgt).get("type") != "reversal"
            inv.append(("reversal %s targets an existing non-reversal line" % rid, B(ok)))
            tamt = _int(tgt.get("amount")) if tgt is not None else None
            inv.append(("reversal %s negates the original amount" % rid,
                        B(ok and amt is not None and tamt is not None and amt == -tamt and amt < 0)))
            reason = s.get("reason")
            inv.append(("reversal %s has a reason" % rid,
                        B(isinstance(reason, str) and reason.strip() != "")))
            cnt = sum(1 for r in all_rl if src(r).get("type") == "reversal"
                      and src(r).get("reverses") == tgt_id)
            inv.append(("line %s reversed at most once" % tgt_id, B(cnt <= 1)))
        else:
            inv.append(("recognition source type allowed by contract (%s)" % t, B(False)))

    # effective source of each line (reversal -> reversed line's source)
    def eff_src(rl):
        s = src(rl)
        if s.get("type") == "reversal":
            tgt = by_id.get(s.get("reverses")) if isinstance(s.get("reverses"), str) else None
            if tgt is None:
                return {}
            return src(tgt)
        return s

    ms_rev = {}
    hb_rev = []  # (period_end, amount)
    total_rev = []
    for rl in all_rl:
        amt = _int(rl.get("amount"))
        if amt is None:
            continue
        total_rev.append(amt)
        s = eff_src(rl)
        if s.get("type") == "milestone":
            m = s.get("milestone")
            if isinstance(m, str):
                ms_rev.setdefault(m, []).append(amt)
        elif s.get("type") == "holdback":
            hb_rev.append((_period_end(rl.get("period")), amt))

    for m in set(list(ms_rev.keys()) + all_ms):
        target = milestones_at(as_of).get(m, 0) if approved_by(m, as_of) else 0
        inv.append(("milestone %s revenue recognised exactly once on acceptance" % m,
                    S(ms_rev.get(m, [])) == z3.IntVal(target)))

    for pe in set(p for p, _ in hb_rev):
        cum = [a for p2, a in hb_rev if p2 is not None and pe is not None and p2 <= pe]
        inv.append(("holdback revenue only after Final Acceptance",
                    z3.And(B(pe is not None),
                           S(cum) <= z3.IntVal(allowed_holdback(pe)))))
    inv.append(("holdback revenue recognised in full on Final Acceptance",
                S([a for _, a in hb_rev]) == z3.IntVal(allowed_holdback(as_of))))

    inv.append(("cumulative revenue within transaction price",
                S(total_rev) <= z3.IntVal(fee_at(as_of))))
    inv.append(("cumulative revenue not negative", S(total_rev) >= z3.IntVal(0)))

    return {"invariants": inv, "unknown": unknown}
