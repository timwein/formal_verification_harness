import z3

PRICE_BASE = 25900000
MS = {"M1": 4000000, "M2": 9950000, "M3": 11950000, "M4": 4900000}
EFFECTIVE = {"M1": "2026-05-25", "M2": "2026-05-25", "M3": "2026-05-25", "M4": "2026-08-26"}
CO1_DATE = "2026-08-26"
CO1_ADD = 4900000


def _I(x):
    return z3.IntVal(int(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    as_of_month = as_of[:7]
    post = action.get("post", {}) or {}
    led_be = list(ledger.get("billing_events", []) or [])
    led_rt = list(ledger.get("recognition", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    new_rt = list(post.get("recognition", []) or [])
    all_be = led_be + new_be
    all_rt = led_rt + new_rt

    price = PRICE_BASE + (CO1_ADD if as_of >= CO1_DATE else 0)

    # approvals known by as_of
    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    def expected(m):
        if m in appr and as_of >= EFFECTIVE[m]:
            return MS[m]
        return 0

    bad_items = 0
    bill_terms = {m: [] for m in MS}
    wrong_amount = 0
    bill_timing = 0
    bill_all_terms = []
    for be in all_be:
        bdate = str(be.get("date", ""))
        if bdate > as_of or not bdate:
            bill_timing += 1
        for it in be.get("items", []) or []:
            amt = it.get("amount", 0)
            amt = amt if isinstance(amt, int) else 0
            bill_all_terms.append(_I(amt))
            if it.get("category") == "Milestone" and it.get("milestone") in MS:
                m = it["milestone"]
                bill_terms[m].append(_I(amt))
                if amt != MS[m]:
                    wrong_amount += 1
                if m not in appr or bdate < appr[m] or bdate < EFFECTIVE[m]:
                    bill_timing += 1
            else:
                bad_items += 1
    for be in new_be:
        if str(be.get("date", "")) != as_of:
            bill_timing += 1

    # recognition
    by_id = {}
    for r in all_rt:
        by_id[r.get("id")] = r
    rec_terms = {m: [] for m in MS}
    rec_all = []
    bad_rec = 0
    rec_timing = 0
    reversed_seen = {}
    bad_rev = 0
    for r in all_rt:
        amt = r.get("amount", 0)
        amt = amt if isinstance(amt, int) else 0
        rec_all.append(_I(amt))
        src = r.get("source", {}) or {}
        t = src.get("type")
        per = str(r.get("period", ""))
        if per > as_of_month or not per:
            rec_timing += 1
        if t == "milestone" and src.get("milestone") in MS:
            m = src["milestone"]
            rec_terms[m].append(_I(amt))
            if m not in appr or per < appr[m][:7] or per < EFFECTIVE[m][:7]:
                rec_timing += 1
            if amt != MS[m]:
                bad_rec += 1
        elif t == "reversal":
            tid = src.get("reverses")
            tgt = by_id.get(tid)
            reason = src.get("reason")
            tsrc = (tgt or {}).get("source", {}) or {}
            if (tgt is None or not reason or tsrc.get("type") != "milestone"
                    or tsrc.get("milestone") not in MS
                    or amt != -(tgt.get("amount", 0) if isinstance(tgt.get("amount", 0), int) else 0)
                    or amt >= 0 or reversed_seen.get(tid)):
                bad_rev += 1
            else:
                rec_terms[tsrc["milestone"]].append(_I(amt))
            reversed_seen[tid] = True
        else:
            bad_rec += 1
    for r in new_rt:
        if str(r.get("period", "")) != as_of_month:
            rec_timing += 1

    # duplicates of ids
    ids = [b.get("id") for b in all_be]
    rids = [r.get("id") for r in all_rt]
    dup = (len(ids) - len(set(ids))) + (len(rids) - len(set(rids)))

    inv = []
    inv.append(("only milestone billing allowed", _I(bad_items) == 0))
    inv.append(("milestone billing amount per item", _I(wrong_amount) == 0))
    inv.append(("billing timing after acceptance", _I(bill_timing) == 0))
    for m in MS:
        inv.append(("billed equals accepted " + m,
                    z3.Sum(bill_terms[m] + [_I(0)]) == _I(expected(m))))
        inv.append(("recognised equals accepted " + m,
                    z3.Sum(rec_terms[m] + [_I(0)]) == _I(expected(m))))
    inv.append(("recognition source and amount valid", _I(bad_rec) == 0))
    inv.append(("reversals explicit and supported", _I(bad_rev) == 0))
    inv.append(("recognition period timing", _I(rec_timing) == 0))
    inv.append(("no duplicate ids", _I(dup) == 0))
    inv.append(("cumulative revenue within price",
                z3.Sum(rec_all + [_I(0)]) <= _I(price)))
    inv.append(("cumulative billing within price",
                z3.Sum(bill_all_terms + [_I(0)]) <= _I(price)))
    return {"invariants": inv, "unknown": []}
