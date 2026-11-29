import z3

def check(history, ledger, action):
    EFF = "2026-04-27"
    BASE = {"M1": 5350000, "M2": 3200000, "M3": 4300000,
            "M4": 4300000, "M5": 3200000, "M6": 6510000}
    M7 = 6205000
    HOLD_OLD, HOLD_NEW = 4740000, 5835000
    TOT_OLD, TOT_NEW = 31600000, 38900000

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    as_of = action.get("as_of")
    if not isinstance(as_of, str):
        as_of = ""
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    def lst(d, k):
        v = d.get(k) if isinstance(d, dict) else None
        return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []

    def amt(x):
        return x if isinstance(x, int) and not isinstance(x, bool) else None

    post_eff = as_of >= EFF
    ms = dict(BASE)
    if post_eff:
        ms["M7"] = M7
    hold = HOLD_NEW if post_eff else HOLD_OLD
    total = TOT_NEW if post_eff else TOT_OLD

    # acceptance dates
    acc = {}
    for a in lst(history, "approvals"):
        m, d = a.get("milestone"), a.get("actual_date")
        if m in ms and isinstance(d, str) and d <= as_of:
            if m not in acc or d < acc[m]:
                acc[m] = d
    dets = [d for d in lst(history, "determinations")
            if isinstance(d.get("date"), str) and d["date"] <= as_of]
    claims = [c for c in lst(history, "claims")
              if c.get("milestone") == "M6" and isinstance(c.get("claimed_date"), str)
              and c["claimed_date"] <= as_of]
    pending = False
    for c in claims:
        ds = [d for d in dets if d.get("judgment") == c.get("judgment")]
        if not ds:
            pending = True
        for d in ds:
            if d.get("granted") is True:
                if "M6" not in acc or d["date"] < acc["M6"]:
                    acc["M6"] = d["date"]
    final = all(m in acc for m in ms)

    # items
    def items_of(src):
        out = []
        for ev in lst(src, "billing_events"):
            its = ev.get("items")
            for it in (its if isinstance(its, list) else []):
                if isinstance(it, dict):
                    out.append((ev, it))
        return out

    led_items = items_of(ledger)
    new_items = items_of(post)
    all_items = led_items + new_items
    led_rec = lst(ledger, "recognition")
    new_rec = lst(post, "recognition")
    all_rec = led_rec + new_rec

    def src(l):
        s = l.get("source")
        return s if isinstance(s, dict) else {}

    def B(x):
        return z3.BoolVal(bool(x))

    inv = []
    unknown = []

    # touching M6 / holdback while pending
    touch = False
    for ev, it in new_items:
        if it.get("milestone") == "M6" or it.get("component") == "holdback_release":
            touch = True
    for l in new_rec:
        s = src(l)
        if s.get("milestone") == "M6" or s.get("type") == "holdback":
            touch = True
    if pending and "M6" not in acc and touch:
        unknown.append("M6 substantial completion claimed; no client determination recorded")

    # billing kinds and per-item rules
    ok_kind = True
    ok_acc = True
    ok_amt = True
    ok_hold = True
    for ev, it in new_items:
        cat = it.get("category")
        a = amt(it.get("amount"))
        if cat == "Milestone":
            m = it.get("milestone")
            if m not in ms:
                ok_kind = False
                continue
            if m not in acc:
                ok_acc = False
            if a != ms[m]:
                ok_amt = False
        elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            if not final:
                ok_hold = False
            if a != hold:
                ok_hold = False
        else:
            ok_kind = False
    inv.append(("billing item kinds allowed", B(ok_kind)))
    inv.append(("milestone billed only after acceptance", B(ok_acc)))
    inv.append(("milestone billing amount matches contract", B(ok_amt)))
    inv.append(("holdback billed only at final acceptance, correct amount", B(ok_hold)))

    # cumulative billing
    bill_m = {}
    bill_h = 0
    for ev, it in all_items:
        a = amt(it.get("amount")) or 0
        if it.get("category") == "Milestone":
            bill_m[it.get("milestone")] = bill_m.get(it.get("milestone"), 0) + a
        elif it.get("component") == "holdback_release":
            bill_h += a
    inv.append(("no duplicate milestone billing",
                z3.And([z3.IntVal(v) <= z3.IntVal(ms.get(k, 0)) for k, v in bill_m.items()]
                       + [z3.BoolVal(True)])))
    inv.append(("no duplicate holdback billing", z3.IntVal(bill_h) <= z3.IntVal(hold)))

    # dates / periods
    ok_dt = all(isinstance(ev.get("date"), str) and ev["date"][:7] == as_of[:7]
                for ev, it in new_items)
    ok_dt = ok_dt and all(l.get("period") == as_of[:7] for l in new_rec)
    inv.append(("posting dated in the action month", B(ok_dt)))

    # recognition
    line_by_id = {}
    for l in all_rec:
        if isinstance(l.get("id"), str):
            line_by_id[l["id"]] = l

    def key(l):
        s = src(l)
        t = s.get("type")
        if t == "milestone":
            return ("m", s.get("milestone"))
        if t == "holdback":
            return ("h", None)
        if t == "reversal":
            r = line_by_id.get(s.get("reverses"))
            if r is not None and src(r).get("type") in ("milestone", "holdback"):
                return key(r)
        return ("x", None)

    ok_rk = True
    ok_ra = True
    ok_rev = True
    for l in new_rec:
        s = src(l)
        t = s.get("type")
        a = amt(l.get("amount"))
        if a is None:
            ok_rk = False
            continue
        if t == "milestone":
            m = s.get("milestone")
            if m not in ms:
                ok_rk = False
                continue
            if m not in acc or a != ms[m]:
                ok_ra = False
        elif t == "holdback":
            if not final or a != hold:
                ok_ra = False
        elif t == "reversal":
            r = line_by_id.get(s.get("reverses"))
            reason = s.get("reason")
            ra = amt(r.get("amount")) if r is not None else None
            if (r is None or ra is None or a >= 0 or -a > ra
                    or not isinstance(reason, str) or not reason.strip()):
                ok_rev = False
        else:
            ok_rk = False
    inv.append(("recognition source kinds allowed", B(ok_rk)))
    inv.append(("revenue only when earned, correct amount", B(ok_ra)))
    inv.append(("reversals explicit and supported", B(ok_rev)))

    net = {}
    tot_rev = 0
    for l in all_rec:
        a = amt(l.get("amount")) or 0
        tot_rev += a
        k = key(l)
        net[k] = net.get(k, 0) + a
    conds = []
    for k, v in net.items():
        if k[0] == "m":
            cap = ms.get(k[1], 0)
        elif k[0] == "h":
            cap = hold
        else:
            cap = 0
        conds.append(z3.IntVal(v) <= z3.IntVal(cap))
    inv.append(("no recognition beyond amount earned", z3.And(conds + [z3.BoolVal(True)])))
    inv.append(("cumulative revenue within transaction price",
                z3.IntVal(tot_rev) <= z3.IntVal(total)))

    # completeness
    comp = []
    for m, d in acc.items():
        comp.append(z3.IntVal(bill_m.get(m, 0)) == z3.IntVal(ms[m]))
        comp.append(z3.IntVal(net.get(("m", m), 0)) == z3.IntVal(ms[m]))
    if final:
        comp.append(z3.IntVal(bill_h) == z3.IntVal(hold))
        comp.append(z3.IntVal(net.get(("h", None), 0)) == z3.IntVal(hold))
    inv.append(("all accepted amounts billed and recognised", z3.And(comp + [z3.BoolVal(True)])))

    return {"invariants": inv, "unknown": unknown}
