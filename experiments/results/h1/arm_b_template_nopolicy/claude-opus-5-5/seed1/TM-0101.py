import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration (T&M SOW)
# Provider: Sablewood Analytics, Inc.   Client: Orchard Valley Health System
# Agreement date 2026-04-27.  No change orders have been executed.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 5, 18)
TERM_END = datetime.date(2027, 2, 9)

RATES = {  # cents per hour, by role
    "Senior Consultant": 20500,
    "Developer": 19500,
    "Business Analyst": 15000,
    "QA Analyst": 13000,
    "Project Coordinator": 13000,
}

NTE_CENTS = 110200000  # $1,102,000 not-to-exceed for hourly services

CHANGE_ORDERS = []  # none

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _is_month_end(d):
    return d is not None and d.day == calendar.monthrange(d.year, d.month)[1]


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _all(conds):
    conds = list(conds)
    if not conds:
        return z3.BoolVal(True)
    return z3.And(*conds)


def _check(history, ledger, action):
    I = z3.IntVal
    F = z3.BoolVal(False)
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    as_of = _d(action.get("as_of"))
    post = _dct(action.get("post"))
    as_of_ok = as_of is not None
    eff_as_of = as_of if as_of_ok else datetime.date(1900, 1, 1)
    as_of_period = eff_as_of.strftime("%Y-%m")

    # ---------------- history ----------------
    roles = {}
    for a in _lst(history.get("assignments")):
        a = _dct(a)
        if isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")

    tcs = {}
    for tc in _lst(history.get("timecards")):
        tc = _dct(tc)
        ws = _d(tc.get("week_start"))
        if isinstance(tc.get("id"), str) and ws is not None and ws <= eff_as_of:
            tcs[tc["id"]] = tc

    def tc_role(tc):
        return roles.get(tc.get("assignment"))

    def tc_ok(tc):
        return tc.get("status") == "Approved" and tc.get("billable") is True

    def hours_on(tc, d):
        ws = _d(tc.get("week_start"))
        if ws is None:
            return 0
        idx = (d - ws).days
        h = _lst(tc.get("hours_q"))
        if 0 <= idx < 7 and idx < len(h):
            v = _i(h[idx])
            return v if v is not None and v > 0 else 0
        return 0

    def elig(tc, f, t):
        ws = _d(tc.get("week_start"))
        if ws is None or f is None or t is None:
            return 0
        lo = max(f, ws, TERM_START)
        hi = min(t, ws + datetime.timedelta(days=6), TERM_END, eff_as_of)
        total = 0
        d = lo
        while d <= hi:
            total += hours_on(tc, d)
            d += datetime.timedelta(days=1)
        return total

    # ---------------- billing ----------------
    ledger_bes = _lst(ledger.get("billing_events"))
    post_bes = _lst(post.get("billing_events"))

    c_be_date, c_cat, c_tc_status, c_dates, c_hours, c_rate, c_amount = [], [], [], [], [], [], []
    c_struct = []
    all_items = []  # (be_id, item, is_post)
    be_time_total = {}
    be_ids = []

    for is_post, bes in ((False, ledger_bes), (True, post_bes)):
        for be in bes:
            if not isinstance(be, dict):
                if is_post:
                    c_struct.append(F)
                continue
            bid = be.get("id")
            be_ids.append(bid)
            items = be.get("items")
            if is_post:
                bd = _d(be.get("date"))
                if bd is None or not as_of_ok or not _is_month_end(as_of):
                    c_be_date.append(F)
                else:
                    c_be_date.append(I(bd.toordinal()) == I(as_of.toordinal()))
                if not isinstance(bid, str) or not isinstance(items, list) or len(items) == 0:
                    c_struct.append(F)
            total = 0
            for it in _lst(items):
                if not isinstance(it, dict):
                    if is_post:
                        c_cat.append(F)
                    continue
                cat = it.get("category")
                if is_post and cat not in ALLOWED_ITEM_CATEGORIES:
                    c_cat.append(F)
                if cat == "Timecard":
                    all_items.append((bid, it, is_post))
                    amt = _i(it.get("amount"))
                    if amt is not None:
                        total += amt
            if isinstance(bid, str):
                be_time_total[bid] = be_time_total.get(bid, 0) + total

    for bid, it, is_post in all_items:
        if not is_post:
            continue
        tc = tcs.get(it.get("timecard"))
        if tc is None:
            c_tc_status.append(F)
            continue
        c_tc_status.append(z3.BoolVal(tc_ok(tc)))
        f, t = _d(it.get("work_from")), _d(it.get("work_to"))
        ws = _d(tc.get("week_start"))
        if f is None or t is None or ws is None or not as_of_ok:
            c_dates.append(F)
        else:
            we = ws + datetime.timedelta(days=6)
            c_dates.append(z3.And(
                I(ws.toordinal()) <= I(f.toordinal()),
                I(f.toordinal()) <= I(t.toordinal()),
                I(t.toordinal()) <= I(we.toordinal()),
                I(TERM_START.toordinal()) <= I(f.toordinal()),
                I(t.toordinal()) <= I(TERM_END.toordinal()),
                I(t.toordinal()) <= I(as_of.toordinal()),
            ))
        h = _i(it.get("hours_q"))
        if h is None:
            c_hours.append(F)
        else:
            c_hours.append(z3.And(I(h) > 0, I(h) <= I(elig(tc, f, t))))
        role = tc_role(tc)
        rate = _i(it.get("rate"))
        if role not in RATES or rate is None:
            c_rate.append(F)
        else:
            c_rate.append(I(rate) == I(RATES[role]))
        amt = _i(it.get("amount"))
        if amt is None or rate is None or h is None:
            c_amount.append(F)
        else:
            c_amount.append(I(amt) * 4 == I(h) * I(rate))

    # duplicates / overlaps
    c_dup = []
    if len([b for b in be_ids if isinstance(b, str)]) != len(set(b for b in be_ids if isinstance(b, str))):
        c_dup.append(F)
    by_tc = {}
    for rec in all_items:
        by_tc.setdefault(rec[1].get("timecard"), []).append(rec)
    for tcid, recs in by_tc.items():
        for i in range(len(recs)):
            for j in range(i + 1, len(recs)):
                a, b = recs[i], recs[j]
                if not (a[2] or b[2]):
                    continue
                af, at = _d(a[1].get("work_from")), _d(a[1].get("work_to"))
                bf, bt = _d(b[1].get("work_from")), _d(b[1].get("work_to"))
                if None in (af, at, bf, bt):
                    c_dup.append(F)
                else:
                    c_dup.append(z3.Or(I(at.toordinal()) < I(bf.toordinal()),
                                       I(bt.toordinal()) < I(af.toordinal())))
        tc = tcs.get(tcid)
        if tc is not None and any(r[2] for r in recs):
            ws = _d(tc.get("week_start"))
            billed = sum((_i(r[1].get("hours_q")) or 0) for r in recs)
            full = elig(tc, ws, ws + datetime.timedelta(days=6)) if ws else 0
            c_dup.append(I(billed) <= I(full))

    # NTE
    billed_total = sum((_i(r[1].get("amount")) or 0) for r in all_items)
    c_nte = [I(billed_total) <= I(NTE_CENTS)]

    # completeness: all approved billable hours through as_of invoiced (subject to NTE)
    uncovered = 0
    min_q = None
    for tcid, tc in tcs.items():
        if not tc_ok(tc):
            continue
        role = tc_role(tc)
        if role not in RATES:
            continue
        ws = _d(tc.get("week_start"))
        full = elig(tc, ws, ws + datetime.timedelta(days=6))
        billed = sum((_i(r[1].get("hours_q")) or 0) for r in by_tc.get(tcid, []))
        gap = full - billed
        if gap > 0:
            uncovered += gap * RATES[role] // 4
            q = RATES[role] // 4
            min_q = q if min_q is None else min(min_q, q)
    if uncovered == 0:
        c_complete = [I(uncovered) == I(0)]
    else:
        c_complete = [z3.Or(I(uncovered) == I(0), I(NTE_CENTS) - I(billed_total) < I(min_q))]

    # ---------------- recognition ----------------
    ledger_rec = _lst(ledger.get("recognition"))
    post_rec = _lst(post.get("recognition"))
    c_rec_form, c_rev, c_rec_match = [], [], []
    lines = {}
    all_lines = []
    for is_post, recs in ((False, ledger_rec), (True, post_rec)):
        for ln in recs:
            if not isinstance(ln, dict):
                if is_post:
                    c_rec_form.append(F)
                continue
            all_lines.append((ln, is_post))
            if isinstance(ln.get("id"), str):
                if ln["id"] in lines:
                    c_rec_form.append(F)
                lines[ln["id"]] = ln
            elif is_post:
                c_rec_form.append(F)

    rev_count = {}
    for ln, is_post in all_lines:
        src = _dct(ln.get("source"))
        if src.get("type") == "reversal":
            rev_count[src.get("reverses")] = rev_count.get(src.get("reverses"), 0) + 1

    referenced = set()
    for ln, is_post in all_lines:
        src = _dct(ln.get("source"))
        st = src.get("type")
        amt = _i(ln.get("amount"))
        if st == "timecard":
            referenced.add(src.get("billing_event"))
        if not is_post:
            continue
        if ln.get("period") != as_of_period or not as_of_ok or st not in ALLOWED_REC_SOURCES or amt is None:
            c_rec_form.append(F)
            continue
        if st == "timecard":
            if src.get("billing_event") not in be_time_total:
                c_rec_form.append(F)
        elif st == "reversal":
            tgt = lines.get(src.get("reverses"))
            reason = src.get("reason")
            if (tgt is None or _dct(tgt.get("source")).get("type") == "reversal"
                    or _i(tgt.get("amount")) is None
                    or not isinstance(reason, str) or not reason.strip()
                    or rev_count.get(src.get("reverses"), 0) > 1):
                c_rev.append(F)
            else:
                c_rev.append(z3.And(I(amt) < I(0), I(amt) == -I(_i(tgt.get("amount")))))

    post_be_ids = set(be.get("id") for be in post_bes if isinstance(be, dict))
    check_bes = set(b for b in be_time_total) & (referenced | post_be_ids | set(be_time_total))
    for bid in check_bes:
        net = 0
        for ln, _p in all_lines:
            src = _dct(ln.get("source"))
            a = _i(ln.get("amount")) or 0
            if src.get("type") == "timecard" and src.get("billing_event") == bid:
                net += a
            elif src.get("type") == "reversal":
                tgt = lines.get(src.get("reverses"))
                if tgt is not None:
                    ts = _dct(tgt.get("source"))
                    if ts.get("type") == "timecard" and ts.get("billing_event") == bid:
                        net += a
        c_rec_match.append(I(net) == I(be_time_total[bid]))

    rec_total = sum((_i(ln.get("amount")) or 0) for ln, _p in all_lines)
    c_rec_cap = [z3.And(I(rec_total) >= I(0), I(rec_total) <= I(NTE_CENTS))]

    invariants = [
        ("well-formed postings", _all(c_struct)),
        ("invoice dated on as_of month end", _all(c_be_date)),
        ("only hourly timecard items billable", _all(c_cat)),
        ("timecard exists, approved and billable", _all(c_tc_status)),
        ("work dates within week, term and as_of", _all(c_dates)),
        ("hours match timecard hours", _all(c_hours)),
        ("rate equals role rate", _all(c_rate)),
        ("amount equals hours times rate", _all(c_amount)),
        ("no duplicate billing", _all(c_dup)),
        ("not-to-exceed $1,102,000", _all(c_nte)),
        ("all approved billable hours invoiced", _all(c_complete)),
        ("recognition lines well-formed and in period", _all(c_rec_form)),
        ("reversals explicit and exact", _all(c_rev)),
        ("revenue equals amount invoiced per invoice", _all(c_rec_match)),
        ("cumulative revenue within transaction price", _all(c_rec_cap)),
    ]
    return {"invariants": invariants, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input could not be validated", z3.BoolVal(False))],
                "unknown": []}
