import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract constants (Statement of Work, fixed fee; integer cents) ----
TERM_START = "2025-12-29"
TERM_END = "2026-06-22"
FIXED_FEE = 84300000            # $843,000
HOLDBACK = 4215000              # $42,150 = 5% of fixed fee
MILESTONES = {                  # milestone: (target date, amount in cents)
    "M1": ("2026-02-20", 21100000),   # $211,000
    "M2": ("2026-03-27", 12650000),   # $126,500
    "M3": ("2026-04-27", 21100000),   # $211,000
    "M4": ("2026-06-08", 25235000),   # $252,350
}
MS_ORDER = ["M1", "M2", "M3", "M4"]
LATE_GRACE_DAYS = 10            # credit applies only beyond 10 days
LATE_WEEK_PERMILLE = 5          # 0.50% per full week (5 per 1000)
LATE_MAX_WEEKS = 20             # cap of 10% = 20 weeks at 0.50%
RECOG_SOURCES = ("milestone", "holdback", "reversal")


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_ms(x):
    return isinstance(x, str) and x in MILESTONES


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _ym(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    a, b = s[:4], s[5:]
    if not (a.isdigit() and b.isdigit()):
        return None
    y, m = int(a), int(b)
    if not (1 <= m <= 12):
        return None
    return (y, m)


def _dicts(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _src(ln):
    s = ln.get("source")
    return s if isinstance(s, dict) else {}


def _src_type(ln):
    return _src(ln).get("type")


def _net(ms, appr_date):
    """Milestone amount after the Late Delivery Credit (integer cents)."""
    target = _d(MILESTONES[ms][0])
    base = MILESTONES[ms][1]
    days = (appr_date - target).days
    if days <= LATE_GRACE_DAYS:
        weeks = 0
    else:
        weeks = min((days - LATE_GRACE_DAYS) // 7, LATE_MAX_WEEKS)
    return base - (base * LATE_WEEK_PERMILLE * weeks) // 1000


def _eqv(a, b):
    if not (_is_int(a) and _is_int(b)):
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _AND(xs):
    return z3.And(list(xs) + [z3.BoolVal(True)])


def _SUM(xs):
    return functools.reduce(lambda a, b: a + b, xs, z3.IntVal(0))


def check(history: dict, ledger: dict, action: dict) -> dict:
    H = history if isinstance(history, dict) else {}
    L = ledger if isinstance(ledger, dict) else {}
    A = action if isinstance(action, dict) else {}
    P = A.get("post") if isinstance(A.get("post"), dict) else {}
    as_of = _d(A.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))], "unknown": []}
    as_of_m = (as_of.year, as_of.month)

    # ---- Combined ledger: prior postings plus the proposed ones ----
    events = _dicts(L.get("billing_events")) + _dicts(P.get("billing_events"))
    recs = _dicts(L.get("recognition")) + _dicts(P.get("recognition"))

    # Entry-kind check covers every raw item, including non-dict ones.
    kinds_ok = True
    raw_pairs = []
    for ev in events:
        its = ev.get("items")
        if not isinstance(its, list):
            kinds_ok = False
            continue
        for it in its:
            raw_pairs.append((ev, it))
            if not isinstance(it, dict):
                kinds_ok = False
                continue
            cat = it.get("category")
            if cat == "Milestone":
                continue
            if cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                continue
            kinds_ok = False
    for ln in recs:
        if _src_type(ln) not in RECOG_SOURCES or not isinstance(ln.get("source"), dict):
            kinds_ok = False

    pairs = [(ev, it) for ev, it in raw_pairs if isinstance(it, dict)]

    # ---- Facts from history, as of the action date ----
    appr = {}
    for a in _dicts(H.get("approvals")):
        ms = a.get("milestone")
        d = _d(a.get("actual_date"))
        if _is_ms(ms) and d is not None and d <= as_of:
            if ms not in appr or d < appr[ms]:
                appr[ms] = d
    net = {ms: (_net(ms, appr[ms]) if ms in appr else None) for ms in MS_ORDER}
    final = None
    if all(ms in appr for ms in MS_ORDER):
        final = max(appr[ms] for ms in MS_ORDER)
    final_m = (final.year, final.month) if final else None

    inv = []

    # 1. Only the entry kinds this SOW allows.
    inv.append(("entry kinds permitted by the SOW", z3.BoolVal(kinds_ok)))

    # 2. Unique ids.
    ev_ids = [repr(ev.get("id")) for ev in events]
    ln_ids = [repr(ln.get("id")) for ln in recs]
    inv.append(("billing event and recognition ids unique",
                z3.BoolVal(len(set(ev_ids)) == len(ev_ids) and len(set(ln_ids)) == len(ln_ids))))

    # 3. Billing dates on or before as_of.
    ev_dates_ok = all(_d(ev.get("date")) is not None and _d(ev.get("date")) <= as_of for ev in events)
    inv.append(("billing event dates not after as_of", z3.BoolVal(ev_dates_ok)))

    # 4. Milestone billing: once per milestone, exact net amount, not before acceptance.
    for ms in MS_ORDER:
        lst = [(ev, it) for ev, it in pairs
               if it.get("category") == "Milestone" and it.get("milestone") == ms]
        exprs = [z3.BoolVal(len(lst) <= 1)]
        for ev, it in lst:
            d_ev = _d(ev.get("date"))
            cond = (ms in appr) and d_ev is not None and d_ev >= appr.get(ms, as_of)
            exprs.append(_AND([z3.BoolVal(bool(cond)), _eqv(it.get("amount"), net[ms])]))
        inv.append((f"billing {ms} once, at accepted amount, after acceptance", _AND(exprs)))

    # 5. Holdback billing: once, exact amount, after final acceptance.
    hb = [(ev, it) for ev, it in pairs
          if it.get("category") == "Miscellaneous Adjustment"
          and it.get("component") == "holdback_release"]
    hb_exprs = [z3.BoolVal(len(hb) <= 1)]
    for ev, it in hb:
        d_ev = _d(ev.get("date"))
        cond = final is not None and d_ev is not None and d_ev >= final
        hb_exprs.append(_AND([z3.BoolVal(bool(cond)), _eqv(it.get("amount"), HOLDBACK)]))
    inv.append(("holdback billed once, at amount, after final acceptance", _AND(hb_exprs)))

    # 6. Total billed within the fixed fee.
    billed_amts = [z3.IntVal(it["amount"]) for _, it in pairs if _is_int(it.get("amount"))]
    inv.append(("total billing within fixed fee",
                _SUM(billed_amts) <= z3.IntVal(FIXED_FEE)))

    # 7. Recognition periods valid and not after as_of.
    per_ok = all(_ym(ln.get("period")) is not None and _ym(ln.get("period")) <= as_of_m for ln in recs)
    inv.append(("recognition periods valid and not after as_of", z3.BoolVal(per_ok)))

    # 8. Reversal lines: explicit, supported, exact, once.
    ids_nonrev = {}
    for ln in recs:
        if _src_type(ln) != "reversal":
            ids_nonrev.setdefault(repr(ln.get("id")), ln)
    rev_lines = [ln for ln in recs if _src_type(ln) == "reversal"]
    rev_count = collections.Counter(repr(_src(ln).get("reverses")) for ln in rev_lines)
    reversed_ids = set(rev_count.keys())

    rev_exprs = [z3.BoolVal(True)]
    for ln in rev_lines:
        s = _src(ln)
        tgt_id = s.get("reverses")
        tgt = ids_nonrev.get(repr(tgt_id))
        reason = s.get("reason")
        amt = ln.get("amount")
        per = _ym(ln.get("period"))
        cond = (tgt is not None
                and isinstance(reason, str) and reason.strip() != ""
                and _is_int(amt) and tgt is not None and _is_int(tgt.get("amount"))
                and per is not None and per <= as_of_m
                and rev_count[repr(tgt_id)] == 1)
        if cond:
            rev_exprs.append(_AND([z3.BoolVal(True),
                                   z3.IntVal(amt) == -z3.IntVal(tgt["amount"])]))
        else:
            rev_exprs.append(z3.BoolVal(False))
    inv.append(("reversals explicit, supported, exact and made once", _AND(rev_exprs)))

    def live(ln):
        return _src_type(ln) != "reversal" and repr(ln.get("id")) not in reversed_ids

    # 9. Milestone recognition.
    for ms in MS_ORDER:
        lines = [ln for ln in recs if _src_type(ln) == "milestone" and _src(ln).get("milestone") == ms]
        live_lines = [ln for ln in lines if live(ln)]
        exprs = [z3.BoolVal(len(live_lines) <= 1)]
        for ln in lines:
            per = _ym(ln.get("period"))
            cond = (ms in appr and per is not None
                    and per >= (appr[ms].year, appr[ms].month) and per <= as_of_m)
            exprs.append(_AND([z3.BoolVal(bool(cond)), _eqv(ln.get("amount"), net[ms])]))
        inv.append((f"{ms} recognised once, at accepted amount, not before acceptance", _AND(exprs)))

        live_amts = [z3.IntVal(ln["amount"]) for ln in live_lines if _is_int(ln.get("amount"))]
        if ms in appr:
            complete = _SUM(live_amts) == z3.IntVal(net[ms])
        else:
            complete = _SUM(live_amts) == z3.IntVal(0)
        inv.append((f"{ms} revenue complete on acceptance and nothing before", complete))

    # 10. Holdback recognition.
    hb_lines = [ln for ln in recs if _src_type(ln) == "holdback"]
    hb_live = [ln for ln in hb_lines if live(ln)]
    hr_exprs = [z3.BoolVal(len(hb_live) <= 1)]
    for ln in hb_lines:
        per = _ym(ln.get("period"))
        cond = (final_m is not None and per is not None
                and per >= final_m and per <= as_of_m)
        hr_exprs.append(_AND([z3.BoolVal(bool(cond)), _eqv(ln.get("amount"), HOLDBACK)]))
    inv.append(("holdback recognised once, at amount, after final acceptance", _AND(hr_exprs)))

    hb_live_amts = [z3.IntVal(ln["amount"]) for ln in hb_live if _is_int(ln.get("amount"))]
    if final is not None:
        hb_complete = _SUM(hb_live_amts) == z3.IntVal(HOLDBACK)
    else:
        hb_complete = _SUM(hb_live_amts) == z3.IntVal(0)
    inv.append(("holdback revenue complete on final acceptance and nothing before", hb_complete))

    # 11. Cumulative recognition within the fixed fee.
    rec_amts = [z3.IntVal(ln["amount"]) for ln in recs if _is_int(ln.get("amount"))]
    inv.append(("total recognition within fixed fee",
                _SUM(rec_amts) <= z3.IntVal(FIXED_FEE)))

    return {"invariants": inv, "unknown": []}
