import z3

EFF = "2026-10-02"
MS = {"M1": 2300000, "M2": 6900000, "M3": 4600000, "M4": 2300000,
      "M5": 6850000, "M6": 5015000}
BASE_HB = 4050000
NEW_HB = 4935000
BASE_TP = 27000000
NEW_TP = 32900000


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    month = as_of[:7]
    post = action.get("post") or {}
    inv = []
    bad = []  # structural problems

    # acceptance
    acc = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m not in MS or not d or d > as_of:
            continue
        if m == "M6" and d < EFF:
            continue
        if m not in acc or d < acc[m]:
            acc[m] = d
    base5 = all(m in acc for m in ["M1", "M2", "M3", "M4", "M5"])
    f5 = max([acc[m] for m in ["M1", "M2", "M3", "M4", "M5"]]) if base5 else None
    if as_of < EFF:
        hb_req = BASE_HB if base5 else 0
        tp = BASE_TP
    else:
        tp = NEW_TP
        if base5 and "M6" in acc:
            hb_req = NEW_HB
        elif base5 and f5 < EFF:
            hb_req = BASE_HB
        else:
            hb_req = 0
    ms_req = {m: (MS[m] if m in acc and (m != "M6" or as_of >= EFF) else 0) for m in MS}

    # billing
    bill = {m: 0 for m in MS}
    bill["HB"] = 0
    ids = []
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    npost_ev = len(post.get("billing_events", []) or [])
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            bad.append("malformed billing event")
            continue
        ids.append(ev.get("id"))
        if idx >= len(events) - npost_ev:
            d = str(ev.get("date", ""))
            if d[:7] != month or d > as_of:
                bad.append("billing date outside posting month")
        for it in ev.get("items", []) or []:
            if not isinstance(it, dict):
                bad.append("malformed item")
                continue
            amt = it.get("amount")
            cat = it.get("category")
            if not _isint(amt) or amt <= 0:
                bad.append("bad amount")
                continue
            if cat == "Milestone" and it.get("milestone") in MS:
                bill[it["milestone"]] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                bill["HB"] += amt
            else:
                bad.append("billing item kind not allowed")

    # recognition
    rec = {m: 0 for m in MS}
    rec["HB"] = 0
    lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    npost_rec = len(post.get("recognition", []) or [])
    byid = {}
    for l in lines:
        if isinstance(l, dict):
            byid[l.get("id")] = l
    reversed_ids = set()

    def key_of(l):
        s = l.get("source") or {}
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in MS:
            return s["milestone"]
        if t == "holdback":
            return "HB"
        return None

    for idx, l in enumerate(lines):
        if not isinstance(l, dict):
            bad.append("malformed line")
            continue
        ids.append(l.get("id"))
        if idx >= len(lines) - npost_rec:
            if str(l.get("period", "")) != month:
                bad.append("recognition period not posting month")
        amt = l.get("amount")
        if not _isint(amt):
            bad.append("bad recognition amount")
            continue
        s = l.get("source") or {}
        t = s.get("type")
        if t == "reversal":
            tgt = byid.get(s.get("reverses"))
            if (tgt is None or not s.get("reason") or tgt is l
                    or s.get("reverses") in reversed_ids):
                bad.append("unsupported reversal")
                continue
            reversed_ids.add(s.get("reverses"))
            k = key_of(tgt)
            if k is None or not _isint(tgt.get("amount")) or amt != -tgt["amount"]:
                bad.append("reversal mismatch")
                continue
            rec[k] += amt
        else:
            k = key_of(l)
            if k is None:
                bad.append("recognition kind not allowed")
                continue
            if amt <= 0:
                bad.append("non-positive recognition")
                continue
            rec[k] += amt

    # unique ids
    clean = [i for i in ids if i is not None]
    if len(clean) != len(ids) or len(set(clean)) != len(clean):
        bad.append("duplicate or missing ids")

    inv.append(("structure valid: only allowed entries, dates, periods, ids",
                z3.BoolVal(len(bad) == 0)))
    for m in MS:
        inv.append(("billing " + m + " equals accepted amount",
                    z3.IntVal(bill[m]) == z3.IntVal(ms_req[m])))
        inv.append(("recognition " + m + " equals accepted amount",
                    z3.IntVal(rec[m]) == z3.IntVal(ms_req[m])))
    inv.append(("holdback billing equals earned holdback",
                z3.IntVal(bill["HB"]) == z3.IntVal(hb_req)))
    inv.append(("holdback recognition equals earned holdback",
                z3.IntVal(rec["HB"]) == z3.IntVal(hb_req)))
    inv.append(("cumulative revenue within transaction price",
                z3.Sum([z3.IntVal(v) for v in rec.values()]) <= z3.IntVal(tp)))
    return {"invariants": inv, "unknown": []}
