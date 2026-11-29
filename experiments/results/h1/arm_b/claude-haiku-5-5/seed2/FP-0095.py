import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract figures (integer cents) ----
ORIGINAL_FEE_CENTS = 31600000
HOLDBACK_PERCENT = 15
BASE_MILESTONES = {
    "M1": 5350000,
    "M2": 3200000,
    "M3": 4300000,
    "M4": 4300000,
    "M5": 3200000,
    "M6": 6510000,
}
CO1_EFFECTIVE = "2026-04-27"
CO1_MILESTONE = "M7"
CO1_MILESTONE_AMOUNT = 6205000
CO1_FEE_INCREASE = 7300000
TERM_START = "2025-11-24"
TERM_END = "2026-08-04"
SUBSTANTIAL_MS = "M6"
ALLOWED_MISC = {"holdback_release"}
ALLOWED_SOURCES = {"milestone", "holdback", "reversal"}


def _is_dict(x):
    return isinstance(x, dict)


def _list(x):
    return x if isinstance(x, list) else []


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return 0


def _valid_date(s):
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        datetime.datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _valid_period(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return False
    y, m = s[:4], s[5:]
    return y.isdigit() and m.isdigit() and 1 <= int(m) <= 12


def _schedule(as_of):
    ms = dict(BASE_MILESTONES)
    fee = ORIGINAL_FEE_CENTS
    if as_of >= CO1_EFFECTIVE:
        ms[CO1_MILESTONE] = CO1_MILESTONE_AMOUNT
        fee += CO1_FEE_INCREASE
    hold = fee * HOLDBACK_PERCENT // 100
    return ms, hold, fee


def _eq(a, b):
    return z3.IntVal(a) == z3.IntVal(b)


def _le(a, b):
    return z3.IntVal(a) <= z3.IntVal(b)


def _b(v):
    return z3.BoolVal(bool(v))


def _all(conds):
    return z3.And(conds) if conds else z3.BoolVal(True)


def check(history: dict, ledger: dict, action: dict) -> dict:
    unknown = []
    history = history if _is_dict(history) else {}
    ledger = ledger if _is_dict(ledger) else {}
    action = action if _is_dict(action) else {}
    as_of = _s(action.get("as_of"))
    as_of_ok = _valid_date(as_of)
    post = action.get("post") if _is_dict(action.get("post")) else {}

    ms, hold, fee = _schedule(as_of if as_of_ok else "")

    # Valid, dated-on-or-before-as_of acceptances
    approved = {}
    for a in _list(history.get("approvals")):
        if not _is_dict(a):
            continue
        m = _s(a.get("milestone"))
        d = _s(a.get("actual_date"))
        if not _valid_date(d) or not as_of_ok or d > as_of:
            continue
        if m not in ms:
            continue
        if m == CO1_MILESTONE and d < CO1_EFFECTIVE:
            continue
        if m not in approved or d < approved[m]:
            approved[m] = d

    missing = [m for m in ms if m not in approved]
    final = None if missing else max(approved[m] for m in ms)

    # Gather lines with provenance flag (is_post)
    non_dict = 0
    events = []  # (event, is_post)
    for is_post, src in ((False, ledger), (True, post)):
        raw_events = _list(src.get("billing_events"))
        for ev in raw_events:
            if _is_dict(ev):
                events.append((ev, is_post))
            else:
                non_dict += 1
    recs = []  # (line, is_post)
    for is_post, src in ((False, ledger), (True, post)):
        raw_recs = _list(src.get("recognition"))
        for ln in raw_recs:
            if _is_dict(ln):
                recs.append((ln, is_post))
            else:
                non_dict += 1

    bill_items = []  # (event_date, item, is_post)
    for ev, is_post in events:
        d = _s(ev.get("date"))
        for it in _list(ev.get("items")):
            if _is_dict(it):
                bill_items.append((d, it, is_post))
            else:
                non_dict += 1

    # ---- Unsupported items / sources ----
    unsupported = non_dict
    for d, it, _p in bill_items:
        cat = _s(it.get("category"))
        if cat == "Milestone":
            continue
        if cat == "Miscellaneous Adjustment" and _s(it.get("component")) in ALLOWED_MISC:
            continue
        unsupported += 1
    for ln, _p in recs:
        if _s(ln.get("source", {}).get("type") if _is_dict(ln.get("source")) else "") not in ALLOWED_SOURCES:
            unsupported += 1

    # ---- Dates ----
    date_conds = []
    for ev, _p in events:
        d = _s(ev.get("date"))
        date_conds.append(_b(_valid_date(d) and as_of_ok and TERM_START <= d <= as_of))
    for ln, _p in recs:
        p = _s(ln.get("period"))
        date_conds.append(_b(
            _valid_period(p) and as_of_ok
            and TERM_START[:7] <= p <= as_of[:7]
            and p <= TERM_END[:7]
        ))

    # ---- Unique ids ----
    ids = [_s(ev.get("id")) for ev, _p in events] + [_s(ln.get("id")) for ln, _p in recs]
    dup = len(ids) - len(set(ids))

    # ---- Milestone billing ----
    ms_amt_conds = []
    ms_timing_conds = []
    mcount = collections.Counter()
    m6_unknown = False
    for d, it, is_post in bill_items:
        if _s(it.get("category")) != "Milestone":
            continue
        m = _s(it.get("milestone"))
        amt = _i(it.get("amount"))
        mcount[m] += 1
        if m in ms:
            ms_amt_conds.append(_eq(amt, ms[m]))
        else:
            ms_amt_conds.append(_b(False))
        acc = approved.get(m)
        if acc is None:
            if m == SUBSTANTIAL_MS and is_post:
                m6_unknown = True
            else:
                ms_timing_conds.append(_b(False))
        else:
            ms_timing_conds.append(_b(_valid_date(d) and acc <= d))
    ms_count_conds = [_le(c, 1) for c in mcount.values()]

    # ---- Holdback billing ----
    hold_items = []
    for d, it, is_post in bill_items:
        if _s(it.get("category")) == "Miscellaneous Adjustment" and \
                _s(it.get("component")) == "holdback_release":
            hold_items.append((d, it, is_post))
    hold_conds = [_le(len(hold_items), 1)]
    hold_timing_conds = []
    hold_amt_conds = []
    holdback_unknown = False
    for d, it, is_post in hold_items:
        hold_amt_conds.append(_eq(_i(it.get("amount")), hold))
        if final is None:
            if missing == [SUBSTANTIAL_MS] and is_post:
                holdback_unknown = True
            else:
                hold_timing_conds.append(_b(False))
        else:
            hold_timing_conds.append(_b(_valid_date(d) and final <= d))

    # ---- Recognition ----
    id_map = {}
    for ln, _p in recs:
        if _s(ln.get("source", {}).get("type") if _is_dict(ln.get("source")) else "") == "reversal":
            continue
        id_map.setdefault(_s(ln.get("id")), ln)

    def src_type(ln):
        s = ln.get("source")
        return _s(s.get("type")) if _is_dict(s) else ""

    def key_of(ln):
        t = src_type(ln)
        if t == "milestone":
            s = ln.get("source")
            return ("milestone", _s(s.get("milestone")))
        if t == "holdback":
            return ("holdback",)
        return ("other", _s(ln.get("id")))

    net = collections.Counter()
    nonrev = collections.Counter()
    revs = collections.Counter()
    rev_target_count = collections.Counter()
    rec_conds = []
    rec_timing_conds = []
    rec_amt_conds = []
    rec_total = 0
    rec_unknown = False

    for ln, is_post in recs:
        t = src_type(ln)
        amt = _i(ln.get("amount"))
        rec_total += amt
        if t == "reversal":
            target = _s(ln.get("reverses"))
            reason = _s(ln.get("reason")).strip()
            rev_target_count[target] += 1
            tgt = id_map.get(target)
            rec_conds.append(_b(tgt is not None))
            if tgt is not None:
                rec_conds.append(_eq(amt, -_i(tgt.get("amount"))))
                k = key_of(tgt)
                net[k] += amt
                revs[k] += 1
            rec_conds.append(_b(len(reason) > 0))
            continue
        k = key_of(ln)
        nonrev[k] += 1
        net[k] += amt
        p = _s(ln.get("period"))
        if t == "milestone":
            m = key_of(ln)[1]
            if m in ms:
                rec_amt_conds.append(_eq(amt, ms[m]))
            else:
                rec_amt_conds.append(_b(False))
            acc = approved.get(m)
            if acc is None:
                if m == SUBSTANTIAL_MS and is_post:
                    rec_unknown = True
                else:
                    rec_timing_conds.append(_b(False))
            else:
                rec_timing_conds.append(_b(_valid_period(p) and acc[:7] <= p))
        elif t == "holdback":
            rec_amt_conds.append(_eq(amt, hold))
            if final is None:
                if missing == [SUBSTANTIAL_MS] and is_post:
                    rec_unknown = True
                else:
                    rec_timing_conds.append(_b(False))
            else:
                rec_timing_conds.append(_b(_valid_period(p) and final[:7] <= p))
        else:
            rec_conds.append(_b(False))

    rev_once = [_le(c, 1) for c in rev_target_count.values()]
    key_conds = []
    for k in nonrev:
        key_conds.append(_le(nonrev[k], 1 + revs[k]))
        if k[0] == "milestone":
            exp = ms.get(k[1], 0)
            key_conds.append(z3.Or(_eq(net[k], 0), _eq(net[k], exp)))
        elif k[0] == "holdback":
            key_conds.append(z3.Or(_eq(net[k], 0), _eq(net[k], hold)))
        else:
            key_conds.append(_b(False))

    bill_total = sum(_i(it.get("amount")) for _d, it, _p in bill_items)

    # ---- Unknowns ----
    if m6_unknown or rec_unknown:
        unknown.append("M6 is accepted by deemed substantial completion, a Client determination; "
                       "no written approval or determination is recorded")
    if holdback_unknown:
        unknown.append("Holdback depends on final acceptance including M6, which is accepted only "
                       "by Client determination not recorded")

    known_amounts = set(ms.values()) | {hold, fee}
    posted_amounts = [_i(it.get("amount")) for _d, it, p in bill_items if p]
    posted_amounts += [_i(ln.get("amount")) for ln, p in recs if p]
    for det in _list(history.get("determinations")):
        if not _is_dict(det):
            continue
        amt = det.get("amount")
        if det.get("granted") is True and isinstance(amt, int) and not isinstance(amt, bool) \
                and amt > 0 and amt not in known_amounts and amt in posted_amounts:
            unknown.append("Posting uses an amount from determination %s; the SOW has no clause "
                           "supporting that judgment" % _s(det.get("judgment")))

    invariants = [
        ("dates_within_term_and_as_of", _all(date_conds)),
        ("unique_ids", _eq(dup, 0)),
        ("only_contract_items_and_sources", _eq(unsupported, 0)),
        ("milestone_billed_at_schedule_amount", _all(ms_amt_conds)),
        ("milestone_billed_once", _all(ms_count_conds)),
        ("milestone_billed_after_acceptance", _all(ms_timing_conds)),
        ("holdback_billed_once", _all(hold_conds)),
        ("holdback_billed_at_schedule_amount", _all(hold_amt_conds)),
        ("holdback_billed_after_final_acceptance", _all(hold_timing_conds)),
        ("milestone_recognised_at_schedule_amount", _all(rec_amt_conds)),
        ("milestone_recognised_after_acceptance", _all(rec_timing_conds)),
        ("reversals_explicit_and_supported", _all(rec_conds + rev_once)),
        ("single_recognition_per_source_net", _all(key_conds)),
        ("recognition_non_negative_total", _le(0, rec_total)),
        ("cumulative_recognition_within_fee", _le(rec_total, fee)),
        ("cumulative_billing_within_fee", _le(bill_total, fee)),
    ]

    seen = set()
    unique_unknown = []
    for u in unknown:
        if u not in seen:
            seen.add(u)
            unique_unknown.append(u)

    return {"invariants": invariants, "unknown": unique_unknown}
