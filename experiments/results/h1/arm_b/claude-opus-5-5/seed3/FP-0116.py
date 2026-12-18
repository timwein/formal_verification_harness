import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics / Harborview Regional Transit Authority
# ERP Financials Migration, fixed-fee SOW dated 2026-04-01, plus Change Order No. 1
# ---------------------------------------------------------------------------
AGREEMENT_DATE = "2026-04-01"
TERM_START = "2026-04-06"
TERM_END_BASE = "2026-12-04"
TERM_END_CO1 = "2026-12-14"

MILESTONES_BASE = {
    "M1": 2300000,   # $23,000
    "M2": 6900000,   # $69,000
    "M3": 4600000,   # $46,000
    "M4": 2300000,   # $23,000
    "M5": 6850000,   # $68,500
}
CO1_DATE = "2026-10-02"
M6_NAME = "M6"
M6_AMOUNT = 5015000          # $50,150 (added by CO1)

HOLDBACK_BASE = 4050000      # $40,500
HOLDBACK_CO1 = 4935000       # $40,500 + $8,850
FEE_BASE = 27000000          # $270,000
FEE_CO1 = 32900000           # $270,000 + $59,000

FIRST_PERIOD = "2026-04"


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _valid_date(s):
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except Exception:
        return False


def _valid_period(p):
    if not isinstance(p, str) or len(p) != 7:
        return False
    try:
        y, m = int(p[:4]), int(p[5:7])
        return p[4] == "-" and 1 <= m <= 12 and y > 0
    except Exception:
        return False


def _eom(period):
    y, m = int(period[:4]), int(period[5:7])
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def _next_period(p):
    y, m = int(p[:4]), int(p[5:7])
    m += 1
    if m > 12:
        y, m = y + 1, 1
    return "%04d-%02d" % (y, m)


def _sum(vals):
    vals = list(vals)
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _milestones_at(d):
    ms = dict(MILESTONES_BASE)
    if d >= CO1_DATE:
        ms[M6_NAME] = M6_AMOUNT
    return ms


def _fee_at(d):
    return FEE_CO1 if d >= CO1_DATE else FEE_BASE


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []

    def add(name, cond):
        if isinstance(cond, bool):
            cond = z3.BoolVal(cond)
        inv.append((name, cond))

    if not isinstance(history, dict):
        history = {}
    if not isinstance(ledger, dict):
        ledger = {}
    if not isinstance(action, dict):
        action = {}

    as_of = action.get("as_of")
    if not _valid_date(as_of):
        add("action as_of is a valid date", False)
        return {"invariants": inv, "unknown": []}
    as_of_period = as_of[:7]

    # ---------------- approvals (facts dated on or before as_of) ----------------
    appr = {}
    all_ms = dict(MILESTONES_BASE)
    all_ms[M6_NAME] = M6_AMOUNT
    approvals = history.get("approvals", [])
    if not isinstance(approvals, list):
        approvals = []
    for a in approvals:
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = a.get("actual_date")
        if m not in all_ms or not _valid_date(d) or d > as_of:
            continue
        if m == M6_NAME and d < CO1_DATE:
            continue  # M6 does not exist before CO1 effective date
        if m not in appr or d < appr[m]:
            appr[m] = d

    def approved_by(m, d):
        return m in appr and appr[m] <= d

    def holdback_ent(d):
        base_ms = list(MILESTONES_BASE.keys())
        a5 = all(approved_by(m, d) for m in base_ms)
        last5 = max(appr[m] for m in base_ms) if a5 else None
        if d < CO1_DATE:
            return HOLDBACK_BASE if a5 else 0
        if a5 and approved_by(M6_NAME, d):
            return HOLDBACK_CO1
        if a5 and last5 < CO1_DATE:
            return HOLDBACK_BASE
        return 0

    # ---------------- gather ledger + proposed ----------------
    post = action.get("post", {})
    if not isinstance(post, dict):
        post = {}
        add("post is well formed", False)

    def _lst(container, key):
        v = container.get(key, []) if isinstance(container, dict) else []
        return v if isinstance(v, list) else None

    led_be = _lst(ledger, "billing_events")
    led_rt = _lst(ledger, "recognition")
    new_be = _lst(post, "billing_events")
    new_rt = _lst(post, "recognition")
    if None in (led_be, led_rt, new_be, new_rt):
        add("ledger and post lists are well formed", False)
    led_be = led_be or []
    led_rt = led_rt or []
    new_be = new_be or []
    new_rt = new_rt or []

    events = []
    for e in led_be + new_be:
        if isinstance(e, dict):
            events.append(e)
        else:
            add("billing event is well formed", False)
    lines = []
    for r in led_rt + new_rt:
        if isinstance(r, dict):
            lines.append(r)
        else:
            add("recognition line is well formed", False)

    # ---------------- unique ids ----------------
    be_ids = [e.get("id") for e in events]
    rt_ids = [r.get("id") for r in lines]
    add("billing event ids unique and present",
        all(isinstance(i, str) and i for i in be_ids) and len(set(be_ids)) == len(be_ids))
    add("recognition ids unique and present",
        all(isinstance(i, str) and i for i in rt_ids) and len(set(rt_ids)) == len(rt_ids))

    # ---------------- recognition ----------------
    by_id = {}
    for r in lines:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    ms_net = {m: [] for m in all_ms}
    hb_items = []      # (period, amount)
    all_rev = []
    reversed_count = {}

    for r in lines:
        rid = r.get("id")
        amt = r.get("amount")
        per = r.get("period")
        src = r.get("source")
        tag = str(rid)
        if not _is_int(amt):
            add("recognition amount is integer cents [%s]" % tag, False)
            amt = 0
        if not _valid_period(per):
            add("recognition period valid [%s]" % tag, False)
            continue
        add("recognition period not after action month [%s]" % tag,
            z3.BoolVal(per <= as_of_period))
        all_rev.append(amt)
        if not isinstance(src, dict):
            add("recognition source well formed [%s]" % tag, False)
            continue
        st = src.get("type")
        if st == "milestone":
            m = src.get("milestone")
            valid_ms = _milestones_at(as_of)
            if m not in valid_ms:
                add("recognised milestone exists in contract [%s]" % tag, False)
                continue
            add("milestone revenue only after written acceptance [%s]" % tag,
                m in appr)
            if m in appr:
                add("milestone revenue in month of acceptance [%s]" % tag,
                    z3.BoolVal(per == appr[m][:7]))
            add("milestone revenue equals contract amount [%s]" % tag,
                z3.IntVal(amt) == z3.IntVal(valid_ms[m]))
            ms_net[m].append(amt)
        elif st == "holdback":
            add("holdback revenue positive [%s]" % tag, z3.IntVal(amt) > 0)
            hb_items.append((per, amt))
        elif st == "reversal":
            tgt_id = src.get("reverses")
            reason = src.get("reason")
            add("reversal has a reason [%s]" % tag,
                isinstance(reason, str) and reason.strip() != "")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            if tgt is None or tgt is r:
                add("reversal references an existing line [%s]" % tag, False)
                continue
            tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
            ttype = tsrc.get("type")
            tamt = tgt.get("amount") if _is_int(tgt.get("amount")) else 0
            tper = tgt.get("period")
            add("reversal does not reverse a reversal [%s]" % tag, ttype != "reversal")
            add("reversal exactly negates reversed line [%s]" % tag,
                z3.IntVal(amt) == z3.IntVal(-tamt))
            add("reversal not before reversed line [%s]" % tag,
                _valid_period(tper) and tper <= per)
            reversed_count[tgt_id] = reversed_count.get(tgt_id, 0) + 1
            if ttype == "milestone" and tsrc.get("milestone") in ms_net:
                ms_net[tsrc.get("milestone")].append(amt)
            elif ttype == "holdback":
                hb_items.append((per, amt))
        else:
            add("recognition source type allowed by contract [%s]" % tag, False)

    for tid, c in reversed_count.items():
        add("line reversed at most once [%s]" % tid, c <= 1)

    # milestone completeness / no duplicates
    for m, amt_c in all_ms.items():
        expected = amt_c if m in appr else 0
        add("net milestone revenue matches acceptance [%s]" % m,
            _sum(ms_net[m]) == z3.IntVal(expected))

    # holdback revenue timing: cumulative through each month equals entitlement
    p = FIRST_PERIOD
    months = []
    while p <= as_of_period:
        months.append(p)
        p = _next_period(p)
    extra = sorted(set(pp for pp, _ in hb_items if pp < FIRST_PERIOD))
    for pp in extra + months:
        cum = _sum(a for (q, a) in hb_items if q <= pp)
        ent = holdback_ent(_eom(pp)) if pp >= FIRST_PERIOD else 0
        add("holdback revenue equals entitlement through %s" % pp,
            cum == z3.IntVal(ent))

    add("cumulative revenue within transaction price",
        _sum(all_rev) <= z3.IntVal(_fee_at(as_of)))

    # ---------------- billing ----------------
    ms_bill_count = {m: 0 for m in all_ms}
    hb_bills = []   # (date, amount)
    all_bill = []
    for e in events:
        eid = str(e.get("id"))
        d = e.get("date")
        items = e.get("items")
        if not _valid_date(d):
            add("billing event date valid [%s]" % eid, False)
            continue
        add("billing event not after action date [%s]" % eid, z3.BoolVal(d <= as_of))
        if not isinstance(items, list) or not items:
            add("billing event has items [%s]" % eid, False)
            continue
        for it in items:
            if not isinstance(it, dict):
                add("billing item well formed [%s]" % eid, False)
                continue
            cat = it.get("category")
            amt = it.get("amount")
            if not _is_int(amt):
                add("billing amount is integer cents [%s]" % eid, False)
                amt = 0
            all_bill.append(amt)
            if cat == "Milestone":
                m = it.get("milestone")
                valid_ms = _milestones_at(d)
                if m not in valid_ms:
                    add("billed milestone exists in contract at billing date [%s]" % eid, False)
                    continue
                add("milestone billed only after written acceptance [%s %s]" % (eid, m),
                    approved_by(m, d))
                add("milestone billed at contract amount [%s %s]" % (eid, m),
                    z3.IntVal(amt) == z3.IntVal(valid_ms[m]))
                ms_bill_count[m] += 1
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                add("holdback billing positive [%s]" % eid, z3.IntVal(amt) > 0)
                hb_bills.append((d, amt))
            else:
                add("billing item category allowed by contract [%s]" % eid, False)

    for m in all_ms:
        expected = 1 if m in appr else 0
        add("milestone billed exactly once when accepted [%s]" % m,
            z3.IntVal(ms_bill_count[m]) == z3.IntVal(expected))

    for (d, _a) in hb_bills:
        cum = _sum(a for (q, a) in hb_bills if q <= d)
        add("holdback billed only on Final Acceptance [%s]" % d,
            cum <= z3.IntVal(holdback_ent(d)))
    add("holdback billed equals entitlement",
        _sum(a for (_q, a) in hb_bills) == z3.IntVal(holdback_ent(as_of)))

    add("cumulative billing within total fixed fee",
        _sum(all_bill) <= z3.IntVal(_fee_at(as_of)))

    return {"invariants": inv, "unknown": []}
