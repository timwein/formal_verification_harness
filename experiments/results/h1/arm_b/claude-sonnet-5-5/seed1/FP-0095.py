import z3

EFF = "2026-04-27"
MS = {"M1": 5350000, "M2": 3200000, "M3": 4300000, "M4": 4300000,
      "M5": 3200000, "M6": 6510000, "M7": 6205000}
H_BASE = 4740000
H_CO1 = 5835000


def _ms_in_effect(d):
    return [m for m in MS if m != "M7" or d >= EFF]


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    asof = str(action.get("as_of", ""))
    post = action.get("post") or {}
    inv = []
    unknown = []
    B = z3.BoolVal
    I = z3.IntVal

    inw = _ms_in_effect(asof)
    H = H_CO1 if asof >= EFF else H_BASE

    # acceptance
    appr = {}
    for a in history.get("approvals", []) or []:
        d = str(a.get("actual_date", "9999"))
        if d <= asof:
            m = a.get("milestone")
            appr[m] = min(d, appr.get(m, "9999"))
    dets = [d for d in history.get("determinations", []) or []
            if str(d.get("date", "9999")) <= asof]
    claims = [c for c in history.get("claims", []) or []
              if c.get("milestone") == "M6" and str(c.get("claimed_date", "9999")) <= asof]
    m6_granted = False
    m6_pending = False
    for c in claims:
        ds = [d for d in dets if d.get("judgment") == c.get("judgment")]
        if any(d.get("granted") is True for d in ds):
            m6_granted = True
        if not ds:
            m6_pending = True
    acc = {}
    for m in MS:
        acc[m] = (m in appr) or (m == "M6" and m6_granted)
    pend = {m: (m == "M6" and not acc[m] and m6_pending) for m in MS}

    all_acc = all(acc[m] for m in inw)
    all_pend = all(acc[m] or pend[m] for m in inw)

    led_be = list(ledger.get("billing_events", []) or [])
    post_be = list(post.get("billing_events", []) or [])
    led_rec = list(ledger.get("recognition", []) or [])
    post_rec = list(post.get("recognition", []) or [])

    # ids unique
    ids = [e.get("id") for e in led_be + post_be]
    inv.append(("unique billing ids", B(len(ids) == len(set(ids)))))
    rids = [r.get("id") for r in led_rec + post_rec]
    inv.append(("unique recognition ids", B(len(rids) == len(set(rids)))))
    inv.append(("billing date is as_of",
                B(all(str(e.get("date")) == asof for e in post_be))))
    inv.append(("recognition period is as_of month",
                B(all(str(r.get("period")) == asof[:7] for r in post_rec))))

    def items(events):
        out = []
        for e in events:
            for it in e.get("items", []) or []:
                out.append(it)
        return out

    def classify_bill(it):
        cat = it.get("category")
        if cat == "Milestone":
            return ("ms", it.get("milestone"))
        if cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
            return ("hb", None)
        return ("bad", None)

    bad_kind = False
    bill_ms = {m: [] for m in MS}
    bill_hb = []
    post_bill_items = items(post_be)
    for idx, it in enumerate(items(led_be) + post_bill_items):
        isnew = idx >= len(items(led_be))
        k, m = classify_bill(it)
        amt = it.get("amount", 0)
        amt = amt if isinstance(amt, int) else 0
        if k == "ms" and m in MS:
            bill_ms[m].append((amt, isnew))
        elif k == "hb":
            bill_hb.append((amt, isnew))
        elif isnew:
            bad_kind = True
        else:
            pass
        if k == "ms" and m not in MS and isnew:
            bad_kind = True
    inv.append(("billing entry kinds allowed", B(not bad_kind)))

    # recognition
    rec_by_id = {r.get("id"): r for r in led_rec + post_rec}
    rec_ms = {m: [] for m in MS}
    rec_hb = []
    bad_rec = False
    nlead = len(led_rec)
    for idx, r in enumerate(led_rec + post_rec):
        isnew = idx >= nlead
        s = r.get("source") or {}
        t = s.get("type")
        amt = r.get("amount", 0)
        amt = amt if isinstance(amt, int) else 0
        if t == "reversal":
            tgt = rec_by_id.get(s.get("reverses"))
            ok = (tgt is not None and amt < 0 and bool(s.get("reason")))
            tt = (tgt.get("source") or {}) if tgt else {}
            if ok and amt < 0 and -amt > (tgt.get("amount", 0) if isinstance(tgt.get("amount", 0), int) else 0):
                ok = False
            if not ok and isnew:
                bad_rec = True
            if tgt is not None:
                if tt.get("type") == "milestone" and tt.get("milestone") in MS:
                    rec_ms[tt["milestone"]].append((amt, isnew, True))
                elif tt.get("type") == "holdback":
                    rec_hb.append((amt, isnew, True))
                elif isnew:
                    bad_rec = True
        elif t == "milestone" and s.get("milestone") in MS:
            rec_ms[s["milestone"]].append((amt, isnew, False))
        elif t == "holdback":
            rec_hb.append((amt, isnew, False))
        elif isnew:
            bad_rec = True
    inv.append(("recognition entry kinds allowed", B(not bad_rec)))

    # milestone checks
    for m in MS:
        amt = MS[m]
        bills = bill_ms[m]
        recs = rec_ms[m]
        newb = any(n for _, n in bills)
        newr = any(n and not rv for _, n, rv in recs)
        in_eff = m in inw
        if (newb or newr) and not in_eff:
            inv.append((m + " in effect", B(False)))
        if newb or newr:
            if not acc[m]:
                if pend[m]:
                    unknown.append("M6 substantial completion claimed; no Client determination recorded")
                else:
                    inv.append((m + " accepted before posting", B(False)))
        inv.append((m + " billed once at contract amount",
                    z3.And(B(len(bills) <= 1),
                           *[I(a) == I(amt) for a, _ in bills])))
        pos = [a for a, _, rv in recs if not rv]
        inv.append((m + " recognised once at contract amount",
                    z3.And(B(len(pos) <= 1), *[I(a) == I(amt) for a in pos])))
        net = z3.Sum([I(0)] + [I(a) for a, _, _ in recs])
        billed = z3.Sum([I(0)] + [I(a) for a, _ in bills])
        inv.append((m + " net recognition within amount",
                    z3.And(net >= 0, net <= I(amt))))
        if in_eff and acc[m]:
            inv.append((m + " billed when accepted", billed == I(amt)))
            inv.append((m + " recognised when accepted", net == I(amt)))
        if in_eff and not acc[m] and not pend[m]:
            inv.append((m + " not recognised before acceptance", net == I(0)))

    # holdback
    hb_new_b = any(n for _, n in bill_hb)
    hb_new_r = any(n and not rv for _, n, rv in rec_hb)
    hb_bill = z3.Sum([I(0)] + [I(a) for a, _ in bill_hb])
    hb_rec = z3.Sum([I(0)] + [I(a) for a, _, _ in rec_hb])
    if hb_new_b or hb_new_r:
        if not all_acc:
            if all_pend:
                unknown.append("Final Acceptance depends on M6 substantial completion; no determination recorded")
            else:
                inv.append(("holdback only on final acceptance", B(False)))
    inv.append(("holdback billed within limit", z3.And(hb_bill >= 0, hb_bill <= I(H))))
    inv.append(("holdback recognised within limit", z3.And(hb_rec >= 0, hb_rec <= I(H))))
    if hb_new_b:
        inv.append(("holdback billed in full amount", hb_bill == I(H)))
    if hb_new_r:
        inv.append(("holdback recognised in full amount", hb_rec == I(H)))
    if all_acc:
        inv.append(("holdback billed at final acceptance", hb_bill == I(H)))
        inv.append(("holdback recognised at final acceptance", hb_rec == I(H)))
    else:
        if not all_pend:
            inv.append(("no holdback revenue before final acceptance", hb_rec == I(0)))

    # total cap
    total_fee = sum(MS[m] for m in inw) + H
    tot_rec = z3.Sum([I(0)] + [I(a) for m in MS for a, _, _ in rec_ms[m]] + [I(a) for a, _, _ in rec_hb])
    inv.append(("cumulative revenue within transaction price", tot_rec <= I(total_fee)))

    return {"invariants": inv, "unknown": list(dict.fromkeys(unknown))}
