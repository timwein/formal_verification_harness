import z3

PRICE = {"M1": 10800000, "M2": 9000000, "M3": 9000000, "M4": 10800000}
TOTAL = 39600000


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _b(c):
    return z3.BoolVal(bool(c))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    as_m = as_of[:7]
    post = action.get("post") or {}

    appr = {}
    for a in history.get("approvals", []) or []:
        d = str(a.get("actual_date", ""))
        m = a.get("milestone")
        if d and d <= as_of and m in PRICE:
            if m not in appr or d < appr[m]:
                appr[m] = d

    led_be = list(ledger.get("billing_events", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    led_rt = list(ledger.get("recognition", []) or [])
    new_rt = list(post.get("recognition", []) or [])

    inv = []

    # ---- billing
    cnt = {m: 0 for m in PRICE}
    conds_item = []
    other_items = 0
    total_billed = 0
    for tag, evs in (("old", led_be), ("new", new_be)):
        for ev in evs:
            edate = str(ev.get("date", ""))
            for it in ev.get("items", []) or []:
                total_billed += _i(it.get("amount", 0))
                if it.get("category") == "Milestone" and it.get("milestone") in PRICE:
                    m = it.get("milestone")
                    cnt[m] += 1
                    if tag == "new":
                        ok = (m in appr and appr[m] <= edate and edate <= as_of
                              and _i(it.get("amount")) == PRICE[m])
                        conds_item.append(_b(ok))
                else:
                    other_items += 1
    inv.append(("billing items valid (approved, dated, exact amount)",
                z3.And(conds_item) if conds_item else z3.BoolVal(True)))
    inv.append(("only milestone billing allowed",
                z3.IntVal(other_items) == 0))
    inv.append(("milestone billed at most once",
                z3.And([z3.IntVal(cnt[m]) <= 1 for m in PRICE])))
    inv.append(("approved milestones billed",
                z3.And([z3.IntVal(cnt[m]) == 1 for m in PRICE if m in appr] or [z3.BoolVal(True)])))
    inv.append(("billing within fixed fee",
                z3.IntVal(total_billed) <= z3.IntVal(TOTAL)))
    ids = [str(e.get("id")) for e in led_be + new_be]
    inv.append(("billing event ids unique", _b(len(ids) == len(set(ids)))))

    # ---- recognition
    lines = {}
    for r in led_rt + new_rt:
        lines[str(r.get("id"))] = r
    rids = [str(r.get("id")) for r in led_rt + new_rt]
    inv.append(("recognition ids unique", _b(len(rids) == len(set(rids)))))

    net = {m: 0 for m in PRICE}
    bad_src = 0
    total_rec = 0
    conds = []
    for tag, rs in (("old", led_rt), ("new", new_rt)):
        for r in rs:
            src = r.get("source") or {}
            t = src.get("type")
            amt = _i(r.get("amount", 0))
            total_rec += amt
            per = str(r.get("period", ""))
            if t == "milestone" and src.get("milestone") in PRICE:
                m = src["milestone"]
                net[m] += amt
                if tag == "new":
                    ok = (m in appr and per >= appr[m][:7] and per <= as_m
                          and amt == PRICE[m])
                    conds.append(_b(ok))
            elif t == "reversal":
                orig = lines.get(str(src.get("reverses")))
                osrc = (orig or {}).get("source") or {}
                if orig is not None and osrc.get("type") == "milestone" and osrc.get("milestone") in PRICE:
                    net[osrc["milestone"]] += amt
                    if tag == "new":
                        ok = (amt == -_i(orig.get("amount", 0))
                              and bool(str(src.get("reason", "")).strip())
                              and per <= as_m)
                        conds.append(_b(ok))
                else:
                    bad_src += 1
            else:
                bad_src += 1
    inv.append(("recognition lines valid (approved, period, amount)",
                z3.And(conds) if conds else z3.BoolVal(True)))
    inv.append(("only milestone recognition allowed",
                z3.IntVal(bad_src) == 0))
    inv.append(("net milestone recognition within 0..price",
                z3.And([z3.And(z3.IntVal(net[m]) >= 0, z3.IntVal(net[m]) <= PRICE[m])
                        for m in PRICE])))
    inv.append(("approved milestones fully recognised",
                z3.And([z3.IntVal(net[m]) == PRICE[m] for m in PRICE if m in appr]
                       or [z3.BoolVal(True)])))
    inv.append(("cumulative revenue within fixed fee",
                z3.IntVal(total_rec) <= z3.IntVal(TOTAL)))

    return {"invariants": inv, "unknown": []}
