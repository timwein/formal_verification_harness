import calendar
import datetime

import z3

# ---- Contract figures (Retainer Services Agreement, no Change Orders on file) ----
RETAINER_CENTS = 460000            # $4,600 per month, earned and invoiced monthly
INCLUDED_HOURS = 20                # per month
INCLUDED_HOURS_Q = 4 * INCLUDED_HOURS   # quarter-hours per month (80)
CARRY_CAP_Q = 4 * 20               # carried balance never exceeds 20 hours (80 quarter-hours)
TRUEUP_RATE_CENTS = 26500          # $265 per hour
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)
TERM_MONTHS = 7                    # Aug 2025 .. Feb 2026 (month index 0..6)
TERM_QUARTERS = 3                  # Aug-Oct, Nov-Jan, Feb (shorter)

ALLOWED_BILLING = {
    ("Miscellaneous Adjustment", "retainer_fee"),
    ("Miscellaneous Adjustment", "true_up"),
}
ALLOWED_SOURCES = {"retainer_fee", "true_up", "reversal"}


def _list(x):
    return x if isinstance(x, list) else []


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v))
    except Exception:
        return None


def _int(v):
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except Exception:
        return None


def _mi_of_date(d):
    return (d.year - 2025) * 12 + (d.month - 8)


def _mi_of_period(s):
    try:
        y, m = str(s).split("-")
        y = int(y)
        m = int(m)
        if not 1 <= m <= 12:
            return None
        return (y - 2025) * 12 + (m - 8)
    except Exception:
        return None


def _ym(mi):
    y = 2025 + (mi + 7) // 12
    m = (mi + 7) % 12 + 1
    return y, m


def _first_day(mi):
    y, m = _ym(mi)
    return datetime.date(y, m, 1)


def _month_str(mi):
    y, m = _ym(mi)
    return "%04d-%02d" % (y, m)


def _src(line):
    s = line.get("source")
    return s if isinstance(s, dict) else {}


def _E(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    asof = _date(action.get("as_of"))
    if asof is None:
        return {"invariants": [("as_of_readable", z3.BoolVal(False))], "unknown": []}

    asof_mi = _mi_of_date(asof)
    inv = []
    unknown = []

    # ---------- gather billing events and items ----------
    bad_kind = 0
    bad_event_date = 0
    events = []
    for src in (ledger.get("billing_events"), post.get("billing_events")):
        for e in _list(src):
            if isinstance(e, dict):
                events.append(e)
            else:
                bad_kind += 1
    event_ids = [e.get("id") for e in events]
    dup_event_ids = len(event_ids) - len(set(map(str, event_ids)))

    items = []  # (event date or None, item)
    for e in events:
        ed = _date(e.get("date"))
        if ed is None or ed > asof:
            bad_event_date += 1
        for it in _list(e.get("items")):
            if not isinstance(it, dict):
                bad_kind += 1
                continue
            key = (it.get("category"), it.get("component"))
            if key not in ALLOWED_BILLING:
                bad_kind += 1
                continue
            items.append((ed, it))

    # ---------- gather recognition lines ----------
    lines = []
    for src in (ledger.get("recognition"), post.get("recognition")):
        for l in _list(src):
            if isinstance(l, dict):
                lines.append(l)
            else:
                bad_kind += 1
    rec = []
    for l in lines:
        st = _src(l).get("type")
        if st not in ALLOWED_SOURCES:
            bad_kind += 1
            continue
        rec.append(l)
    line_ids = [l.get("id") for l in rec]
    dup_line_ids = len(line_ids) - len(set(map(str, line_ids)))
    bad_period = 0
    for l in rec:
        mi = _mi_of_period(l.get("period"))
        if mi is None or mi > asof_mi:
            bad_period += 1

    nonrev = [l for l in rec if _src(l).get("type") != "reversal"]
    revs = [l for l in rec if _src(l).get("type") == "reversal"]
    by_id = {}
    for l in nonrev:
        by_id.setdefault(l.get("id"), l)
    net_by_id = {}
    for l in nonrev:
        net_by_id[l.get("id")] = _int(l.get("amount")) or 0
    rev_count = {}
    bad_rev = 0
    for r in revs:
        s = _src(r)
        tgt = s.get("reverses")
        reason = s.get("reason")
        ta = by_id.get(tgt)
        ra = _int(r.get("amount"))
        ok = (ta is not None and ra is not None and _int(ta.get("amount")) is not None
              and ra == -_int(ta.get("amount")) and isinstance(reason, str) and reason.strip() != "")
        rev_count[tgt] = rev_count.get(tgt, 0) + 1
        if not ok:
            bad_rev += 1
            continue
        net_by_id[tgt] = net_by_id.get(tgt, 0) + ra
    for tgt, c in rev_count.items():
        if c > 1:
            bad_rev += 1

    # ---------- timecards: hours used (for quarterly true-up) ----------
    used_by_mi = [0] * TERM_MONTHS
    pending_mi = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict) or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        st = tc.get("status")
        hq = _list(tc.get("hours_q"))
        for i, h in enumerate(hq[:7]):
            day = ws + datetime.timedelta(days=i)
            if day < TERM_START or day > TERM_END or day > asof:
                continue
            mi = _mi_of_date(day)
            if not 0 <= mi < TERM_MONTHS:
                continue
            hv = _int(h) or 0
            if st == "Approved":
                used_by_mi[mi] += hv
            elif st in ("Saved", "Submitted"):
                pending_mi.add(mi)

    # ---------- quarters and carry-forward ----------
    qmonths = []
    qend = []
    completed = []
    exp_h = []
    carry = 0
    for q in range(TERM_QUARTERS):
        mis = [mi for mi in range(3 * q, 3 * q + 3) if mi < TERM_MONTHS]
        qmonths.append(mis)
        y, m = _ym(mis[-1])
        qe = datetime.date(y, m, calendar.monthrange(y, m)[1])
        qend.append(qe)
        done = qe <= asof
        completed.append(done)
        used = sum(used_by_mi[mi] for mi in mis)
        inc = INCLUDED_HOURS_Q * len(mis)
        over = max(0, used - inc - carry)
        carry = min(CARRY_CAP_Q, max(0, carry + inc - used))
        exp_h.append(over)
    qend_set = set(qend)

    for q in range(TERM_QUARTERS):
        if completed[q] and any(mi in pending_mi for mi in qmonths[q]):
            unknown.append("billable timecards in Contract Quarter %d are Saved or Submitted, not Approved; "
                           "overage is not final" % (q + 1))
            break

    # ---------- retainer billing ----------
    ret_items = []
    for ed, it in items:
        if (it.get("category"), it.get("component")) == ("Miscellaneous Adjustment", "retainer_fee"):
            ret_items.append((ed, it))
    bad_ret_bill = 0
    bill_count = [0] * TERM_MONTHS
    for ed, it in ret_items:
        mi = _mi_of_period(it.get("month"))
        ok = (mi is not None and 0 <= mi < TERM_MONTHS and mi <= asof_mi
              and _int(it.get("amount")) == RETAINER_CENTS
              and ed is not None and ed == _first_day(mi))
        if ok:
            bill_count[mi] += 1
        else:
            bad_ret_bill += 1

    inv.append(("only_contract_entry_kinds", _E(bad_kind, 0)))
    inv.append(("billing_event_dates_valid_not_after_as_of", _E(bad_event_date, 0)))
    inv.append(("billing_event_ids_unique", _E(dup_event_ids, 0)))
    inv.append(("recognition_ids_unique", _E(dup_line_ids, 0)))
    inv.append(("recognition_periods_not_after_as_of", _E(bad_period, 0)))
    inv.append(("reversals_explicit_and_supported", _E(bad_rev, 0)))
    inv.append(("retainer_billing_items_valid", _E(bad_ret_bill, 0)))
    for mi in range(TERM_MONTHS):
        inv.append(("retainer_billed_once_%s" % _month_str(mi),
                    _E(bill_count[mi], 1 if mi <= asof_mi else 0)))

    # ---------- retainer recognition ----------
    bad_ret_rec = 0
    net_ret = [0] * TERM_MONTHS
    for l in nonrev:
        s = _src(l)
        if s.get("type") != "retainer_fee":
            continue
        mi = _mi_of_period(s.get("month"))
        amt = _int(l.get("amount"))
        ok = (mi is not None and 0 <= mi < TERM_MONTHS and mi <= asof_mi
              and str(l.get("period")) == str(s.get("month")) and amt == RETAINER_CENTS)
        if not ok:
            bad_ret_rec += 1
        if mi is not None and 0 <= mi < TERM_MONTHS:
            net_ret[mi] += net_by_id.get(l.get("id"), 0)
    inv.append(("retainer_recognition_lines_valid", _E(bad_ret_rec, 0)))
    for mi in range(TERM_MONTHS):
        inv.append(("retainer_recognised_%s" % _month_str(mi),
                    _E(net_ret[mi], RETAINER_CENTS if mi <= asof_mi else 0)))

    # ---------- quarterly true-up ----------
    bad_tu_bill_unmatched = 0
    for ed, it in items:
        if (it.get("category"), it.get("component")) == ("Miscellaneous Adjustment", "true_up"):
            if _date(it.get("quarter_end")) not in qend_set:
                bad_tu_bill_unmatched += 1
    inv.append(("trueup_billing_quarter_known", _E(bad_tu_bill_unmatched, 0)))

    bad_tu_rec_unmatched = 0
    for l in nonrev:
        s = _src(l)
        if s.get("type") == "true_up" and _date(s.get("quarter_end")) not in qend_set:
            bad_tu_rec_unmatched += 1
    inv.append(("trueup_recognition_quarter_known", _E(bad_tu_rec_unmatched, 0)))

    for q in range(TERM_QUARTERS):
        qe = qend[q]
        done = completed[q]
        h = exp_h[q] if done else 0
        exp_amt = h * TRUEUP_RATE_CENTS // 4
        exp_n = 1 if (done and h > 0) else 0

        tu_items = []
        for ed, it in items:
            if (it.get("category"), it.get("component")) == ("Miscellaneous Adjustment", "true_up"):
                if _date(it.get("quarter_end")) == qe:
                    tu_items.append((ed, it))
        n_valid_b = 0
        for ed, it in tu_items:
            if (ed is not None and ed == qe and _int(it.get("hours_q")) == h
                    and _int(it.get("rate")) == TRUEUP_RATE_CENTS
                    and _int(it.get("amount")) == exp_amt and done):
                n_valid_b += 1
        inv.append(("trueup_billed_count_Q%d" % (q + 1), _E(len(tu_items), exp_n)))
        inv.append(("trueup_billing_matches_hours_Q%d" % (q + 1), _E(n_valid_b, len(tu_items))))

        tu_lines = []
        for l in nonrev:
            s = _src(l)
            if s.get("type") == "true_up" and _date(s.get("quarter_end")) == qe:
                tu_lines.append(l)
        per = _month_str(_mi_of_date(qe))
        n_valid_r = 0
        net_sum = 0
        for l in tu_lines:
            if str(l.get("period")) == per and _int(l.get("amount")) == exp_amt and done:
                n_valid_r += 1
            net_sum += net_by_id.get(l.get("id"), 0)
        inv.append(("trueup_recognised_count_Q%d" % (q + 1), _E(len(tu_lines), exp_n)))
        inv.append(("trueup_recognition_matches_hours_Q%d" % (q + 1), _E(n_valid_r, len(tu_lines))))
        inv.append(("trueup_recognised_amount_Q%d" % (q + 1), _E(net_sum, exp_amt)))

    return {"invariants": inv, "unknown": unknown}
