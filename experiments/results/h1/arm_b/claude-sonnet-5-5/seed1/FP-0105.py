import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    AMT = {"M1": 8400000, "M2": 8400000, "M3": 8400000, "M4": 8400000,
           "M5": 5600000, "M6": 14000000, "M7": 5200000}
    EFF = {"M7": "2025-09-26"}
    BASE_PRICE = 53200000
    CO1_DATE = "2025-09-26"
    CO1_ADD = 5200000

    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "9999-12-31"))
    as_of_month = as_of[:7]
    post = action.get("post") or {}

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    # approvals effective by as_of
    appr = {}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in AMT and d and d <= as_of and d >= EFF.get(m, "0000-00-00"):
            if m not in appr or d < appr[m]:
                appr[m] = d

    inv = []
    bad_kind = []
    bad_amt = []
    bad_date = []
    bill_count = {m: 0 for m in AMT}
    bill_total = 0

    for e in events:
        ed = str(e.get("date", ""))
        if not ed or ed > as_of:
            bad_date.append("event date")
        for it in e.get("items") or []:
            if it.get("category") != "Milestone":
                bad_kind.append("category")
                continue
            m = it.get("milestone")
            amt = it.get("amount")
            if m not in AMT or not isinstance(amt, int):
                bad_kind.append("milestone")
                continue
            if ed < EFF.get(m, "0000-00-00"):
                bad_date.append("before effective")
            bill_count[m] += 1
            bill_total += amt
            if amt != AMT[m]:
                bad_amt.append(m)
            if m not in appr or ed < appr[m]:
                bad_date.append("billed before acceptance")

    # recognition
    line_by_id = {}
    for r in recs:
        line_by_id[r.get("id")] = r
    net = {m: 0 for m in AMT}
    rec_total = 0
    bad_rec_kind = []
    bad_rec_time = []
    bad_rev = []
    bad_rec_amt = []
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        per = str(r.get("period", ""))
        if not isinstance(amt, int):
            bad_rec_kind.append("amount")
            continue
        if per > as_of_month or not per:
            bad_rec_time.append("future period")
        if t == "milestone":
            m = src.get("milestone")
            if m not in AMT:
                bad_rec_kind.append("milestone")
                continue
            net[m] += amt
            rec_total += amt
            if amt != AMT[m]:
                bad_rec_amt.append(m)
            if m not in appr or per < appr[m][:7]:
                bad_rec_time.append("recognized before acceptance")
        elif t == "reversal":
            tgt = line_by_id.get(src.get("reverses"))
            reason = src.get("reason")
            if not reason or not str(reason).strip():
                bad_rev.append("no reason")
            if amt >= 0:
                bad_rev.append("non-negative")
            if tgt is None:
                bad_rev.append("no target")
                continue
            ts = tgt.get("source") or {}
            if ts.get("type") != "milestone" or ts.get("milestone") not in AMT:
                bad_rev.append("bad target")
                continue
            tamt = tgt.get("amount")
            if isinstance(tamt, int) and -amt > tamt:
                bad_rev.append("too large")
            net[ts["milestone"]] += amt
            rec_total += amt
        else:
            bad_rec_kind.append("type")

    # duplicate ids
    ids = [e.get("id") for e in events]
    rids = [r.get("id") for r in recs]
    dup = len(set(ids)) != len(ids) or len(set(rids)) != len(rids)

    price = BASE_PRICE + (CO1_ADD if as_of >= CO1_DATE else 0)

    inv.append(("only milestone billing allowed", z3.BoolVal(len(bad_kind) == 0)))
    inv.append(("only milestone recognition allowed", z3.BoolVal(len(bad_rec_kind) == 0)))
    inv.append(("billing amount equals milestone amount", z3.BoolVal(len(bad_amt) == 0)))
    inv.append(("billing date after acceptance and effective", z3.BoolVal(len(bad_date) == 0)))
    inv.append(("recognition line amount equals milestone amount", z3.BoolVal(len(bad_rec_amt) == 0)))
    inv.append(("recognition timing", z3.BoolVal(len(bad_rec_time) == 0)))
    inv.append(("reversals explicit and supported", z3.BoolVal(len(bad_rev) == 0)))
    inv.append(("unique ids", z3.BoolVal(not dup)))
    for m in sorted(AMT):
        want = 1 if m in appr else 0
        inv.append(("billed exactly once if accepted: " + m,
                    z3.IntVal(bill_count[m]) == z3.IntVal(want)))
        inv.append(("net revenue equals earned: " + m,
                    z3.IntVal(net[m]) == z3.IntVal(AMT[m] * want)))
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(rec_total) <= z3.IntVal(price)))
    inv.append(("cumulative billing within transaction price",
                z3.IntVal(bill_total) <= z3.IntVal(price)))

    return {"invariants": inv, "unknown": []}
