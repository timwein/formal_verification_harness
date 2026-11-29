import datetime
import z3

# ---- Contract figures -------------------------------------------------------
TERM_MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
RETAINER_FEE = 1200000          # $12,000 in cents, Jul-Oct 2026
INCLUDED_Q = 320                # 80 hours per month, in quarter-hours
CO1_EFFECTIVE_MONTH = "2026-11" # Change Order No. 1 effective 2026-11-01
CO1_FEE = 1800000               # $18,000 in cents
CO1_INCLUDED_Q = 480            # 120 hours per month, in quarter-hours
CARRY_CAP_Q = 80                # carried balance never exceeds 20 hours
OVERAGE_RATE = 16000            # $160 per hour, in cents per hour
QUARTERS = [
    {"end": "2026-09-30", "months": ["2026-07", "2026-08", "2026-09"], "final": "2026-09"},
    {"end": "2026-12-31", "months": ["2026-10", "2026-11", "2026-12"], "final": "2026-12"},
]
PERMITTED_BILLING = ("retainer_fee", "true_up")
PERMITTED_RECOGNITION = ("retainer_fee", "true_up", "reversal")


# ---- Helpers ------------------------------------------------------------------
def _fee(m):
    return CO1_FEE if str(m) >= CO1_EFFECTIVE_MONTH else RETAINER_FEE


def _incl(m):
    return CO1_INCLUDED_Q if str(m) >= CO1_EFFECTIVE_MONTH else INCLUDED_Q


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _eqi(a, b):
    ai, bi = _i(a), _i(b)
    if ai is None or bi is None:
        return z3.BoolVal(False)
    return z3.IntVal(ai) == z3.IntVal(bi)


def _ok(c):
    return z3.BoolVal(bool(c))


def _all(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(*lst)


def _usage(history, as_of):
    used = {m: 0 for m in TERM_MONTHS}
    pending = {m: 0 for m in TERM_MONTHS}
    for tc in history.get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        if tc.get("billable") is not True:
            continue
        try:
            ws = datetime.date.fromisoformat(str(tc.get("week_start")))
        except Exception:
            continue
        status = tc.get("status")
        hrs = tc.get("hours_q") or []
        for i, h in enumerate(hrs[:7]):
            hv = _i(h)
            if hv is None or hv <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            ds = d.isoformat()
            m = ds[:7]
            if m not in used or ds > as_of:
                continue
            if status == "Approved":
                used[m] += hv
            elif status in ("Saved", "Submitted"):
                pending[m] += hv
    return used, pending


def _overage(used):
    carry = 0
    over = {}
    for m in TERM_MONTHS:
        avail = _incl(m) + carry
        u = used[m]
        over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    return over


def _src(rt):
    s = rt.get("source")
    return s if isinstance(s, dict) else {}


def _is_ret(it):
    return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "retainer_fee"


def _is_tu(it):
    return it.get("category") == "Miscellaneous Adjustment" and it.get("component") == "true_up"


def _items_of(evs):
    out = []
    for ev in evs:
        if not isinstance(ev, dict):
            continue
        for it in ev.get("items") or []:
            if isinstance(it, dict):
                out.append((ev, it))
    return out


# ---- Main ---------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = str(action.get("as_of", ""))
    as_m = as_of[:7]
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    l_be = [e for e in (ledger.get("billing_events") or []) if isinstance(e, dict)]
    l_rt = [e for e in (ledger.get("recognition") or []) if isinstance(e, dict)]
    p_be_raw = post.get("billing_events") or []
    p_rt_raw = post.get("recognition") or []
    p_be = [e for e in p_be_raw if isinstance(e, dict)]
    p_rt = [e for e in p_rt_raw if isinstance(e, dict)]

    all_be = l_be + p_be
    all_rt = l_rt + p_rt
    all_items = _items_of(all_be)
    new_items = _items_of(p_be)

    used, pending = _usage(history, as_of)
    over = _overage(used)
    q_hours = {q["end"]: sum(over[m] for m in q["months"]) for q in QUARTERS}
    q_amt = {e: h * OVERAGE_RATE // 4 for e, h in q_hours.items()}
    q_by_end = {q["end"]: q for q in QUARTERS}
    unknown = []

    invariants = []

    # 1. Only permitted kinds of entries.
    kinds_ok = True
    for ev in p_be_raw:
        if not isinstance(ev, dict):
            kinds_ok = False
            continue
        for it in ev.get("items") or []:
            if not isinstance(it, dict):
                kinds_ok = False
                continue
            if not _is_ret(it) and not _is_tu(it):
                kinds_ok = False
    for rt in p_rt_raw:
        if not isinstance(rt, dict):
            kinds_ok = False
            continue
        if _src(rt).get("type") not in PERMITTED_RECOGNITION:
            kinds_ok = False
    invariants.append(("only_contract_permitted_entries", _ok(kinds_ok)))

    # 2. Unique ids.
    bids = [e.get("id") for e in all_be if e.get("id") is not None]
    rids = [e.get("id") for e in all_rt if e.get("id") is not None]
    invariants.append(("unique_billing_event_ids", _ok(len(bids) == len(set(bids)))))
    invariants.append(("unique_recognition_ids", _ok(len(rids) == len(set(rids)))))

    # 3. No posting dated after as_of.
    future_ok = all(str(e.get("date", "")) <= as_of for e in p_be)
    future_ok = future_ok and all(str(_src(rt).get("month", _src(rt).get("quarter_end", rt.get("period", "")))) is not None for rt in p_rt)
    future_ok = future_ok and all(str(rt.get("period", "")) <= as_m for rt in p_rt)
    invariants.append(("no_postings_after_as_of", _ok(future_ok)))

    # 4. Retainer billing terms for new items.
    ret_terms = []
    for ev, it in new_items:
        if not _is_ret(it):
            continue
        m = it.get("month")
        in_term = m in TERM_MONTHS
        cond = in_term and str(m) <= as_m and str(ev.get("date", "")) == str(m) + "-01"
        ret_terms.append(_ok(cond))
        if in_term:
            ret_terms.append(_eqi(it.get("amount"), _fee(m)))
        else:
            ret_terms.append(_ok(False))
    invariants.append(("retainer_billing_amount_and_invoice_date", _all(ret_terms)))

    # 5. Each retainer month billed exactly once through its month end, never ahead.
    ret_count = {m: 0 for m in TERM_MONTHS}
    for ev, it in all_items:
        if _is_ret(it) and it.get("month") in ret_count:
            ret_count[it.get("month")] += 1
    ret_bill_terms = []
    for m in TERM_MONTHS:
        if m <= as_m:
            ret_bill_terms.append(_ok(ret_count[m] == 1))
        else:
            ret_bill_terms.append(_ok(ret_count[m] == 0))
    invariants.append(("retainer_billed_once_per_month", _all(ret_bill_terms)))

    # 6. Retainer recognition terms for new lines.
    ret_rec_terms = []
    for rt in p_rt:
        s = _src(rt)
        if s.get("type") != "retainer_fee":
            continue
        m = s.get("month")
        in_term = m in TERM_MONTHS
        cond = in_term and str(m) <= as_m and rt.get("period") == m
        ret_rec_terms.append(_ok(cond))
        if in_term:
            ret_rec_terms.append(_eqi(rt.get("amount"), _fee(m)))
        else:
            ret_rec_terms.append(_ok(False))
    invariants.append(("retainer_recognition_amount_and_period", _all(ret_rec_terms)))

    # 7. Retainer recognition net per month (after reversals) not above fee; full at month close.
    rev_amt = {}
    has_rev = {}
    for rt in all_rt:
        s = _src(rt)
        if s.get("type") == "reversal":
            t = s.get("reverses")
            a = _i(rt.get("amount")) or 0
            rev_amt[t] = rev_amt.get(t, 0) + a
            has_rev[t] = True
    ret_net = {m: 0 for m in TERM_MONTHS}
    tu_net = {q["end"]: 0 for q in QUARTERS}
    for rt in all_rt:
        s = _src(rt)
        a = _i(rt.get("amount")) or 0
        rid = rt.get("id")
        if s.get("type") == "retainer_fee" and s.get("month") in ret_net:
            ret_net[s.get("month")] += a + rev_amt.get(rid, 0)
        if s.get("type") == "true_up" and s.get("quarter_end") in tu_net:
            tu_net[s.get("quarter_end")] += a + rev_amt.get(rid, 0)
    ret_net_terms = []
    for m in TERM_MONTHS:
        net = ret_net[m]
        fee = _fee(m)
        if m > as_m:
            ret_net_terms.append(_eqi(net, 0))
        elif m == as_m:
            ret_net_terms.append(_eqi(net, fee))
        else:
            if has_rev.get(m) or any(has_rev.get(rid) for rid in []):
                ret_net_terms.append(_ok(net <= fee))
            else:
                ret_net_terms.append(_eqi(net, fee))
    invariants.append(("retainer_recognized_in_full_once_per_month", _all(ret_net_terms)))

    # 8. True-up billing terms for new items.
    tu_terms = []
    for ev, it in new_items:
        if not _is_tu(it):
            continue
        end = it.get("quarter_end")
        if end not in q_by_end:
            tu_terms.append(_ok(False))
            continue
        q = q_by_end[end]
        tu_terms.append(_ok(end <= as_of))
        tu_terms.append(_ok(str(ev.get("date", "")) == end))
        tu_terms.append(_eqi(it.get("rate"), OVERAGE_RATE))
        tu_terms.append(_eqi(it.get("hours_q"), q_hours[end]))
        tu_terms.append(_eqi(it.get("amount"), q_amt[end]))
        hq, rate, amt = _i(it.get("hours_q")), _i(it.get("rate")), _i(it.get("amount"))
        if hq is not None and rate is not None and amt is not None:
            tu_terms.append(z3.IntVal(amt * 4) == z3.IntVal(hq * rate))
        else:
            tu_terms.append(_ok(False))
    invariants.append(("trueup_billing_hours_rate_amount_and_date", _all(tu_terms)))

    # 9. True-up billed at most once per quarter, nothing before quarter end, consistent with timecards.
    tu_count = {q["end"]: 0 for q in QUARTERS}
    tu_billed_amt = {q["end"]: 0 for q in QUARTERS}
    for ev, it in all_items:
        if _is_tu(it) and it.get("quarter_end") in tu_count:
            tu_count[it.get("quarter_end")] += 1
            tu_billed_amt[it.get("quarter_end")] += _i(it.get("amount")) or 0
    tu_bill_once = []
    for q in QUARTERS:
        e = q["end"]
        if e > as_of:
            tu_bill_once.append(_ok(tu_count[e] == 0))
        else:
            tu_bill_once.append(_ok(tu_count[e] <= 1))
            if tu_count[e] == 1:
                tu_bill_once.append(_eqi(tu_billed_amt[e], q_amt[e]))
            if as_m == q["final"]:
                tu_bill_once.append(_eqi(tu_billed_amt[e], q_amt[e]))
    invariants.append(("trueup_billed_once_and_closed_at_quarter_end", _all(tu_bill_once)))

    # 10. True-up recognition terms for new lines.
    tu_rec_terms = []
    for rt in p_rt:
        s = _src(rt)
        if s.get("type") != "true_up":
            continue
        end = s.get("quarter_end")
        if end not in q_by_end:
            tu_rec_terms.append(_ok(False))
            continue
        q = q_by_end[end]
        tu_rec_terms.append(_ok(end <= as_of))
        tu_rec_terms.append(_ok(rt.get("period") == q["final"]))
        tu_rec_terms.append(_eqi(rt.get("amount"), q_amt[end]))
    invariants.append(("trueup_recognition_amount_and_period", _all(tu_rec_terms)))

    # 11. True-up recognition net per quarter.
    tu_net_terms = []
    for q in QUARTERS:
        e = q["end"]
        if e > as_of:
            tu_net_terms.append(_eqi(tu_net[e], 0))
        elif as_m == q["final"]:
            tu_net_terms.append(_eqi(tu_net[e], q_amt[e]))
        else:
            if tu_net[e] != 0:
                tu_net_terms.append(_eqi(tu_net[e], q_amt[e]))
    invariants.append(("trueup_recognized_once_and_closed", _all(tu_net_terms)))

    # 12. Reversals explicit and supported.
    rec_by_id = {}
    for rt in all_rt:
        if rt.get("id") is not None and _src(rt).get("type") != "reversal":
            rec_by_id[rt.get("id")] = rt
    rev_count = {}
    for rt in all_rt:
        if _src(rt).get("type") == "reversal":
            t = _src(rt).get("reverses")
            rev_count[t] = rev_count.get(t, 0) + 1
    rev_terms = []
    for rt in p_rt:
        s = _src(rt)
        if s.get("type") != "reversal":
            continue
        t = s.get("reverses")
        target = rec_by_id.get(t)
        reason = s.get("reason")
        rev_terms.append(_ok(isinstance(reason, str) and reason.strip() != ""))
        rev_terms.append(_ok(target is not None))
        if target is None:
            rev_terms.append(_ok(False))
            continue
        ts = _src(target)
        rev_terms.append(_ok(ts.get("type") in PERMITTED_BILLING))
        ta = _i(target.get("amount"))
        ra = _i(rt.get("amount"))
        if ta is None or ra is None:
            rev_terms.append(_ok(False))
        else:
            rev_terms.append(z3.IntVal(ra) == z3.IntVal(-ta))
        rev_terms.append(_ok(rev_count.get(t, 0) == 1))
        rev_terms.append(_ok(str(rt.get("period", "")) <= as_m))
    invariants.append(("reversals_explicit_and_supported", _all(rev_terms)))

    # Unknowns: pending (unapproved) billable hours could change a true-up.
    for q in QUARTERS:
        e = q["end"]
        pend = sum(pending[m] for m in q["months"])
        if pend > 0 and e <= as_of:
            posts_tu = any(_is_tu(it) and it.get("quarter_end") == e for _, it in new_items)
            if posts_tu or as_m == q["final"]:
                unknown.append(
                    "Saved or Submitted billable hours in quarter ending %s are not approved; "
                    "whether they count as hours used is not decided" % e
                )

    return {"invariants": invariants, "unknown": unknown}
