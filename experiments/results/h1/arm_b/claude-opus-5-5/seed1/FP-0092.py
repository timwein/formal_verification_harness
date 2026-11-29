import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Meridian Ridge Solutions / Granite Basin
# Water District, Professional Services Automation Rollout
# ---------------------------------------------------------------------------
AGREEMENT_DATE = datetime.date(2026, 2, 26)
TERM_START = datetime.date(2026, 3, 9)
TERM_END = datetime.date(2026, 8, 7)

BASE_FIXED_FEE = 50_400_000            # $504,000
DEPOSIT_AMOUNT = 12_600_000            # $126,000, invoiced on the Agreement Date

CO1_EFFECTIVE = datetime.date(2026, 4, 10)   # adds M5, +$60,000
CO2_EFFECTIVE = datetime.date(2026, 5, 6)    # adds M6, +$99,000; target dates moved

# milestone -> (amount in cents, effective date of the clause that created it)
MILESTONES = {
    "M1": (11_200_000, AGREEMENT_DATE),
    "M2": (16_800_000, AGREEMENT_DATE),
    "M3": (14_000_000, AGREEMENT_DATE),
    "M4": (8_400_000, AGREEMENT_DATE),
    "M5": (6_000_000, CO1_EFFECTIVE),
    "M6": (9_900_000, CO2_EFFECTIVE),
}


def _total_fee(d):
    fee = BASE_FIXED_FEE
    if d >= CO1_EFFECTIVE:
        fee += 6_000_000
    if d >= CO2_EFFECTIVE:
        fee += 9_900_000
    return fee


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s[:10]) if len(s) == 10 else None
    except Exception:
        return None


def _S(vals):
    return z3.Sum([z3.IntVal(0)] + [z3.IntVal(int(v)) for v in vals])


def _B(b):
    return z3.BoolVal(bool(b))


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}


def _check(history, ledger, action):
    inv = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    period = "%04d-%02d" % (as_of.year, as_of.month)
    month_start = as_of.replace(day=1)
    fee_now = _total_fee(as_of)

    bad = []

    # ---------------- acceptance facts (dated on or before as_of) ----------
    accepted = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m not in MILESTONES or d is None or d > as_of:
            continue
        if d < MILESTONES[m][1]:
            continue  # milestone did not exist yet under the contract
        if m not in accepted or d < accepted[m]:
            accepted[m] = d

    # deposit credit, in order of acceptance
    credit = {}
    remaining = DEPOSIT_AMOUNT
    for m in sorted(accepted, key=lambda k: (accepted[k], k)):
        c = min(remaining, MILESTONES[m][0])
        credit[m] = c
        remaining -= c

    # ---------------- billing -------------------------------------------
    old_events = [(_dict(e), False) for e in _list(ledger.get("billing_events"))]
    new_events = [(_dict(e), True) for e in _list(post.get("billing_events"))]
    events = old_events + new_events

    ev_ids = [e.get("id") for e, _ in events]
    inv.append(("unique billing event ids",
                _B(all(isinstance(i, str) for i in ev_ids) and len(set(ev_ids)) == len(ev_ids))))

    total_billed = []
    milestone_count = {m: 0 for m in MILESTONES}
    deposit_invoices = []
    deposit_credits = []
    for e, is_new in events:
        eid = e.get("id")
        ed = _date(e.get("date"))
        if ed is None:
            bad.append("event date")
            ed = datetime.date(1900, 1, 1)
        if is_new:
            inv.append(("billing event %s dated in posting month" % eid,
                        _B(month_start <= ed <= as_of)))
        items = [_dict(i) for i in _list(e.get("items"))]
        ms_items, dep_neg = [], []
        for it in items:
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                bad.append("amount")
                amt = 0
            total_billed.append(amt)
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MILESTONES:
                    inv.append(("billing %s: unknown milestone" % eid, _B(False)))
                    continue
                milestone_count[m] += 1
                ms_items.append((m, amt))
                acc = accepted.get(m)
                inv.append(("billing %s: milestone %s accepted before invoicing" % (eid, m),
                            _B(acc is not None and acc <= ed)))
                full = MILESTONES[m][0]
                net = full - credit.get(m, 0)
                inv.append(("billing %s: milestone %s amount" % (eid, m),
                            z3.Or(z3.IntVal(amt) == z3.IntVal(full),
                                  z3.IntVal(amt) == z3.IntVal(net))))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                if amt > 0:
                    deposit_invoices.append(amt)
                    inv.append(("billing %s: deposit invoiced on Agreement Date" % eid,
                                _B(ed == AGREEMENT_DATE)))
                    inv.append(("billing %s: deposit amount" % eid,
                                z3.IntVal(amt) == z3.IntVal(DEPOSIT_AMOUNT)))
                else:
                    dep_neg.append(amt)
                    deposit_credits.append(amt)
            else:
                inv.append(("billing %s: item kind not allowed by contract (%s/%s)"
                            % (eid, cat, it.get("component")), _B(False)))
        if dep_neg and not ms_items:
            inv.append(("billing %s: deposit credit only against a milestone invoice" % eid,
                        _B(False)))
        if ms_items:
            due = [MILESTONES[m][0] - credit.get(m, 0) for m, _ in ms_items]
            inv.append(("billing %s: milestone invoice net of deposit credit" % eid,
                        _S([a for _, a in ms_items] + dep_neg) == _S(due)))

    for m in MILESTONES:
        inv.append(("milestone %s billed exactly once when accepted" % m,
                    z3.IntVal(milestone_count[m]) == z3.IntVal(1 if m in accepted else 0)))

    inv.append(("deposit invoiced exactly once",
                z3.IntVal(len(deposit_invoices)) ==
                z3.IntVal(1 if as_of >= AGREEMENT_DATE else 0)))
    inv.append(("deposit credits do not exceed deposit",
                _S([-c for c in deposit_credits]) <= z3.IntVal(DEPOSIT_AMOUNT)))
    inv.append(("deposit credits equal credit due on accepted milestones (or none if netted)",
                z3.Or(_S([-c for c in deposit_credits]) == _S(list(credit.values())),
                      _S([-c for c in deposit_credits]) == z3.IntVal(0),
                      _S([-c for c in deposit_credits]) <= _S(list(credit.values())))))
    inv.append(("cumulative billing within fixed fee",
                _S(total_billed) <= z3.IntVal(fee_now)))

    # ---------------- recognition ---------------------------------------
    old_lines = [(_dict(l), False) for l in _list(ledger.get("recognition"))]
    new_lines = [(_dict(l), True) for l in _list(post.get("recognition"))]
    lines = old_lines + new_lines
    ids = [l.get("id") for l, _ in lines]
    inv.append(("unique recognition line ids",
                _B(all(isinstance(i, str) for i in ids) and len(set(ids)) == len(ids))))
    by_id = {}
    for l, _ in lines:
        if isinstance(l.get("id"), str) and l.get("id") not in by_id:
            by_id[l.get("id")] = l

    net_by_key = {}
    reversed_count = {}
    all_amounts = []
    for l, is_new in lines:
        lid = l.get("id")
        src = _dict(l.get("source"))
        st = src.get("type")
        amt = _int(l.get("amount"))
        if amt is None:
            bad.append("recognition amount")
            amt = 0
        all_amounts.append(amt)
        if is_new:
            inv.append(("recognition %s in posting period" % lid, _B(l.get("period") == period)))
        if st == "milestone":
            m = src.get("milestone")
            key = ("milestone", m)
            if is_new:
                inv.append(("recognition %s: milestone known and accepted" % lid,
                            _B(m in MILESTONES and m in accepted)))
                if m in MILESTONES:
                    inv.append(("recognition %s: full milestone amount" % lid,
                                z3.IntVal(amt) == z3.IntVal(MILESTONES[m][0])))
                    if m in accepted:
                        acc_p = "%04d-%02d" % (accepted[m].year, accepted[m].month)
                        inv.append(("recognition %s: not before acceptance month" % lid,
                                    _B(isinstance(l.get("period"), str) and l.get("period") >= acc_p)))
        elif st == "reversal":
            rid = src.get("reverses")
            orig = by_id.get(rid) if isinstance(rid, str) else None
            ok = orig is not None and rid != lid
            osrc = _dict(orig.get("source")) if orig else {}
            oamt = _int(orig.get("amount")) if orig else None
            if is_new:
                inv.append(("reversal %s references an existing line" % lid, _B(ok)))
                inv.append(("reversal %s not of a reversal" % lid, _B(osrc.get("type") != "reversal")))
                inv.append(("reversal %s has a reason" % lid,
                            _B(isinstance(src.get("reason"), str) and src.get("reason").strip() != "")))
                inv.append(("reversal %s amount negates original" % lid,
                            z3.IntVal(amt) == z3.IntVal(-(oamt if oamt is not None else 0) if ok else 1)))
            if ok:
                reversed_count[rid] = reversed_count.get(rid, 0) + 1
                ot = osrc.get("type")
                key = ("milestone", osrc.get("milestone")) if ot == "milestone" else ("other", ot)
            else:
                key = ("other", "bad_reversal")
        else:
            key = ("other", st)
            if is_new:
                inv.append(("recognition %s: source type not allowed by contract (%s)" % (lid, st),
                            _B(False)))
        net_by_key.setdefault(key, []).append(amt)

    for rid, c in reversed_count.items():
        inv.append(("line %s reversed at most once" % rid, _B(c <= 1)))

    for m, (amt, _) in MILESTONES.items():
        expected = amt if m in accepted else 0
        inv.append(("milestone %s revenue equals amount earned on acceptance" % m,
                    _S(net_by_key.get(("milestone", m), [])) == z3.IntVal(expected)))
    for key, vals in net_by_key.items():
        if key[0] == "milestone" and key[1] in MILESTONES:
            continue
        inv.append(("no revenue for unsupported source %s" % (key[1],),
                    _S(vals) == z3.IntVal(0)))

    inv.append(("cumulative revenue within transaction price",
                _S(all_amounts) <= z3.IntVal(fee_now)))
    inv.append(("cumulative revenue not negative", _S(all_amounts) >= z3.IntVal(0)))

    inv.append(("well-formed entries", _B(not bad)))
    return {"invariants": inv, "unknown": []}
