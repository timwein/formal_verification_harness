import z3
import datetime


def _d(s):
    try:
        return datetime.date.fromisoformat(s).toordinal()
    except Exception:
        return None


MS = {"M1": 8400000, "M2": 8400000, "M3": 8400000, "M4": 8400000,
      "M5": 5600000, "M6": 14000000, "M7": 5200000}
EFF = {"M7": "2025-09-26"}
BASE_PRICE = 53200000
CO1_EFF = "2025-09-26"
CO1_ADD = 5200000


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of_s = action.get("as_of")
    as_of = _d(as_of_s) if isinstance(as_of_s, str) else None
    if as_of is None:
        return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
    ym = (datetime.date.fromordinal(as_of).strftime("%Y-%m"))

    # approvals known by as_of
    appr = {}
    for a in history.get("approvals") or []:
        dd = _d(a.get("actual_date")) if isinstance(a.get("actual_date"), str) else None
        m = a.get("milestone")
        if dd is not None and dd <= as_of:
            if m not in appr or dd < appr[m]:
                appr[m] = dd

    def valid_appr(m):
        # approval date effective for the milestone
        if m not in appr:
            return None
        if m in EFF and appr[m] < _d(EFF[m]):
            return None
        return appr[m]

    old_be = list(ledger.get("billing_events") or [])
    new_be = list(post.get("billing_events") or [])
    old_rc = list(ledger.get("recognition") or [])
    new_rc = list(post.get("recognition") or [])

    bad_items = 0      # structural / unsupported billing
    bad_dates = 0
    bad_amt = 0
    bad_unapproved = 0
    bill_count = {m: 0 for m in MS}
    billed_total = 0
    for idx, ev in enumerate(old_be + new_be):
        isnew = idx >= len(old_be)
        edate = _d(ev.get("date")) if isinstance(ev.get("date"), str) else None
        if isnew:
            if edate is None or edate > as_of or datetime.date.fromordinal(edate).strftime("%Y-%m") != ym:
                bad_dates += 1
        for it in ev.get("items") or []:
            m = it.get("milestone")
            amt = it.get("amount")
            if it.get("category") != "Milestone" or m not in MS or not isinstance(amt, int):
                bad_items += 1
                continue
            bill_count[m] += 1
            billed_total += amt
            if amt != MS[m]:
                bad_amt += 1
            if isnew:
                va = valid_appr(m)
                if va is None or edate is None or edate < va:
                    bad_unapproved += 1

    rec_count = {m: 0 for m in MS}
    rec_total = 0
    bad_rc = 0
    bad_rc_amt = 0
    bad_rc_time = 0
    for idx, ln in enumerate(old_rc + new_rc):
        isnew = idx >= len(old_rc)
        src = ln.get("source") or {}
        m = src.get("milestone")
        amt = ln.get("amount")
        if src.get("type") != "milestone" or m not in MS or not isinstance(amt, int):
            bad_rc += 1
            continue
        rec_count[m] += 1
        rec_total += amt
        if amt != MS[m]:
            bad_rc_amt += 1
        if isnew:
            va = valid_appr(m)
            per = ln.get("period")
            if va is None or not isinstance(per, str):
                bad_rc_time += 1
            else:
                apm = datetime.date.fromordinal(va).strftime("%Y-%m")
                if per < apm or per > ym:
                    bad_rc_time += 1

    # uniqueness of ids
    ids = [e.get("id") for e in old_be + new_be] 
    rids = [e.get("id") for e in old_rc + new_rc]
    dup_ids = (len(ids) - len(set(map(str, ids)))) + (len(rids) - len(set(map(str, rids))))

    price = BASE_PRICE + (CO1_ADD if as_of >= _d(CO1_EFF) else 0)

    I = z3.IntVal
    inv = []
    inv.append(("only milestone billing items", I(bad_items) == 0))
    inv.append(("billing date in month", I(bad_dates) == 0))
    inv.append(("billing amount matches milestone", I(bad_amt) == 0))
    inv.append(("billing only after written acceptance", I(bad_unapproved) == 0))
    inv.append(("no duplicate milestone billing",
                z3.And(*[I(c) <= 1 for c in bill_count.values()])))
    inv.append(("only milestone recognition", I(bad_rc) == 0))
    inv.append(("recognition amount matches milestone", I(bad_rc_amt) == 0))
    inv.append(("recognition timing after acceptance", I(bad_rc_time) == 0))
    inv.append(("no duplicate milestone recognition",
                z3.And(*[I(c) <= 1 for c in rec_count.values()])))
    inv.append(("unique ids", I(dup_ids) == 0))
    inv.append(("revenue within transaction price", I(rec_total) <= I(price)))
    inv.append(("billing within transaction price", I(billed_total) <= I(price)))
    # omissions
    miss_b = sum(1 for m in MS if valid_appr(m) is not None and bill_count[m] == 0)
    miss_r = sum(1 for m in MS if valid_appr(m) is not None and rec_count[m] == 0)
    inv.append(("accepted milestones billed", I(miss_b) == 0))
    inv.append(("accepted milestones recognised", I(miss_r) == 0))
    # recognised without billing/acceptance in total
    extra = sum(1 for m in MS if valid_appr(m) is None and (rec_count[m] > 0 or bill_count[m] > 0))
    inv.append(("nothing for unaccepted milestones", I(extra) == 0))

    return {"invariants": inv, "unknown": []}
