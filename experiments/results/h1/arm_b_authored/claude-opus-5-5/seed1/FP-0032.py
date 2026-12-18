import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), ERP Financials Migration
# Halcyon Wharf Partners, LLC (Provider) / Marlowe & Tate Retail Group, Inc. (Client)
# ---------------------------------------------------------------------------
AGREEMENT_DATE = "2026-05-07"
TERM_START = "2026-05-18"
TERM_END_BASE = "2026-09-21"
CO2_EFFECTIVE = "2026-07-29"          # CO-2: Term extended, M3 target date moved
TERM_END_CO2 = "2026-10-30"

# Milestone Amounts in cents. Base SOW Exhibit A.
BASE_AMOUNTS = {"M1": 10600000, "M2": 10600000, "M3": 7000000}
BASE_FIXED_FEE = 28200000
# CO-1 (effective 2026-06-22): M1 -> $113,500, M3 -> $62,500, new M4 $45,000.
CO1_EFFECTIVE = "2026-06-22"
CO1_AMOUNTS = {"M1": 11350000, "M2": 10600000, "M3": 6250000, "M4": 4500000}
CO1_FIXED_FEE = 32700000

ALLOWED_BILLING_CATEGORIES = {"Milestone"}
ALLOWED_REC_SOURCES = {"milestone", "reversal"}


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def _period(s):
    try:
        s = str(s)
        if len(s) != 7 or s[4] != "-":
            return None
        y, m = int(s[:4]), int(s[5:])
        if not (1 <= m <= 12):
            return None
        return (y, m)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return 0, False
    return x, True


def _milestone_amount(m, approval_date):
    """Milestone Amount in force at the date the milestone is accepted and earned (s.4.2)."""
    if approval_date is None:
        return None
    if approval_date.isoformat() >= CO1_EFFECTIVE:
        return CO1_AMOUNTS.get(m)
    return BASE_AMOUNTS.get(m)


def _term_end(d):
    if d.isoformat() >= CO2_EFFECTIVE:
        return TERM_END_CO2
    return TERM_END_BASE


def _B(b):
    return z3.BoolVal(bool(b))


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _le(a, b):
    return z3.IntVal(int(a)) <= z3.IntVal(int(b))


def _all(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    unknown = []

    as_of = _date(action.get("as_of"))
    inv = []
    inv.append(("as_of is a valid date", _B(as_of is not None)))
    as_of_ord = as_of.toordinal() if as_of else 0
    as_of_period = (as_of.year, as_of.month) if as_of else (0, 0)

    # ---------------- approvals (customer written acceptance) ----------------
    approvals = {}
    for a in _list(history.get("approvals")):
        a = _dict(a)
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if not isinstance(m, str) or d is None or as_of is None or d > as_of:
            continue
        if m not in approvals or d < approvals[m]:
            approvals[m] = d

    earned = {}  # milestone -> (approval date, amount)
    for m, d in approvals.items():
        amt = _milestone_amount(m, d)
        if amt is not None:
            earned[m] = (d, amt)

    for m, (d, amt) in earned.items():
        if d.isoformat() > _term_end(d) or d.isoformat() < TERM_START:
            unknown.append("Milestone %s accepted on %s, outside the Term; whether it is "
                           "payable/earned needs a person's decision" % (m, d.isoformat()))

    # ---------------- billing events ----------------
    events = [(_dict(e), False) for e in _list(ledger.get("billing_events"))] + \
             [(_dict(e), True) for e in _list(post.get("billing_events"))]

    be_ids = []
    cat_ok, ms_ok, amt_ok, date_ok, int_ok = [], [], [], [], []
    billed = {}
    for e, is_new in events:
        eid = e.get("id")
        be_ids.append(eid)
        ed = _date(e.get("date"))
        date_ok.append(_B(ed is not None))
        if ed is not None:
            date_ok.append(_le(ed.toordinal(), as_of_ord))
        items = e.get("items")
        if not isinstance(items, list):
            int_ok.append(_B(False))
            items = []
        for it in items:
            it = _dict(it)
            cat = it.get("category")
            cat_ok.append(_B(cat in ALLOWED_BILLING_CATEGORIES))
            if cat != "Milestone":
                continue
            m = it.get("milestone")
            a, ok = _int(it.get("amount"))
            int_ok.append(_B(ok))
            if m not in earned:
                ms_ok.append(_B(False))
                continue
            ad, mamt = earned[m]
            # invoice only after written acceptance (s.4.3)
            if ed is not None:
                ms_ok.append(_le(ad.toordinal(), ed.toordinal()))
            amt_ok.append(_eq(a, mamt))
            billed[m] = billed.get(m, 0) + a

    inv.append(("billing: only milestone invoices allowed (fixed fee)", _all(cat_ok)))
    inv.append(("billing: amounts are integer cents", _all(int_ok)))
    inv.append(("billing: invoice dated on/before as_of", _all(date_ok)))
    inv.append(("billing: milestone accepted in writing before invoicing", _all(ms_ok)))
    inv.append(("billing: invoice equals Milestone Amount in force at acceptance", _all(amt_ok)))
    uniq_be = all(isinstance(i, str) and i for i in be_ids) and len(set(be_ids)) == len(be_ids)
    inv.append(("billing: unique billing event ids", _B(uniq_be)))

    # ---------------- recognition ----------------
    lines = [(_dict(r), False) for r in _list(ledger.get("recognition"))] + \
            [(_dict(r), True) for r in _list(post.get("recognition"))]

    rec_ids = [r.get("id") for r, _ in lines]
    uniq_rt = all(isinstance(i, str) and i for i in rec_ids) and len(set(rec_ids)) == len(rec_ids)
    inv.append(("recognition: unique line ids", _B(uniq_rt)))
    by_id = {}
    for r, _ in lines:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    src_ok, rms_ok, ramt_ok, rper_ok, rint_ok, rev_ok = [], [], [], [], [], []
    recognized = {}
    reversed_targets = []
    for r, is_new in lines:
        src = _dict(r.get("source"))
        st = src.get("type")
        src_ok.append(_B(st in ALLOWED_REC_SOURCES))
        a, ok = _int(r.get("amount"))
        rint_ok.append(_B(ok))
        p = _period(r.get("period"))
        rper_ok.append(_B(p is not None))
        if p is not None:
            rper_ok.append(_le(p[0] * 12 + p[1], as_of_period[0] * 12 + as_of_period[1]))
        if st == "milestone":
            m = src.get("milestone")
            if m not in earned:
                rms_ok.append(_B(False))
                continue
            ad, mamt = earned[m]
            if p is not None:
                # earned on written acceptance: recognise in the month of acceptance
                rper_ok.append(_eq(p[0] * 12 + p[1], ad.year * 12 + ad.month))
            ramt_ok.append(_eq(a, mamt))
            recognized[m] = recognized.get(m, 0) + a
        elif st == "reversal":
            tid = src.get("reverses")
            reason = src.get("reason")
            tgt = by_id.get(tid) if isinstance(tid, str) else None
            tsrc = _dict(tgt.get("source")) if tgt else {}
            good = (tgt is not None and tgt is not r and tsrc.get("type") == "milestone"
                    and isinstance(reason, str) and reason.strip() != "")
            rev_ok.append(_B(good))
            if not good:
                continue
            ta, tok = _int(tgt.get("amount"))
            rev_ok.append(_eq(a, -ta))
            reversed_targets.append(tid)
            m = tsrc.get("milestone")
            recognized[m] = recognized.get(m, 0) + a
    rev_ok.append(_B(len(set(reversed_targets)) == len(reversed_targets)))

    inv.append(("recognition: only milestone revenue or explicit reversals", _all(src_ok)))
    inv.append(("recognition: amounts are integer cents", _all(rint_ok)))
    inv.append(("recognition: valid period not after as_of; milestone in acceptance month",
                _all(rper_ok)))
    inv.append(("recognition: milestone accepted in writing before revenue", _all(rms_ok)))
    inv.append(("recognition: amount equals Milestone Amount in force at acceptance",
                _all(ramt_ok)))
    inv.append(("recognition: reversals explicit, supported, exact and not repeated",
                _all(rev_ok)))

    # ---------------- cumulative / completeness ----------------
    cap_ok, bill_full, rec_full = [], [], []
    all_ms = set(billed) | set(recognized) | set(earned)
    for m in sorted(all_ms, key=str):
        mamt = earned[m][1] if m in earned else 0
        cap_ok.append(_le(billed.get(m, 0), mamt))
        cap_ok.append(_le(recognized.get(m, 0), mamt))
        cap_ok.append(_le(0, recognized.get(m, 0)))
        if m in earned:
            bill_full.append(_eq(billed.get(m, 0), mamt))
            rec_full.append(_eq(recognized.get(m, 0), mamt))
    total_rec = sum(recognized.values())
    fee_cap = CO1_FIXED_FEE if (as_of and as_of.isoformat() >= CO1_EFFECTIVE) else BASE_FIXED_FEE
    cap_ok.append(_le(total_rec, fee_cap))
    inv.append(("cumulative: no milestone billed/recognised beyond its amount; total within Fixed Fee",
                _all(cap_ok)))
    inv.append(("completeness: every accepted milestone invoiced exactly once", _all(bill_full)))
    inv.append(("completeness: every accepted milestone recognised exactly once", _all(rec_full)))

    return {"invariants": inv, "unknown": unknown}
