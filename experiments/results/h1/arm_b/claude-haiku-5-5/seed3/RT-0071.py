import datetime
import calendar
import z3

# ---- Retainer Services Agreement and Change Order No. 1 (figures in cents / quarter-hours) ----
TERM_START = datetime.date(2025, 12, 1)
ORIGINAL_TERM_END = datetime.date(2026, 8, 31)
EXTENDED_TERM_END = datetime.date(2026, 11, 30)   # Change Order No. 1
CO1_EFFECTIVE = datetime.date(2026, 6, 1)         # Change Order No. 1
RETAINER_CENTS = 560000                           # $5,600 per month
INCLUDED_QH_PER_MONTH = 160                       # 40 hours per month, in quarter-hours
RATE_BEFORE_CO1 = 17500                           # $175 per hour, cents
RATE_FROM_CO1 = 19000                             # $190 per hour, cents
QH_PER_HOUR = 4

FLAG_NAMES = [
    "allowed_entries_only",
    "well_formed",
    "dates_on_or_before_as_of",
    "unique_ids",
    "period_matches_source",
    "reversals_explicit",
    "invoice_dates",
    "true_up_terms",
]


def _months():
    out = []
    y, m = 2025, 12
    while (y, m) <= (2026, 11):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


MONTHS = _months()


def _month_bounds(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return datetime.date(y, m, 1), datetime.date(y, m, calendar.monthrange(y, m)[1])


def _quarters():
    qs = []
    for k in range(0, len(MONTHS), 3):
        ms = MONTHS[k:k + 3]
        start = _month_bounds(ms[0])[0]
        end = _month_bounds(ms[-1])[1]
        qs.append({"months": ms, "start": start, "end": end,
                   "key": end.isoformat(), "final": ms[-1]})
    return qs


QUARTERS = _quarters()


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        return None


def _valid_month(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return False
    try:
        datetime.date(int(s[:4]), int(s[5:7]), 1)
        return True
    except ValueError:
        return False


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _listify(x):
    return x if isinstance(x, list) else []


def _zsum(vals):
    total = z3.IntVal(0)
    for v in vals:
        total = total + z3.IntVal(v)
    return total


def _term_end(as_of):
    return EXTENDED_TERM_END if as_of >= CO1_EFFECTIVE else ORIGINAL_TERM_END


def _rate(q):
    return RATE_FROM_CO1 if _month_bounds(q["final"])[0] >= CO1_EFFECTIVE else RATE_BEFORE_CO1


def _is_due_month(m, as_of):
    end = _month_bounds(m)[1]
    return end <= as_of and end <= _term_end(as_of)


def _is_due_quarter(q, as_of):
    return q["end"] <= as_of and q["end"] <= _term_end(as_of)


def _used_qh(q, timecards, as_of):
    total = 0
    last = min(q["end"], as_of)
    for tc in timecards:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _parse_date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hv = _int(h)
            if hv is None:
                continue
            d = ws + datetime.timedelta(days=i)
            if q["start"] <= d <= last:
                total += hv
    return total


def _pending_qh(q, timecards, as_of):
    last = min(q["end"], as_of)
    for tc in timecards:
        if not isinstance(tc, dict):
            continue
        if tc.get("status") not in ("Saved", "Submitted") or tc.get("billable") is not True:
            continue
        ws = _parse_date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            d = ws + datetime.timedelta(days=i)
            if q["start"] <= d <= last and _int(h):
                return True
    return False


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _parse_date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_a_date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    bills = _listify(ledger.get("billing_events")) + _listify(post.get("billing_events"))
    recs = _listify(ledger.get("recognition")) + _listify(post.get("recognition"))
    timecards = _listify(history.get("timecards"))

    bad = {k: False for k in FLAG_NAMES}
    unknown = []
    as_of_month = as_of.isoformat()[:7]

    # ---- expected figures from the contract and the history up to as_of ----
    due_m = {m: _is_due_month(m, as_of) for m in MONTHS}
    due_q = {q["key"]: _is_due_quarter(q, as_of) for q in QUARTERS}
    qh_over, rate_of, exp_amt = {}, {}, {}
    for q in QUARTERS:
        used = _used_qh(q, timecards, as_of)
        included = INCLUDED_QH_PER_MONTH * len(q["months"])
        over = max(0, used - included)
        r = _rate(q)
        qh_over[q["key"]] = over
        rate_of[q["key"]] = r
        exp_amt[q["key"]] = (over * r) // QH_PER_HOUR if due_q[q["key"]] else 0
        if due_q[q["key"]] and _pending_qh(q, timecards, as_of):
            unknown.append("quarter ending %s has billable hours still Saved or Submitted; "
                           "overage may not be final" % q["key"])

    # ---- billing events ----
    ret_bills = {m: [] for m in MONTHS}
    tu_bills = {q["key"]: [] for q in QUARTERS}
    seen_bill_ids = set()
    for ev in bills:
        if not isinstance(ev, dict):
            bad["allowed_entries_only"] = True
            continue
        bid = ev.get("id")
        if bid in seen_bill_ids:
            bad["unique_ids"] = True
        seen_bill_ids.add(bid)
        ev_date_s = ev.get("date")
        ed = _parse_date(ev_date_s)
        if ed is None or ed > as_of:
            bad["dates_on_or_before_as_of"] = True
        items = ev.get("items")
        if not isinstance(items, list):
            bad["well_formed"] = True
            continue
        for it in items:
            if not isinstance(it, dict):
                bad["allowed_entries_only"] = True
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad["allowed_entries_only"] = True
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if amt is None:
                bad["well_formed"] = True
                amt = 0
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in ret_bills:
                    bad["allowed_entries_only"] = True
                    continue
                if ev_date_s != m + "-01":
                    bad["invoice_dates"] = True
                ret_bills[m].append(amt)
            elif comp == "true_up":
                qe = it.get("quarter_end")
                if qe not in tu_bills:
                    bad["allowed_entries_only"] = True
                    continue
                if ev_date_s != qe:
                    bad["invoice_dates"] = True
                hq = _int(it.get("hours_q"))
                rt = _int(it.get("rate"))
                if hq is None or rt is None:
                    bad["well_formed"] = True
                    hq, rt = -1, -1
                if hq != qh_over[qe] or rt != rate_of[qe]:
                    bad["true_up_terms"] = True
                if (hq * rt) % QH_PER_HOUR != 0 or amt != (hq * rt) // QH_PER_HOUR:
                    bad["true_up_terms"] = True
                tu_bills[qe].append(amt)
            else:
                bad["allowed_entries_only"] = True

    # ---- recognition lines ----
    nets = {("ret", m): [] for m in MONTHS}
    for q in QUARTERS:
        nets[("tu", q["key"])] = []
    line_by_id = {}
    seen_rec_ids = set()
    for ln in recs:
        if isinstance(ln, dict):
            lid = ln.get("id")
            if lid in seen_rec_ids:
                bad["unique_ids"] = True
            seen_rec_ids.add(lid)
            line_by_id.setdefault(lid, ln)

    for ln in recs:
        if not isinstance(ln, dict):
            bad["allowed_entries_only"] = True
            continue
        src = ln.get("source")
        if not isinstance(src, dict):
            bad["allowed_entries_only"] = True
            continue
        amt = _int(ln.get("amount"))
        if amt is None:
            bad["well_formed"] = True
            amt = 0
        period = ln.get("period")
        if not _valid_month(period) or period > as_of_month:
            bad["dates_on_or_before_as_of"] = True
        t = src.get("type")
        if t == "retainer_fee":
            key = ("ret", src.get("month"))
            if key not in nets:
                bad["allowed_entries_only"] = True
                continue
            if period != src.get("month"):
                bad["period_matches_source"] = True
            nets[key].append(amt)
        elif t == "true_up":
            qe = src.get("quarter_end")
            key = ("tu", qe)
            if key not in nets:
                bad["allowed_entries_only"] = True
                continue
            if period != qe[:7]:
                bad["period_matches_source"] = True
            nets[key].append(amt)
        elif t == "reversal":
            tgt = line_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or tgt is ln:
                bad["reversals_explicit"] = True
                continue
            if not isinstance(reason, str) or not reason.strip() or amt >= 0:
                bad["reversals_explicit"] = True
            tsrc = tgt.get("source") if isinstance(tgt, dict) else None
            key = None
            if isinstance(tsrc, dict):
                if tsrc.get("type") == "retainer_fee":
                    key = ("ret", tsrc.get("month"))
                elif tsrc.get("type") == "true_up":
                    key = ("tu", tsrc.get("quarter_end"))
            if key is None or key not in nets:
                bad["reversals_explicit"] = True
            else:
                nets[key].append(amt)
        else:
            bad["allowed_entries_only"] = True

    # ---- build Z3 invariants ----
    invariants = []
    for name in FLAG_NAMES:
        invariants.append((name, z3.BoolVal(not bad[name])))

    ret_billed = []
    for m in MONTHS:
        exp = RETAINER_CENTS if due_m[m] else 0
        cnt = 1 if due_m[m] else 0
        ret_billed.append(z3.And(
            z3.IntVal(len(ret_bills[m])) == z3.IntVal(cnt),
            _zsum(ret_bills[m]) == z3.IntVal(exp)))
    invariants.append(("retainer_billed_once_per_month", z3.And(*ret_billed)))

    ret_rec = []
    for m in MONTHS:
        exp = RETAINER_CENTS if due_m[m] else 0
        ret_rec.append(_zsum(nets[("ret", m)]) == z3.IntVal(exp))
    invariants.append(("retainer_recognised_per_month", z3.And(*ret_rec)))

    tu_billed = []
    tu_rec = []
    for q in QUARTERS:
        k = q["key"]
        cnt = 1 if due_q[k] else 0
        tu_billed.append(z3.And(
            z3.IntVal(len(tu_bills[k])) == z3.IntVal(cnt),
            _zsum(tu_bills[k]) == z3.IntVal(exp_amt[k])))
        tu_rec.append(_zsum(nets[("tu", k)]) == z3.IntVal(exp_amt[k]))
    invariants.append(("true_up_billed_per_quarter", z3.And(*tu_billed)))
    invariants.append(("true_up_recognised_per_quarter", z3.And(*tu_rec)))

    return {"invariants": invariants, "unknown": unknown}
