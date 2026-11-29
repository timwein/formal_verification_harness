import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Retainer Services Agreement, Brightwater Advisory
# Partners, Inc. (Provider) / Coppermine Logistics, Inc. (Client).
# Platform Administration Services. Agreement dated 2026-01-16.
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Coppermine Logistics, Inc."
TERM_START = datetime.date(2026, 2, 1)
TERM_END = datetime.date(2026, 7, 31)
TERM_MONTHS = ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"]

# Monthly fee, in cents. Base agreement: $17,600.
# Change Order No. 2 (effective 2026-06-01): $18,800.
MONTHLY_FEE = {
    "2026-02": 1760000, "2026-03": 1760000, "2026-04": 1760000,
    "2026-05": 1760000, "2026-06": 1880000, "2026-07": 1880000,
}

# Included hours per month: 80 hours, i.e. 320 quarter-hours.
INCLUDED_Q = 320

# Cap on the carried-forward balance, in quarter-hours.
# Base agreement: 40 h. Change Order No. 1 (effective 2026-05-01): 80 h.
CARRY_CAP_Q = {
    "2026-02": 160, "2026-03": 160, "2026-04": 160,
    "2026-05": 320, "2026-06": 320, "2026-07": 320,
}

# Overage rate (cents per hour) for overage arising in each month.
# Base agreement: $225. Change Order No. 2 (effective 2026-06-01): $240.
OVERAGE_RATE = {
    "2026-02": 22500, "2026-03": 22500, "2026-04": 22500,
    "2026-05": 22500, "2026-06": 24000, "2026-07": 24000,
}

# Contract Quarters: last day -> months in the quarter.
QUARTERS = {
    "2026-04-30": ["2026-02", "2026-03", "2026-04"],
    "2026-07-31": ["2026-05", "2026-06", "2026-07"],
}

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _valid_period(p):
    if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
        return False
    try:
        y = int(p[:4])
        m = int(p[5:])
        return 1 <= m <= 12 and y > 0
    except Exception:
        return False


def _month_end(m):
    y = int(m[:4])
    mo = int(m[5:])
    return datetime.date(y, mo, calendar.monthrange(y, mo)[1])


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    inv = []
    unknown = []

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action as_of valid", z3.BoolVal(False))],
                "unknown": []}
    as_of_month = as_of.strftime("%Y-%m")
    inv.append(("action as_of valid", z3.BoolVal(True)))

    post = _dict(action.get("post"))

    # ------------------------------------------------------------------
    # Hours used per month (approved billable time dated within the Term
    # and on or before as_of).
    # ------------------------------------------------------------------
    used = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history.get("timecards")):
        if not isinstance(tc, dict):
            continue
        tid = tc.get("id")
        if isinstance(tid, str):
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _date(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for i, h in enumerate(hrs[:7]):
            hv = _int(h)
            if hv is None or hv <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_of or d < TERM_START or d > TERM_END:
                continue
            m = d.strftime("%Y-%m")
            if m in used:
                used[m] += hv

    overage = {}
    bal = 0
    for m in TERM_MONTHS:
        u = used[m]
        avail = INCLUDED_Q + bal
        overage[m] = max(0, u - avail)
        bal = min(CARRY_CAP_Q[m], max(0, avail - u))

    req_tu = {}  # quarter_end -> {rate: hours_q}
    for qe, months in QUARTERS.items():
        r = {}
        for m in months:
            rate = OVERAGE_RATE[m]
            r[rate] = r.get(rate, 0) + overage[m]
        req_tu[qe] = r

    # ------------------------------------------------------------------
    # Gather billing events.
    # ------------------------------------------------------------------
    events = []
    struct_bad = 0
    for ev in _list(ledger.get("billing_events")):
        events.append((ev, False))
    for ev in _list(post.get("billing_events")):
        events.append((ev, True))
    if "billing_events" in post and not isinstance(post.get("billing_events"), list):
        struct_bad += 1

    ev_ids = []
    future_events = 0
    bad_items = 0
    retainer_items = {m: [] for m in TERM_MONTHS}   # (amount, date)
    tu_items = {q: [] for q in QUARTERS}           # (hours, rate, amount, date)
    for ev, is_new in events:
        if not isinstance(ev, dict):
            struct_bad += 1
            continue
        eid = ev.get("id")
        if not isinstance(eid, str):
            struct_bad += 1
        else:
            ev_ids.append(eid)
        ed = _date(ev.get("date"))
        if ed is None:
            struct_bad += 1
            continue
        if is_new and ed > as_of:
            future_events += 1
        items = ev.get("items")
        if not isinstance(items, list):
            struct_bad += 1
            continue
        for it in items:
            if not isinstance(it, dict):
                bad_items += 1
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad_items += 1
                continue
            comp = it.get("component")
            amt = _int(it.get("amount"))
            if comp not in ALLOWED_COMPONENTS or amt is None or amt <= 0:
                bad_items += 1
                continue
            if comp == "retainer_fee":
                m = it.get("month")
                if m not in retainer_items:
                    bad_items += 1
                    continue
                retainer_items[m].append((amt, ed))
            else:
                q = it.get("quarter_end")
                hq = _int(it.get("hours_q"))
                rate = _int(it.get("rate"))
                if q not in tu_items or hq is None or hq <= 0 or rate is None or rate <= 0:
                    bad_items += 1
                    continue
                tu_items[q].append((hq, rate, amt, ed))

    inv.append(("billing events well formed", z3.IntVal(struct_bad) == z3.IntVal(0)))
    inv.append(("billing event ids unique",
                z3.IntVal(len(ev_ids)) == z3.IntVal(len(set(ev_ids)))))
    inv.append(("billing events not dated after as_of",
                z3.IntVal(future_events) == z3.IntVal(0)))
    inv.append(("billing items allowed by contract",
                z3.IntVal(bad_items) == z3.IntVal(0)))

    # Retainer billing per month.
    for m in TERM_MONTHS:
        me = _month_end(m)
        lst = retainer_items[m]
        if me <= as_of:
            conds = [z3.IntVal(len(lst)) == z3.IntVal(1)]
            for amt, ed in lst:
                conds.append(z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE[m]))
                conds.append(z3.IntVal(ed.toordinal()) == z3.IntVal(me.toordinal()))
            inv.append(("retainer fee billed " + m, z3.And(conds)))
        else:
            inv.append(("retainer fee not billed early " + m,
                        z3.IntVal(len(lst)) == z3.IntVal(0)))

    # True-up billing per quarter.
    for qe, months in QUARTERS.items():
        qd = _date(qe)
        lst = tu_items[qe]
        if qd <= as_of:
            allowed_rates = sorted(set(OVERAGE_RATE[m] for m in months))
            conds = []
            for hq, rate, amt, ed in lst:
                conds.append(z3.IntVal(hq) * z3.IntVal(rate) == z3.IntVal(4) * z3.IntVal(amt))
                conds.append(z3.Or([z3.IntVal(rate) == z3.IntVal(r) for r in allowed_rates]))
                conds.append(z3.IntVal(ed.toordinal()) == z3.IntVal(qd.toordinal()))
            for r in allowed_rates:
                conds.append(_sum([hq for hq, rate, _, _ in lst if rate == r])
                             == z3.IntVal(req_tu[qe].get(r, 0)))
            inv.append(("true-up billed " + qe, z3.And(conds) if conds else z3.BoolVal(True)))
        else:
            inv.append(("true-up not billed early " + qe,
                        z3.IntVal(len(lst)) == z3.IntVal(0)))

    # ------------------------------------------------------------------
    # Recognition.
    # ------------------------------------------------------------------
    lines = []
    for ln in _list(ledger.get("recognition")):
        lines.append((ln, False))
    for ln in _list(post.get("recognition")):
        lines.append((ln, True))
    if "recognition" in post and not isinstance(post.get("recognition"), list):
        struct_bad_r = 1
    else:
        struct_bad_r = 0

    rec_ids = []
    by_id = {}
    valid_lines = []
    bad_source = 0
    future_periods = 0
    for ln, is_new in lines:
        if not isinstance(ln, dict):
            struct_bad_r += 1
            continue
        lid = ln.get("id")
        per = ln.get("period")
        amt = _int(ln.get("amount"))
        src = ln.get("source")
        if not isinstance(lid, str) or not _valid_period(per) or amt is None \
                or not isinstance(src, dict):
            struct_bad_r += 1
            continue
        rec_ids.append(lid)
        if per > as_of_month:
            future_periods += 1
        st = src.get("type")
        if st not in ALLOWED_SOURCES:
            bad_source += 1
            continue
        if st == "retainer_fee" and src.get("month") not in MONTHLY_FEE:
            bad_source += 1
            continue
        if st == "true_up" and src.get("quarter_end") not in QUARTERS:
            bad_source += 1
            continue
        if lid not in by_id:
            by_id[lid] = ln
        valid_lines.append(ln)

    inv.append(("recognition lines well formed", z3.IntVal(struct_bad_r) == z3.IntVal(0)))
    inv.append(("recognition ids unique",
                z3.IntVal(len(rec_ids)) == z3.IntVal(len(set(rec_ids)))))
    inv.append(("recognition not in future period",
                z3.IntVal(future_periods) == z3.IntVal(0)))
    inv.append(("recognition sources allowed by contract",
                z3.IntVal(bad_source) == z3.IntVal(0)))

    # Reversals.
    reversed_ids = set()
    rev_bad = 0
    rev_targets = []
    for ln in valid_lines:
        src = ln["source"]
        if src.get("type") != "reversal":
            continue
        tgt_id = src.get("reverses")
        reason = src.get("reason")
        tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
        if tgt is None or tgt["source"].get("type") == "reversal":
            rev_bad += 1
            continue
        tamt = tgt["amount"]
        ok = (tamt > 0 and ln["amount"] == -tamt
              and isinstance(reason, str) and reason.strip() != ""
              and ln["period"] >= tgt["period"]
              and ln["period"] <= as_of_month)
        if not ok:
            rev_bad += 1
            continue
        rev_targets.append(tgt_id)
        reversed_ids.add(tgt_id)
    inv.append(("reversals explicit and valid", z3.IntVal(rev_bad) == z3.IntVal(0)))
    inv.append(("no line reversed twice",
                z3.IntVal(len(rev_targets)) == z3.IntVal(len(set(rev_targets)))))

    active = [ln for ln in valid_lines
              if ln["source"].get("type") != "reversal" and ln["id"] not in reversed_ids]

    for m in TERM_MONTHS:
        me = _month_end(m)
        lst = [ln for ln in active
               if ln["source"].get("type") == "retainer_fee" and ln["source"].get("month") == m]
        if me <= as_of:
            conds = [z3.IntVal(len(lst)) == z3.IntVal(1)]
            for ln in lst:
                conds.append(z3.IntVal(ln["amount"]) == z3.IntVal(MONTHLY_FEE[m]))
                conds.append(z3.BoolVal(ln["period"] == m))
            inv.append(("retainer fee recognised " + m, z3.And(conds)))
        else:
            inv.append(("retainer fee not recognised early " + m,
                        z3.IntVal(len(lst)) == z3.IntVal(0)))

    for qe, months in QUARTERS.items():
        qd = _date(qe)
        final_month = months[-1]
        lst = [ln for ln in active
               if ln["source"].get("type") == "true_up" and ln["source"].get("quarter_end") == qe]
        req_amt = sum(h * r // 4 for r, h in req_tu[qe].items())
        if qd <= as_of:
            if req_amt > 0:
                conds = [z3.IntVal(len(lst)) == z3.IntVal(1)]
                for ln in lst:
                    conds.append(z3.IntVal(ln["amount"]) == z3.IntVal(req_amt))
                    conds.append(z3.BoolVal(ln["period"] == final_month))
                inv.append(("true-up recognised " + qe, z3.And(conds)))
            else:
                inv.append(("no true-up revenue without overage " + qe,
                            z3.IntVal(len(lst)) == z3.IntVal(0)))
        else:
            inv.append(("true-up not recognised early " + qe,
                        z3.IntVal(len(lst)) == z3.IntVal(0)))

    # Cumulative revenue cannot exceed the transaction price earned to date.
    total_rev = sum(ln["amount"] for ln in valid_lines)
    cap = sum(MONTHLY_FEE[m] for m in TERM_MONTHS if _month_end(m) <= as_of)
    cap += sum(sum(h * r // 4 for r, h in req_tu[qe].items())
               for qe in QUARTERS if _date(qe) <= as_of)
    inv.append(("cumulative revenue within entitlement",
                z3.IntVal(total_rev) <= z3.IntVal(cap)))

    return {"invariants": inv, "unknown": unknown}
