import datetime
import calendar
from collections import defaultdict

import z3

# ---- Contract figures (integer cents / quarter-hours) ----
FEE_CENTS = 560000                 # $5,600 monthly retainer
INCLUDED_HOURS_PER_MONTH = 40
INCLUDED_Q_PER_MONTH = INCLUDED_HOURS_PER_MONTH * 4          # 160 quarter-hours
QUARTER_INCLUDED_Q = 3 * INCLUDED_Q_PER_MONTH                # 480 quarter-hours
TERM_START = datetime.date(2025, 12, 1)
TERM_END_ORIGINAL = datetime.date(2026, 8, 31)
TERM_END_CO1 = datetime.date(2026, 11, 30)                   # Change Order No. 1
CO1_EFFECTIVE = datetime.date(2026, 6, 1)
RATE_ORIGINAL = 17500              # $175/hour, cents
RATE_CO1 = 19000                   # $190/hour, cents, from CO1 effective date
ALLOWED_COMPONENTS = {"retainer_fee", "true_up"}
ALLOWED_SOURCES = {"retainer_fee", "true_up", "reversal"}
ALLOWED_CATEGORY = "Miscellaneous Adjustment"

TERM_START_MI = TERM_START.year * 12 + TERM_START.month - 1


# ---- helpers ----
def _dict(x):
    return x if isinstance(x, dict) else {}


def _lst(x):
    return x if isinstance(x, list) else []


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _day(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ym(s):
    if not isinstance(s, str):
        return None
    parts = s.split("-")
    if len(parts) != 2:
        return None
    try:
        y, m = int(parts[0]), int(parts[1])
    except Exception:
        return None
    if not 1 <= m <= 12:
        return None
    return y * 12 + m - 1


def _mi(d):
    return d.year * 12 + d.month - 1


def _month_first(mi):
    y, m = divmod(mi, 12)
    return datetime.date(y, m + 1, 1)


def _month_last(mi):
    y, m = divmod(mi, 12)
    return datetime.date(y, m + 1, calendar.monthrange(y, m + 1)[1])


def _term_end(as_of):
    return TERM_END_CO1 if as_of >= CO1_EFFECTIVE else TERM_END_ORIGINAL


def _rate_for(d):
    return RATE_CO1 if d >= CO1_EFFECTIVE else RATE_ORIGINAL


def _eqv(actual, expected):
    return z3.IntVal(int(actual)) == z3.IntVal(int(expected))


def _conj(items):
    items = list(items)
    if not items:
        return z3.BoolVal(True)
    return z3.And(*items)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    unknown = []

    as_of = _day(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))],
                "unknown": []}

    post = _dict(action.get("post"))
    events = _lst(ledger.get("billing_events")) + _lst(post.get("billing_events"))
    lines = _lst(ledger.get("recognition")) + _lst(post.get("recognition"))
    bad_kind = sum(1 for e in events if not isinstance(e, dict))
    bad_kind += sum(1 for l in lines if not isinstance(l, dict))
    events = [e for e in events if isinstance(e, dict)]
    lines = [l for l in lines if isinstance(l, dict)]

    # ---- term, retainer months, contract quarters due by as_of ----
    term_end = _term_end(as_of)
    as_of_mi = _mi(as_of)
    term_end_mi = _mi(term_end)
    ret_months = list(range(TERM_START_MI, min(as_of_mi, term_end_mi) + 1))
    ret_set = set(ret_months)

    quarters = []
    for k in range(4):
        s = TERM_START_MI + 3 * k
        e = s + 2
        qend = _month_last(e)
        if e > term_end_mi or qend > as_of:
            continue
        quarters.append({"s": s, "e": e, "end": qend,
                         "start": _month_first(s), "iso": qend.isoformat()})
    due_isos = {q["iso"] for q in quarters}

    # ---- timecard hours by day ----
    days = []
    for tc in _lst(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        ws = _day(tc.get("week_start"))
        if ws is None:
            continue
        billable = tc.get("billable") is True
        status = tc.get("status")
        for i, h in enumerate(_lst(tc.get("hours_q"))[:7]):
            days.append((ws + datetime.timedelta(days=i), _i(h), status, billable))

    for q in quarters:
        appr = pend = nonb = 0
        for d, h, st, b in days:
            if q["start"] <= d <= q["end"] and d <= as_of:
                if st == "Approved" and b:
                    appr += h
                elif st == "Submitted" and b:
                    pend += h
                elif st == "Approved" and not b:
                    nonb += h
        overage = max(0, appr - QUARTER_INCLUDED_Q)
        rate = _rate_for(q["end"])
        q.update(used=appr, overage=overage, rate=rate,
                 amount=overage * rate // 4, pending=pend, nonb=nonb)

    # ---- billing events ----
    ret_items = defaultdict(list)
    tu_items = []
    bad_dates = 0
    ev_ids = []
    for ev in events:
        ev_ids.append(str(ev.get("id")) if ev.get("id") is not None else None)
        ed = _day(ev.get("date"))
        if ed is None or ed > as_of:
            bad_dates += 1
        for it in _lst(ev.get("items")):
            if not isinstance(it, dict):
                bad_kind += 1
                continue
            if it.get("category") != ALLOWED_CATEGORY:
                bad_kind += 1
                continue
            comp = it.get("component")
            if comp == "retainer_fee":
                ret_items[_ym(it.get("month"))].append((ed, it))
            elif comp == "true_up":
                tu_items.append((ed, it))
            else:
                bad_kind += 1

    dup = 0
    if ev_ids:
        dup += sum(1 for x in ev_ids if x is None or x == "None")
        valid = [x for x in ev_ids if x is not None and x != "None"]
        dup += len(valid) - len(set(valid))

    # ---- recognition lines ----
    line_ids = []
    lines_by_id = {}
    for l in lines:
        if l.get("id") is not None:
            line_ids.append(str(l.get("id")))
            lines_by_id.setdefault(str(l.get("id")), l)
        else:
            line_ids.append(None)
    dup += sum(1 for x in line_ids if x is None or x == "None")
    valid_lines = [x for x in line_ids if x is not None and x != "None"]
    dup += len(valid_lines) - len(set(valid_lines))

    def src_of(l):
        s = l.get("source")
        return s if isinstance(s, dict) else {}

    def key_of(l):
        s = src_of(l)
        t = s.get("type")
        if t == "retainer_fee":
            return ("R", _ym(s.get("month")))
        if t == "true_up":
            qe = _day(s.get("quarter_end"))
            return ("T", qe.isoformat() if qe else None)
        if t == "reversal":
            if s.get("reverses") is None:
                return None
            tgt = lines_by_id.get(str(s.get("reverses")))
            if tgt is None or tgt is l or src_of(tgt).get("type") == "reversal":
                return None
            return key_of(tgt)
        return None

    net = defaultdict(int)
    seen_keys = set()
    revtot = defaultdict(int)
    bad_rev = 0
    bad_period = 0
    for l in lines:
        s = src_of(l)
        t = s.get("type")
        amt = _i(l.get("amount"))
        if t not in ALLOWED_SOURCES:
            bad_kind += 1
            continue
        p = _ym(l.get("period"))
        if p is None or p > as_of_mi:
            bad_period += 1
        if t == "reversal":
            key = key_of(l)
            reason = s.get("reason")
            if key is None or amt >= 0 or not isinstance(reason, str) or not reason.strip():
                bad_rev += 1
                continue
            net[key] += amt
            seen_keys.add(key)
            revtot[str(s.get("reverses"))] += amt
        else:
            key = key_of(l)
            if t == "retainer_fee" and p != _ym(s.get("month")):
                bad_period += 1
            if t == "true_up":
                qe = _day(s.get("quarter_end"))
                if qe is None or p != _mi(qe):
                    bad_period += 1
            if key is not None:
                seen_keys.add(key)
            net[key] += amt

    for tid, tot in revtot.items():
        tgt = lines_by_id.get(tid)
        if tgt is None or _i(tgt.get("amount")) + tot < 0:
            bad_rev += 1

    # ---- retainer checks ----
    ret_bill_checks = []
    for m in ret_months:
        items = ret_items.get(m, [])
        total = sum(_i(it.get("amount")) for _, it in items)
        date_ok = all(ed == _month_first(m) and _ym(it.get("month")) == m
                      for ed, it in items)
        ret_bill_checks.append(_eqv(len(items), 1))
        ret_bill_checks.append(_eqv(total, FEE_CENTS))
        ret_bill_checks.append(_eqv(1 if date_ok else 0, 1))
    extra_ret_bill = sum(len(v) for k, v in ret_items.items() if k not in ret_set)
    ret_bill_checks.append(_eqv(extra_ret_bill, 0))

    ret_rec_checks = [_eqv(net[("R", m)], FEE_CENTS) for m in ret_months]
    extra_ret_rec = sum(1 for k in seen_keys if k[0] == "R" and k[1] not in ret_set)
    ret_rec_checks.append(_eqv(extra_ret_rec, 0))

    # ---- true-up checks ----
    tu_bill_checks = []
    for q in quarters:
        its = [(ed, it) for ed, it in tu_items if _day(it.get("quarter_end")) == q["end"]]
        total_amt = sum(_i(it.get("amount")) for _, it in its)
        total_hrs = sum(_i(it.get("hours_q")) for _, it in its)
        bad_items = 0
        for ed, it in its:
            r = _i(it.get("rate"))
            a = _i(it.get("amount"))
            h = _i(it.get("hours_q"))
            if r != q["rate"] or a * 4 != h * r or ed != q["end"]:
                bad_items += 1
        tu_bill_checks.append(_eqv(total_amt, q["amount"]))
        tu_bill_checks.append(_eqv(total_hrs, q["overage"]))
        tu_bill_checks.append(_eqv(bad_items, 0))
    extra_tu_bill = sum(1 for _, it in tu_items
                        if (_day(it.get("quarter_end")) is None
                            or _day(it.get("quarter_end")).isoformat() not in due_isos))
    tu_bill_checks.append(_eqv(extra_tu_bill, 0))

    tu_rec_checks = [_eqv(net[("T", q["iso"])], q["amount"]) for q in quarters]
    extra_tu_rec = sum(1 for k in seen_keys if k[0] == "T" and k[1] not in due_isos)
    tu_rec_checks.append(_eqv(extra_tu_rec, 0))

    # ---- unknowns: judgments the contract leaves open, no decision recorded ----
    for q in quarters:
        if q["pending"] > 0:
            unknown.append(
                f"quarter ending {q['iso']}: submitted but unapproved billable time "
                f"({q['pending']} quarter-hours); contract does not say whether it counts as used")
        if q["nonb"] > 0:
            unknown.append(
                f"quarter ending {q['iso']}: approved non-billable time "
                f"({q['nonb']} quarter-hours); contract does not say whether it counts toward included hours")

    invariants = [
        ("entries_are_contract_kinds", _eqv(bad_kind, 0)),
        ("entry_ids_present_and_unique", _eqv(dup, 0)),
        ("dates_not_after_as_of_and_well_formed", _eqv(bad_dates + bad_period, 0)),
        ("retainer_billed_once_per_month_at_fee", _conj(ret_bill_checks)),
        ("retainer_recognised_per_month_at_fee", _conj(ret_rec_checks)),
        ("trueup_billed_per_quarter_per_contract", _conj(tu_bill_checks)),
        ("trueup_recognised_per_quarter_per_contract", _conj(tu_rec_checks)),
        ("reversals_explicit_and_within_original", _eqv(bad_rev, 0)),
    ]

    return {"invariants": invariants, "unknown": unknown}
