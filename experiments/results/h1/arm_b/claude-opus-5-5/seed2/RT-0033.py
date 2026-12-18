import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Managed Analytics Support
# Provider: Meridian Ridge Solutions, LLC   Client: Coppermine Logistics, Inc.
# Agreement date 2026-06-23.  Change Order No. 1 signed 2026-10-29, effective 2026-11-01.
# ---------------------------------------------------------------------------
PROVIDER = "Meridian Ridge Solutions, LLC"
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2026, 7, 1)
TERM_END = datetime.date(2026, 12, 31)
TERM_MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]

BASE_FEE = 1200000            # $12,000 per month
BASE_INCLUDED_Q = 320         # 80 hours per month
CO1_EFFECTIVE_MONTH = "2026-11"
CO1_FEE = 1800000             # $18,000 per month from 2026-11-01
CO1_INCLUDED_Q = 480          # 120 hours per month from 2026-11-01
CARRY_CAP_Q = 80              # carried-forward balance never exceeds 20 hours
OVERAGE_RATE = 16000          # $160 per hour

# Contract Quarters: three-month periods from the start of the Term
QUARTERS = [
    ("2026-09-30", ["2026-07", "2026-08", "2026-09"]),
    ("2026-12-31", ["2026-10", "2026-11", "2026-12"]),
]
QUARTER_ENDS = [q for q, _ in QUARTERS]

ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _pdate(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _pmonth(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except Exception:
        return None
    if not (1 <= m <= 12):
        return None
    return y * 12 + (m - 1)


def _zsum(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    return z3.Sum(xs)


def _fee_inc(m):
    if m >= CO1_EFFECTIVE_MONTH:
        return CO1_FEE, CO1_INCLUDED_Q
    return BASE_FEE, BASE_INCLUDED_Q


def _first_of(m):
    return datetime.date(int(m[:4]), int(m[5:]), 1)


def _check(history, ledger, action):
    inv = []
    unknown = []
    I = z3.IntVal
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        return {"invariants": [("well_formed_action", F)], "unknown": []}

    as_of = _pdate(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("well_formed_as_of", F)], "unknown": []}
    asm = as_of.isoformat()[:7]
    asm_i = _pmonth(asm)

    post = action.get("post")
    if not isinstance(post, dict):
        post = {}

    def _lst(d, k):
        v = d.get(k)
        return v if isinstance(v, list) else []

    events = _lst(ledger, "billing_events") + _lst(post, "billing_events")
    recs = _lst(ledger, "recognition") + _lst(post, "recognition")

    malformed = []

    # ------------------------------------------------------------------
    # Hours used per month (approved, billable time, dated in the Term, on or before as_of)
    # ------------------------------------------------------------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _lst(history, "timecards"):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if tid in seen_tc:
            continue
        seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _pdate(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i, h in enumerate(hq[:7]):
            if not _isint(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            used[d.isoformat()[:7]] += h

    overage = {}
    bal = 0
    for m in TERM_MONTHS:
        _, inc = _fee_inc(m)
        avail = inc + bal
        u = used[m]
        if u > avail:
            overage[m] = u - avail
            bal = 0
        else:
            overage[m] = 0
            bal = min(CARRY_CAP_Q, avail - u)
    q_over = {qe: sum(overage[m] for m in ms) for qe, ms in QUARTERS}

    # ------------------------------------------------------------------
    # Billing events
    # ------------------------------------------------------------------
    ev_ids = []
    retainer_items = []   # (month, amount, date)
    trueup_items = []     # (quarter_end, hours_q, rate, amount, date)
    bad_items = []
    for ev in events:
        if not isinstance(ev, dict):
            malformed.append("billing event not an object")
            continue
        ev_ids.append(ev.get("id"))
        d = _pdate(ev.get("date"))
        if d is None:
            malformed.append("billing event date invalid: %r" % (ev.get("id"),))
            continue
        inv.append(("billing_event_not_after_as_of %s" % ev.get("id"),
                    I(d.toordinal()) <= I(as_of.toordinal())))
        items = ev.get("items")
        if not isinstance(items, list):
            malformed.append("billing event items invalid: %r" % (ev.get("id"),))
            continue
        for it in items:
            if not isinstance(it, dict):
                malformed.append("item not an object")
                continue
            cat = it.get("category")
            comp = it.get("component")
            amt = it.get("amount")
            if not _isint(amt):
                malformed.append("item amount not integer")
                continue
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee":
                retainer_items.append((it.get("month"), amt, d))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up":
                hq = it.get("hours_q")
                rt = it.get("rate")
                if not _isint(hq) or not _isint(rt):
                    malformed.append("true_up item hours/rate invalid")
                    continue
                trueup_items.append((it.get("quarter_end"), hq, rt, amt, d))
            else:
                bad_items.append((cat, comp))

    inv.append(("only_retainer_fee_and_true_up_billing_items",
                T if not bad_items else F))
    inv.append(("unique_billing_event_ids",
                T if len(ev_ids) == len(set(map(repr, ev_ids))) else F))

    # Retainer fee billing
    for (m, a, d) in retainer_items:
        if m not in TERM_MONTHS:
            inv.append(("retainer_fee_month_in_term %r" % (m,), F))
    for m in TERM_MONTHS:
        fee, _ = _fee_inc(m)
        its = [(a, d) for (mm, a, d) in retainer_items if mm == m]
        if _pmonth(m) <= asm_i:
            inv.append(("retainer_fee_billed_once %s" % m, I(len(its)) == I(1)))
            inv.append(("retainer_fee_billed_amount %s" % m,
                        _zsum([I(a) for a, _ in its]) == I(fee)))
            first = _first_of(m)
            for a, d in its:
                inv.append(("retainer_fee_invoiced_first_day %s" % m,
                            I(d.toordinal()) == I(first.toordinal())))
        else:
            inv.append(("retainer_fee_not_billed_before_month %s" % m,
                        I(len(its)) == I(0)))

    # True-up billing
    for (qe, hq, rt, a, d) in trueup_items:
        if qe not in QUARTER_ENDS:
            inv.append(("true_up_quarter_end_valid %r" % (qe,), F))
    for qe, _ in QUARTERS:
        qd = _pdate(qe)
        its = [t for t in trueup_items if t[0] == qe]
        if qd <= as_of:
            exp_q = q_over[qe]
            exp_amt = exp_q * OVERAGE_RATE // 4
            inv.append(("true_up_billed_at_most_once %s" % qe, I(len(its)) <= I(1)))
            inv.append(("true_up_billed_amount %s" % qe,
                        _zsum([I(t[3]) for t in its]) == I(exp_amt)))
            inv.append(("true_up_billed_hours %s" % qe,
                        _zsum([I(t[1]) for t in its]) == I(exp_q)))
            for (_, hq, rt, a, d) in its:
                inv.append(("true_up_rate %s" % qe, I(rt) == I(OVERAGE_RATE)))
                inv.append(("true_up_amount_equals_hours_times_rate %s" % qe,
                            I(a) * 4 == I(hq) * I(rt)))
                inv.append(("true_up_invoiced_quarter_end %s" % qe,
                            I(d.toordinal()) == I(qd.toordinal())))
        else:
            inv.append(("true_up_not_billed_before_quarter_end %s" % qe,
                        I(len(its)) == I(0)))

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    rec_ids = []
    lines = {}
    parsed = []
    for r in recs:
        if not isinstance(r, dict):
            malformed.append("recognition line not an object")
            continue
        rid = r.get("id")
        rec_ids.append(rid)
        per = _pmonth(r.get("period"))
        amt = r.get("amount")
        src = r.get("source")
        if per is None or not _isint(amt) or not isinstance(src, dict):
            malformed.append("recognition line invalid: %r" % (rid,))
            continue
        parsed.append((rid, per, amt, src))
        if isinstance(rid, str) and rid not in lines:
            lines[rid] = (per, amt, src)

    inv.append(("unique_recognition_ids",
                T if len(rec_ids) == len(set(map(repr, rec_ids))) else F))

    ret_net = {m: [] for m in TERM_MONTHS}
    tu_net = {qe: [] for qe in QUARTER_ENDS}
    rev_by_target = {}

    def _key(src):
        t = src.get("type")
        if t == "retainer_fee" and src.get("month") in TERM_MONTHS:
            return ("r", src.get("month"))
        if t == "true_up" and src.get("quarter_end") in QUARTER_ENDS:
            return ("t", src.get("quarter_end"))
        return None

    for (rid, per, amt, src) in parsed:
        t = src.get("type")
        inv.append(("recognition_period_not_after_as_of %s" % rid, I(per) <= I(asm_i)))
        if t not in ALLOWED_REC_TYPES:
            inv.append(("recognition_source_type_allowed %s" % rid, F))
            continue
        if t == "retainer_fee":
            m = src.get("month")
            if m not in TERM_MONTHS:
                inv.append(("retainer_recognition_month_in_term %s" % rid, F))
                continue
            inv.append(("retainer_recognised_in_its_month %s" % rid,
                        I(per) == I(_pmonth(m))))
            inv.append(("retainer_recognition_nonnegative %s" % rid, I(amt) >= 0))
            ret_net[m].append(I(amt))
        elif t == "true_up":
            qe = src.get("quarter_end")
            if qe not in QUARTER_ENDS:
                inv.append(("true_up_recognition_quarter_valid %s" % rid, F))
                continue
            inv.append(("true_up_recognised_in_final_month %s" % rid,
                        I(per) == I(_pmonth(qe[:7]))))
            inv.append(("true_up_recognition_nonnegative %s" % rid, I(amt) >= 0))
            tu_net[qe].append(I(amt))
        else:  # reversal
            tgt = src.get("reverses")
            reason = src.get("reason")
            inv.append(("reversal_has_reason %s" % rid,
                        T if isinstance(reason, str) and reason.strip() else F))
            inv.append(("reversal_amount_negative %s" % rid, I(amt) < 0))
            if not isinstance(tgt, str) or tgt not in lines or tgt == rid:
                inv.append(("reversal_target_exists %s" % rid, F))
                continue
            tper, tamt, tsrc = lines[tgt]
            if tsrc.get("type") == "reversal":
                inv.append(("reversal_target_not_reversal %s" % rid, F))
                continue
            inv.append(("reversal_not_before_reversed_line %s" % rid, I(per) >= I(tper)))
            rev_by_target.setdefault(tgt, []).append(I(amt))
            k = _key(tsrc)
            if k is None:
                continue
            if k[0] == "r":
                ret_net[k[1]].append(I(amt))
            else:
                tu_net[k[1]].append(I(amt))

    for tgt, amts in rev_by_target.items():
        inv.append(("reversals_do_not_exceed_line %s" % tgt,
                    I(lines[tgt][1]) + _zsum(amts) >= 0))

    for m in TERM_MONTHS:
        fee, _ = _fee_inc(m)
        exp = fee if _pmonth(m) <= asm_i else 0
        inv.append(("retainer_revenue_net %s" % m, _zsum(ret_net[m]) == I(exp)))

    for qe, _ in QUARTERS:
        qd = _pdate(qe)
        exp = q_over[qe] * OVERAGE_RATE // 4 if qd <= as_of else 0
        inv.append(("true_up_revenue_net %s" % qe, _zsum(tu_net[qe]) == I(exp)))

    inv.append(("well_formed_records", T if not malformed else F))
    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}
