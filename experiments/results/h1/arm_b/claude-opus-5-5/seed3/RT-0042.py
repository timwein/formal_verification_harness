import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Revenue Operations Advisory
# Brightwater Advisory Partners, Inc. -> Coppermine Logistics, Inc.
# Agreement dated 2026-03-31. No change orders recorded.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 4, 1)
TERM_END = datetime.date(2026, 9, 30)
TERM_MONTHS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]

MONTHLY_FEE = 700000          # $7,000 in cents
INCLUDED_Q = 160              # 40 hours per month, in quarter-hours
CARRY_CAP_Q = 160             # carried-forward balance never exceeds 40 hours
OVERAGE_RATE = 17500          # $175 per hour, in cents

# Contract Quarters: three-month periods from the start of the Term
QUARTERS = {
    "2026-06-30": ["2026-04", "2026-05", "2026-06"],
    "2026-09-30": ["2026-07", "2026-08", "2026-09"],
}

ALLOWED_BILL_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_TYPES = ("retainer_fee", "true_up", "reversal")


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _eq(a, b):
    """Z3 equality between two python ints; False when either is missing."""
    if a is None or b is None:
        return z3.BoolVal(False)
    return z3.IntVal(a) == z3.IntVal(b)


def _true():
    return z3.BoolVal(True)


def _false():
    return z3.BoolVal(False)


def _check(history, ledger, action):
    inv = []
    unknown = []

    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    as_of = _date(action.get("as_of"))
    if as_of is None:
        inv.append(("valid as_of date", _false()))
        return {"invariants": inv, "unknown": unknown}
    as_of_month = _month(as_of)
    as_of_str = as_of.isoformat()

    # -------------------------------------------------------------------
    # Hours used per month (Approved, billable timecards; days <= as_of)
    # -------------------------------------------------------------------
    tcs = {}
    for idx, tc in enumerate(_list(history.get("timecards"))):
        if not isinstance(tc, dict):
            continue
        key = tc.get("id")
        if not isinstance(key, str):
            key = "__idx_%d" % idx
        tcs[key] = tc
    used = {m: 0 for m in TERM_MONTHS}
    for tc in tcs.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        if ws is None:
            continue
        hrs = _list(tc.get("hours_q"))
        for i, h in enumerate(hrs[:7]):
            hi = _int(h)
            if hi is None or hi <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            m = _month(d)
            if m in used:
                used[m] += hi

    # Monthly overage with capped carry-forward
    overage = {}
    carry = 0
    for m in TERM_MONTHS:
        avail = INCLUDED_Q + carry
        u = used[m]
        overage[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    q_over = {qe: sum(overage[m] for m in ms) for qe, ms in QUARTERS.items()}
    q_amount = {qe: q_over[qe] * OVERAGE_RATE // 4 for qe in QUARTERS}

    # -------------------------------------------------------------------
    # Collect ledger + post
    # -------------------------------------------------------------------
    led_be = [e for e in _list(ledger.get("billing_events")) if isinstance(e, dict)]
    led_rec = [r for r in _list(ledger.get("recognition")) if isinstance(r, dict)]
    raw_post_be = _list(post.get("billing_events"))
    raw_post_rec = _list(post.get("recognition"))
    post_be = [e for e in raw_post_be if isinstance(e, dict)]
    post_rec = [r for r in raw_post_rec if isinstance(r, dict)]

    inv.append(("posted records are well-formed",
                z3.BoolVal(len(post_be) == len(raw_post_be) and len(post_rec) == len(raw_post_rec))))

    all_be = led_be + post_be
    all_rec = led_rec + post_rec

    # Unique ids
    be_ids = [e.get("id") for e in all_be]
    rec_ids = [r.get("id") for r in all_rec]
    inv.append(("billing event ids unique",
                z3.BoolVal(all(isinstance(i, str) for i in be_ids[len(led_be):])
                           and len(set(map(str, be_ids))) == len(be_ids))))
    inv.append(("recognition ids unique",
                z3.BoolVal(all(isinstance(i, str) for i in rec_ids[len(led_rec):])
                           and len(set(map(str, rec_ids))) == len(rec_ids))))

    # -------------------------------------------------------------------
    # Posted billing events
    # -------------------------------------------------------------------
    kind_ok = []
    timing_ok = []
    retainer_ok = []
    trueup_ok = []
    for e in post_be:
        ed = _date(e.get("date"))
        if ed is None or ed > as_of or _month(ed) != as_of_month:
            timing_ok.append(_false())
        items = e.get("items")
        if not isinstance(items, list):
            kind_ok.append(_false())
            continue
        for it in items:
            if not isinstance(it, dict):
                kind_ok.append(_false())
                continue
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ALLOWED_BILL_COMPONENTS:
                kind_ok.append(_false())
                continue
            amt = _int(it.get("amount"))
            if comp == "retainer_fee":
                m = it.get("month")
                ok = (isinstance(m, str) and m in TERM_MONTHS and m == as_of_month
                      and ed is not None and ed.isoformat() == m + "-01")
                retainer_ok.append(z3.And(z3.BoolVal(ok), _eq(amt, MONTHLY_FEE)))
            else:
                qe = it.get("quarter_end")
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                ok = (isinstance(qe, str) and qe in QUARTERS and qe == as_of_str
                      and ed is not None and ed.isoformat() == qe)
                if not ok or hq is None or rate is None or amt is None:
                    trueup_ok.append(_false())
                else:
                    trueup_ok.append(z3.And(
                        z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE),
                        z3.IntVal(hq) == z3.IntVal(q_over[qe]),
                        z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(rate),
                        z3.IntVal(amt) == z3.IntVal(q_amount[qe])))
    inv.append(("billing items are retainer fee or quarterly true-up only", z3.And(*kind_ok) if kind_ok else _true()))
    inv.append(("billing dated within the action month", z3.And(*timing_ok) if timing_ok else _true()))
    inv.append(("retainer fee billed $7,000 on first day of its term month", z3.And(*retainer_ok) if retainer_ok else _true()))
    inv.append(("true-up billed at quarter end for computed overage at $175/h", z3.And(*trueup_ok) if trueup_ok else _true()))

    # Cumulative billing counts
    bill_ret_count = {m: 0 for m in TERM_MONTHS}
    bill_tu_count = {qe: 0 for qe in QUARTERS}
    for e in all_be:
        for it in _list(e.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                continue
            if it.get("component") == "retainer_fee" and it.get("month") in bill_ret_count:
                bill_ret_count[it.get("month")] += 1
            elif it.get("component") == "true_up" and it.get("quarter_end") in bill_tu_count:
                bill_tu_count[it.get("quarter_end")] += 1
    inv.append(("retainer fee billed at most once per month",
                z3.And(*[z3.IntVal(c) <= 1 for c in bill_ret_count.values()])))
    inv.append(("true-up billed at most once per quarter",
                z3.And(*[z3.IntVal(c) <= 1 for c in bill_tu_count.values()])))

    # -------------------------------------------------------------------
    # Recognition: reversals
    # -------------------------------------------------------------------
    by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r
    rev_targets = {}
    for r in all_rec:
        src = _dict(r.get("source"))
        if src.get("type") == "reversal":
            t = src.get("reverses")
            if isinstance(t, str):
                rev_targets[t] = rev_targets.get(t, 0) + 1
    reversed_ids = set(rev_targets.keys())

    rev_ok = []
    for r in post_rec:
        src = _dict(r.get("source"))
        if src.get("type") != "reversal":
            continue
        t = src.get("reverses")
        tgt = by_id.get(t) if isinstance(t, str) else None
        reason = src.get("reason")
        amt = _int(r.get("amount"))
        if tgt is None or _dict(tgt.get("source")).get("type") == "reversal" \
                or not (isinstance(reason, str) and reason.strip()) or amt is None \
                or _int(tgt.get("amount")) is None or rev_targets.get(t, 0) != 1:
            rev_ok.append(_false())
        else:
            rev_ok.append(z3.IntVal(amt) == -z3.IntVal(_int(tgt.get("amount"))))
    inv.append(("reversals undo exactly one earlier line, explicitly", z3.And(*rev_ok) if rev_ok else _true()))

    # -------------------------------------------------------------------
    # Posted recognition lines
    # -------------------------------------------------------------------
    rkind_ok = []
    rperiod_ok = []
    rret_ok = []
    rtu_ok = []
    for r in post_rec:
        src = _dict(r.get("source"))
        typ = src.get("type")
        if typ not in ALLOWED_REC_TYPES:
            rkind_ok.append(_false())
            continue
        period = r.get("period")
        rperiod_ok.append(z3.BoolVal(isinstance(period, str) and period == as_of_month))
        amt = _int(r.get("amount"))
        if typ == "retainer_fee":
            m = src.get("month")
            ok = isinstance(m, str) and m in TERM_MONTHS and m == period and m == as_of_month
            rret_ok.append(z3.And(z3.BoolVal(ok), _eq(amt, MONTHLY_FEE)))
        elif typ == "true_up":
            qe = src.get("quarter_end")
            ok = (isinstance(qe, str) and qe in QUARTERS and qe == as_of_str
                  and period == qe[:7])
            if not ok or amt is None:
                rtu_ok.append(_false())
            else:
                rtu_ok.append(z3.IntVal(amt) == z3.IntVal(q_amount[qe]))
    inv.append(("recognition sources are retainer fee, true-up or reversal only", z3.And(*rkind_ok) if rkind_ok else _true()))
    inv.append(("recognition posted in the action month", z3.And(*rperiod_ok) if rperiod_ok else _true()))
    inv.append(("retainer fee of $7,000 earned in its own term month", z3.And(*rret_ok) if rret_ok else _true()))
    inv.append(("true-up earned in final quarter month for computed overage", z3.And(*rtu_ok) if rtu_ok else _true()))

    # Cumulative effective recognition counts
    rec_ret_count = {m: 0 for m in TERM_MONTHS}
    rec_tu_count = {qe: 0 for qe in QUARTERS}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid in reversed_ids:
            continue
        src = _dict(r.get("source"))
        if src.get("type") == "retainer_fee" and src.get("month") in rec_ret_count:
            rec_ret_count[src.get("month")] += 1
        elif src.get("type") == "true_up" and src.get("quarter_end") in rec_tu_count:
            rec_tu_count[src.get("quarter_end")] += 1
    inv.append(("retainer fee recognised at most once per month",
                z3.And(*[z3.IntVal(c) <= 1 for c in rec_ret_count.values()])))
    inv.append(("true-up recognised at most once per quarter",
                z3.And(*[z3.IntVal(c) <= 1 for c in rec_tu_count.values()])))

    # -------------------------------------------------------------------
    # Completeness for the action month
    # -------------------------------------------------------------------
    if as_of_month in TERM_MONTHS:
        inv.append(("retainer fee for the action month is billed",
                    z3.IntVal(bill_ret_count[as_of_month]) == 1))
        inv.append(("retainer fee for the action month is recognised",
                    z3.IntVal(rec_ret_count[as_of_month]) == 1))
    for qe in QUARTERS:
        if qe[:7] == as_of_month and as_of >= _date(qe) and q_over[qe] > 0:
            inv.append(("quarter overage is billed at quarter end",
                        z3.IntVal(bill_tu_count[qe]) == 1))
            inv.append(("quarter overage is recognised in final quarter month",
                        z3.IntVal(rec_tu_count[qe]) == 1))

    return {"invariants": inv, "unknown": unknown}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("inputs could be evaluated", z3.BoolVal(False))],
                "unknown": []}
