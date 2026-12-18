import datetime
import z3

# ---------------------------------------------------------------------------
# Contract constants (Retainer Services Agreement, Change Order No. 1)
# Money in integer cents. Hours in integer quarter-hours (_q).
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 7, 1)
TERM_END = datetime.date(2026, 12, 31)
TERM_MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]

FEE_BASE_CENTS = 1200000          # $12,000 per month (base agreement)
FEE_CO1_CENTS = 1800000           # $18,000 per month (Change Order No. 1)
CO1_EFFECTIVE_MONTH = "2026-11"   # Change Order No. 1 effective 2026-11-01

INCLUDED_BASE_Q = 320             # 80 hours per month
INCLUDED_CO1_Q = 480              # 120 hours per month from CO1 effective date
CARRY_CAP_Q = 80                  # carried-forward balance never exceeds 20 hours

OVERAGE_RATE_CENTS = 16000        # $160 per hour
QTR_HOUR_DIVISOR = 4              # amount = hours_q * rate / 4

QUARTERS = [
    {"months": ["2026-07", "2026-08", "2026-09"], "end_month": "2026-09", "end": "2026-09-30"},
    {"months": ["2026-10", "2026-11", "2026-12"], "end_month": "2026-12", "end": "2026-12-31"},
]

ALLOWED_MISC_COMPONENTS = {"retainer_fee", "true_up"}
ALLOWED_REC_SOURCES = {"retainer_fee", "true_up", "reversal"}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _str(x):
    return x if isinstance(x, str) else ""


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_term_month(m):
    return isinstance(m, str) and m in TERM_MONTHS


def _fee(m):
    return FEE_CO1_CENTS if m >= CO1_EFFECTIVE_MONTH else FEE_BASE_CENTS


def _included(m):
    return INCLUDED_CO1_Q if m >= CO1_EFFECTIVE_MONTH else INCLUDED_BASE_Q


def _conj(parts):
    parts = list(parts)
    if not parts:
        return z3.BoolVal(True)
    return z3.And(*parts)


def _eq_int(a, b):
    if a is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _bill_items(events):
    out = []
    for ev in _list(events):
        for it in _list(_dict(ev).get("items")):
            out.append(_dict(it))
    return out


def _quarter_by_end(qe):
    if not isinstance(qe, str):
        return None
    for q in QUARTERS:
        if q["end"] == qe:
            return q
    return None


def _usage(history, as_of):
    """Hours used per term month (approved, billable, worked on or before as_of),
    and pending hours (saved or submitted, billable) per term month."""
    used = {m: 0 for m in TERM_MONTHS}
    pending = {m: 0 for m in TERM_MONTHS}
    for tc in _list(_dict(history).get("timecards")):
        tc = _dict(tc)
        if tc.get("billable") is not True:
            continue
        status = tc.get("status")
        ws = _parse_date(tc.get("week_start"))
        hq = tc.get("hours_q")
        if ws is None or not isinstance(hq, list):
            continue
        for i in range(min(len(hq), 7)):
            h = _int(hq[i])
            if h is None:
                continue
            d = ws + datetime.timedelta(days=i)
            m = d.isoformat()[:7]
            if m not in used or d > as_of:
                continue
            if status == "Approved":
                used[m] += h
            elif status in ("Saved", "Submitted"):
                pending[m] += h
    return used, pending


def _schedule(used):
    """Monthly included hours, carry-forward and overage, all in quarter-hours."""
    rows = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = _included(m) + carry
        u = used[m]
        over = max(0, u - avail)
        carry_out = min(CARRY_CAP_Q, max(0, avail - u))
        rows[m] = {"over": over, "carry_out": carry_out}
        carry = carry_out
    return rows


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _parse_date(action.get("as_of"))

    if as_of is None:
        return {"invariants": [("as_of_valid", z3.BoolVal(False))], "unknown": []}

    as_of_m = as_of.isoformat()[:7]
    unknown = []
    invariants = []

    # Combined ledger (what would exist after posting)
    post_bills = _bill_items(post.get("billing_events"))
    led_bills = _bill_items(ledger.get("billing_events"))
    all_bills = led_bills + post_bills

    post_rec = [_dict(r) for r in _list(post.get("recognition"))]
    led_rec = [_dict(r) for r in _list(ledger.get("recognition"))]
    all_rec = led_rec + post_rec

    # Expected figures from history (as of as_of)
    used, pending = _usage(history, as_of)
    sched = _schedule(used)
    qover = {}
    qamt = {}
    for q in QUARTERS:
        hq = sum(sched[m]["over"] for m in q["months"])
        qover[q["end"]] = hq
        qamt[q["end"]] = hq * OVERAGE_RATE_CENTS // QTR_HOUR_DIVISOR

    due_quarters = []
    for q in QUARTERS:
        qd = _parse_date(q["end"])
        if qd is not None and qd <= as_of:
            due_quarters.append(q)

    # ---- helpers on combined ledger -------------------------------------
    def is_misc(it, comp):
        return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == comp

    def ret_bill_count(m):
        return sum(1 for it in all_bills if is_misc(it, "retainer_fee") and it.get("month") == m)

    def tu_bill_count(qe):
        return sum(1 for it in all_bills if is_misc(it, "true_up") and it.get("quarter_end") == qe)

    def ret_rec_count(m):
        return sum(1 for r in all_rec
                   if _dict(r.get("source")).get("type") == "retainer_fee"
                   and _dict(r.get("source")).get("month") == m)

    def tu_rec_count(qe):
        return sum(1 for r in all_rec
                   if _dict(r.get("source")).get("type") == "true_up"
                   and _dict(r.get("source")).get("quarter_end") == qe)

    # ---- 1. only contract billing components in the posting -------------
    def allowed_bill(it):
        return (it.get("category") == "Miscellaneous Adjustment"
                and it.get("component") in ALLOWED_MISC_COMPONENTS)

    invariants.append(("billing_items_are_contract_components",
                       _conj([z3.BoolVal(allowed_bill(it)) for it in post_bills])))

    # ---- 2. only contract recognition sources in the posting ------------
    invariants.append(("recognition_sources_are_contract_sources",
                       _conj([z3.BoolVal(_dict(r.get("source")).get("type") in ALLOWED_REC_SOURCES)
                              for r in post_rec])))

    # ---- 3. posted retainer billing: month in term, not future, amount --
    def retainer_bill_ok(it):
        m = it.get("month")
        if not _is_term_month(m) or m > as_of_m:
            return z3.BoolVal(False)
        return _eq_int(_int(it.get("amount")), _fee(m))

    invariants.append(("retainer_billing_amount",
                       _conj([retainer_bill_ok(it) for it in post_bills
                              if is_misc(it, "retainer_fee")])))

    # ---- 4. posted true-up billing: due quarter, hours, rate, amount ----
    def true_up_bill_ok(it):
        q = _quarter_by_end(it.get("quarter_end"))
        if q is None or q not in due_quarters:
            return z3.BoolVal(False)
        qe = q["end"]
        return z3.And(
            _eq_int(_int(it.get("hours_q")), qover[qe]),
            _eq_int(_int(it.get("rate")), OVERAGE_RATE_CENTS),
            _eq_int(_int(it.get("amount")), qamt[qe]),
        )

    invariants.append(("true_up_billing_amount",
                       _conj([true_up_bill_ok(it) for it in post_bills
                              if is_misc(it, "true_up")])))

    # ---- 5. posted retainer recognition --------------------------------
    def retainer_rec_ok(r):
        src = _dict(r.get("source"))
        m = src.get("month")
        if not _is_term_month(m) or m > as_of_m:
            return z3.BoolVal(False)
        if r.get("period") != m:
            return z3.BoolVal(False)
        return _eq_int(_int(r.get("amount")), _fee(m))

    invariants.append(("retainer_recognition_amount",
                       _conj([retainer_rec_ok(r) for r in post_rec
                              if _dict(r.get("source")).get("type") == "retainer_fee"])))

    # ---- 6. posted true-up recognition ---------------------------------
    def true_up_rec_ok(r):
        src = _dict(r.get("source"))
        q = _quarter_by_end(src.get("quarter_end"))
        if q is None or q not in due_quarters:
            return z3.BoolVal(False)
        if r.get("period") != q["end_month"]:
            return z3.BoolVal(False)
        return _eq_int(_int(r.get("amount")), qamt[q["end"]])

    invariants.append(("true_up_recognition_amount",
                       _conj([true_up_rec_ok(r) for r in post_rec
                              if _dict(r.get("source")).get("type") == "true_up"])))

    # ---- 7. reversals are explicit, supported, and match their target --
    rec_by_id = {}
    for r in all_rec:
        rid = _str(r.get("id"))
        if rid and rid not in rec_by_id:
            rec_by_id[rid] = r

    def reversal_ok(r):
        src = _dict(r.get("source"))
        tid = _str(src.get("reverses"))
        reason = src.get("reason")
        tgt = rec_by_id.get(tid)
        if tgt is None:
            return z3.BoolVal(False)
        if _dict(tgt.get("source")).get("type") == "reversal":
            return z3.BoolVal(False)
        if not (isinstance(reason, str) and reason.strip() != ""):
            return z3.BoolVal(False)
        if r.get("period") != as_of_m:
            return z3.BoolVal(False)
        n_rev = sum(1 for x in all_rec
                    if _dict(x.get("source")).get("type") == "reversal"
                    and _str(_dict(x.get("source")).get("reverses")) == tid)
        if n_rev != 1:
            return z3.BoolVal(False)
        tgt_amt = _int(tgt.get("amount"))
        if tgt_amt is None:
            return z3.BoolVal(False)
        return _eq_int(_int(r.get("amount")), -tgt_amt)

    invariants.append(("reversal_explicit_and_matching",
                       _conj([reversal_ok(r) for r in post_rec
                              if _dict(r.get("source")).get("type") == "reversal"])))

    # ---- 8. no posted recognition for a period after as_of --------------
    invariants.append(("no_future_period_recognition",
                       _conj([z3.BoolVal(isinstance(r.get("period"), str)
                                         and r.get("period") <= as_of_m)
                              for r in post_rec])))

    # ---- 9. retainer billed and recognised exactly once per month -------
    for m in TERM_MONTHS:
        if m <= as_of_m:
            invariants.append((f"retainer_billed_once_{m}",
                               z3.IntVal(ret_bill_count(m)) == z3.IntVal(1)))
            invariants.append((f"retainer_recognized_once_{m}",
                               z3.IntVal(ret_rec_count(m)) == z3.IntVal(1)))
        else:
            invariants.append((f"no_future_retainer_billing_{m}",
                               z3.IntVal(ret_bill_count(m)) == z3.IntVal(0)))
            invariants.append((f"no_future_retainer_recognition_{m}",
                               z3.IntVal(ret_rec_count(m)) == z3.IntVal(0)))

    # ---- 10. true-up billed and recognised once per due quarter --------
    for q in QUARTERS:
        qe = q["end"]
        if q in due_quarters:
            if qamt[qe] > 0:
                invariants.append((f"true_up_billed_once_{qe}",
                                   z3.IntVal(tu_bill_count(qe)) == z3.IntVal(1)))
                invariants.append((f"true_up_recognized_once_{qe}",
                                   z3.IntVal(tu_rec_count(qe)) == z3.IntVal(1)))
            else:
                invariants.append((f"true_up_billed_at_most_once_{qe}",
                                   z3.IntVal(tu_bill_count(qe)) <= z3.IntVal(1)))
                invariants.append((f"true_up_recognized_at_most_once_{qe}",
                                   z3.IntVal(tu_rec_count(qe)) <= z3.IntVal(1)))
        else:
            invariants.append((f"no_early_true_up_billing_{qe}",
                               z3.IntVal(tu_bill_count(qe)) == z3.IntVal(0)))
            invariants.append((f"no_early_true_up_recognition_{qe}",
                               z3.IntVal(tu_rec_count(qe)) == z3.IntVal(0)))

    # ---- 11. cumulative recognition within entitlement ------------------
    total_rec = sum((_int(r.get("amount")) or 0) for r in all_rec)
    entitlement = sum(_fee(m) for m in TERM_MONTHS if m <= as_of_m)
    entitlement += sum(qamt[q["end"]] for q in due_quarters)
    invariants.append(("recognition_within_entitlement",
                       z3.IntVal(total_rec) <= z3.IntVal(entitlement)))

    # ---- Judgment flag: pending (unapproved) hours in a true-up quarter -
    for q in due_quarters:
        touches = (any(is_misc(it, "true_up") and it.get("quarter_end") == q["end"] for it in post_bills)
                   or any(_dict(r.get("source")).get("type") == "true_up"
                          and _dict(r.get("source")).get("quarter_end") == q["end"] for r in post_rec))
        pend = sum(pending[m] for m in q["months"])
        if touches and pend > 0:
            unknown.append(
                f"quarter ending {q['end']} has {pend} quarter-hours of billable time "
                f"not yet approved; whether these count as used hours is not decided")

    return {"invariants": invariants, "unknown": unknown}
