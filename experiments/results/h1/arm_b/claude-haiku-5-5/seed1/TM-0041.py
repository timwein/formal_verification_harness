import z3
import datetime
import calendar

# ---- Contract figures (integer cents / whole-date values) ----
CONTRACT_RATES = {
    "Solution Architect": 25000,
    "Developer": 17000,
    "Consultant": 17000,
    "Business Analyst": 16500,
    "QA Analyst": 11500,
}
CO1_ROLE = "Engagement Manager"
CO1_RATE = 31500
CO1_EFFECTIVE = datetime.date(2026, 5, 13)
TERM_START = datetime.date(2025, 12, 29)
TERM_END = datetime.date(2026, 6, 8)
NTE = 45400000
ALLOWED_BILLING = {"Timecard"}
ALLOWED_RECOG = {"timecard", "reversal"}
BILLABLE_STATUS = "Approved"


def _parse(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _as_int(x):
    return x if _is_int(x) else 0


def _hours_ok(x):
    return isinstance(x, list) and len(x) == 7 and all(_is_int(v) and v >= 0 for v in x)


def _rate_on(role, day):
    if role in CONTRACT_RATES:
        return CONTRACT_RATES[role]
    if role == CO1_ROLE and day is not None and day >= CO1_EFFECTIVE:
        return CO1_RATE
    return None


def _month_str(d):
    return f"{d.year:04d}-{d.month:02d}"


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _and(xs):
    xs = list(xs)
    if not xs:
        return z3.BoolVal(True)
    if len(xs) == 1:
        return xs[0]
    return z3.And(*xs)


def _zsum(xs):
    acc = z3.IntVal(0)
    for x in xs:
        acc = acc + x
    return acc


def _items(be):
    return [it for it in (be.get("items") or []) if isinstance(it, dict)]


def _src(r):
    s = r.get("source") if isinstance(r, dict) else None
    return s if isinstance(s, dict) else {}


def _be_total(be):
    return sum(_as_int(it.get("amount")) for it in _items(be) if it.get("category") == "Timecard")


def _marks(item, tcs):
    tc_id = item.get("timecard")
    tc = tcs.get(tc_id)
    if tc is None:
        return []
    ws = _parse(tc.get("week_start"))
    wf = _parse(item.get("work_from"))
    wt = _parse(item.get("work_to"))
    ih = item.get("hours_q")
    if ws is None or wf is None or wt is None or not _hours_ok(ih):
        return []
    return [(tc_id, i) for i in range(7)
            if wf <= ws + datetime.timedelta(days=i) <= wt and ih[i] > 0]


def _eval_timecard(item, tcs, asg, as_day):
    out = {"struct": False, "rate": False, "amount": None}
    if item.get("category") != "Timecard":
        return out
    tc = tcs.get(item.get("timecard"))
    if tc is None:
        return out
    a = asg.get(tc.get("assignment"))
    if a is None:
        return out
    role = a.get("role")
    ws = _parse(tc.get("week_start"))
    wf = _parse(item.get("work_from"))
    wt = _parse(item.get("work_to"))
    if ws is None or wf is None or wt is None:
        return out
    tch = tc.get("hours_q")
    ih = item.get("hours_q")
    rate = item.get("rate")
    if not _hours_ok(tch) or not _hours_ok(ih) or not _is_int(rate):
        return out
    if tc.get("status") != BILLABLE_STATUS or tc.get("billable") is not True:
        return out
    if not (ws <= wf <= wt):
        return out
    if wt > ws + datetime.timedelta(days=6):
        return out
    if wt > as_day:
        return out
    if wf < TERM_START or wt > TERM_END:
        return out
    days = [i for i in range(7) if wf <= ws + datetime.timedelta(days=i) <= wt]
    if not days:
        return out
    for i in range(7):
        want = tch[i] if i in days else 0
        if ih[i] != want:
            return out
    rates = [_rate_on(role, ws + datetime.timedelta(days=i)) for i in days]
    rate_ok = all(r is not None and r == rate for r in rates)
    out["struct"] = True
    out["rate"] = rate_ok
    out["amount"] = (sum(ih[i] for i in days) * rate) // 4 if rate_ok else None
    return out


def _check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_day = _parse(action.get("as_of"))
    if as_day is None:
        return {"invariants": [("action has a valid as_of date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") or {}
    led_be = [b for b in (ledger.get("billing_events") or []) if isinstance(b, dict)]
    led_rec = [r for r in (ledger.get("recognition") or []) if isinstance(r, dict)]
    new_be = [b for b in (post.get("billing_events") or []) if isinstance(b, dict)]
    new_rec = [r for r in (post.get("recognition") or []) if isinstance(r, dict)]
    all_be = led_be + new_be
    all_rec = led_rec + new_rec

    tcs = {t.get("id"): t for t in (history.get("timecards") or []) if isinstance(t, dict)}
    asg = {a.get("id"): a for a in (history.get("assignments") or []) if isinstance(a, dict)}

    be_by_id = {}
    for be in all_be:
        be_by_id.setdefault(be.get("id"), be)
    led_rec_by_id = {}
    for r in led_rec:
        led_rec_by_id.setdefault(r.get("id"), r)

    # ---- hours already billed (ledger first, then new items in order) ----
    billed = set()
    for be in led_be:
        for it in _items(be):
            if it.get("category") == "Timecard":
                billed.update(_marks(it, tcs))
    new_overlap = False
    new_all_items = []
    new_tc_items = []
    for be in new_be:
        for it in _items(be):
            new_all_items.append(it)
            if it.get("category") == "Timecard":
                new_tc_items.append(it)
                marks = _marks(it, tcs)
                if any(m in billed for m in marks):
                    new_overlap = True
                billed.update(marks)

    evals = [_eval_timecard(it, tcs, asg, as_day) for it in new_tc_items]

    inv = []

    # 1. billing dated on month-end as_of
    inv.append(("billing dated on month-end as_of",
                z3.BoolVal(_is_month_end(as_day) and
                           all(_parse(be.get("date")) == as_day for be in new_be))))

    # 2. ids unique
    be_ids = [be.get("id") for be in all_be]
    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("ids unique",
                z3.BoolVal(len(be_ids) == len(set(be_ids)) and len(rec_ids) == len(set(rec_ids)))))

    # 3. billing categories permitted
    inv.append(("billing categories permitted",
                z3.BoolVal(all(it.get("category") in ALLOWED_BILLING for it in new_all_items))))

    # 4. recognition sources permitted
    inv.append(("recognition sources permitted",
                z3.BoolVal(all(_src(r).get("type") in ALLOWED_RECOG for r in new_rec))))

    # 5. timecard items structurally valid
    inv.append(("timecard items approved, billable, in term, to date, within own week",
                z3.BoolVal(all(ev["struct"] for ev in evals))))

    # 6. rates by role and work date (CO1 from 2026-05-13)
    inv.append(("rates by role and work date (CO1 from 2026-05-13)",
                z3.BoolVal(all(ev["rate"] for ev in evals))))

    # 7. no hours billed twice
    inv.append(("no hours billed twice", z3.BoolVal(not new_overlap)))

    # 8. item amount = hours x rate / 4
    amt_exprs = []
    for it, ev in zip(new_tc_items, evals):
        stated = it.get("amount")
        if ev["amount"] is None or not _is_int(stated):
            amt_exprs.append(z3.BoolVal(False))
        else:
            amt_exprs.append(z3.IntVal(stated) == z3.IntVal(ev["amount"]))
    inv.append(("item amount = hours x rate / 4", _and(amt_exprs)))

    # 9. cumulative billing within NTE
    all_tc_amounts = [z3.IntVal(_as_int(it.get("amount")))
                      for be in all_be for it in _items(be) if it.get("category") == "Timecard"]
    inv.append(("cumulative billing within not-to-exceed",
                _zsum(all_tc_amounts) <= z3.IntVal(NTE)))

    # 10. new timecard revenue equals its invoice, in invoice month
    tc_line_exprs = []
    for r in new_rec:
        src = _src(r)
        if src.get("type") != "timecard":
            continue
        be = be_by_id.get(src.get("billing_event"))
        bd = _parse(be.get("date")) if be is not None else None
        amount = r.get("amount")
        if be is None or bd is None or not _is_int(amount) or _month_str(bd) != r.get("period"):
            tc_line_exprs.append(z3.BoolVal(False))
        else:
            tc_line_exprs.append(z3.IntVal(amount) == z3.IntVal(_be_total(be)))
    inv.append(("timecard revenue equals invoice, in invoice month", _and(tc_line_exprs)))

    # 11. each invoice with timecard items recognised once, in full (reversals net)
    comp_exprs = []
    seen_bids = set()
    for be in all_be:
        bid = be.get("id")
        if bid in seen_bids:
            continue
        seen_bids.add(bid)
        if not any(it.get("category") == "Timecard" for it in _items(be)):
            continue
        lines = [r for r in all_rec
                 if _src(r).get("type") == "timecard" and _src(r).get("billing_event") == bid]
        line_ids = {r.get("id") for r in lines}
        revs = [r for r in all_rec
                if _src(r).get("type") == "reversal" and r.get("reverses") in line_ids]
        count_ok = len(lines) == 1
        net = _zsum([z3.IntVal(_as_int(r.get("amount"))) for r in lines + revs])
        comp_exprs.append(z3.And(z3.BoolVal(count_ok),
                                 net == z3.IntVal(_be_total(be))))
    inv.append(("each invoice recognised once, in full", _and(comp_exprs)))

    # 12. reversals undo one earlier ledger line in full, once, with reason, in this month
    rev_exprs = []
    for r in new_rec:
        src = _src(r)
        if src.get("type") != "reversal":
            continue
        tid = r.get("reverses")
        target = led_rec_by_id.get(tid)
        reason = src.get("reason", r.get("reason"))
        reason_ok = isinstance(reason, str) and reason.strip() != ""
        count_rev = sum(1 for x in all_rec
                        if _src(x).get("type") == "reversal" and x.get("reverses") == tid)
        flags = (target is not None and
                 _src(target).get("type") != "reversal" and
                 count_rev == 1 and
                 reason_ok and
                 r.get("period") == _month_str(as_day) and
                 _is_int(r.get("amount")) and
                 target is not None and _is_int(target.get("amount")))
        if not flags:
            rev_exprs.append(z3.BoolVal(False))
        else:
            rev_exprs.append(z3.IntVal(r.get("amount")) == z3.IntVal(-target.get("amount")))
    inv.append(("reversals undo one earlier line in full, once, with reason", _and(rev_exprs)))

    # 13. cumulative recognition within NTE
    all_rec_amounts = [z3.IntVal(_as_int(r.get("amount"))) for r in all_rec]
    inv.append(("cumulative recognition within not-to-exceed",
                _zsum(all_rec_amounts) <= z3.IntVal(NTE)))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("input is well-formed", z3.BoolVal(False))], "unknown": []}
