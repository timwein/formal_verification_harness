import z3

FEE = 61000000
MS = {"M1": 23200000, "M2": 17400000, "M3": 17350000}
HOLD = 3050000
M2_NAME = "M2"


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", "9999-12-31"))
    post = action.get("post") or {}
    bes = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    unknown = []

    # acceptance dates
    ed = {m: None for m in MS}
    for a in history.get("approvals") or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", "9999"))
        if m in ed and d <= as_of and (ed[m] is None or d < ed[m]):
            ed[m] = d
    # M2 substantial completion
    dets = [d for d in (history.get("determinations") or []) if str(d.get("date", "9999")) <= as_of]
    pending = False
    for c in history.get("claims") or []:
        if c.get("milestone") == M2_NAME and str(c.get("claimed_date", "9999")) <= as_of:
            ds = [d for d in dets if d.get("judgment") == c.get("judgment")]
            granted = [d for d in ds if d.get("granted") is True]
            if granted:
                gd = min(str(d["date"]) for d in granted)
                if ed[M2_NAME] is None or gd < ed[M2_NAME]:
                    ed[M2_NAME] = gd
            elif not ds:
                pending = True
    if ed[M2_NAME] is not None:
        pending = False
    final = None
    if all(ed[m] is not None for m in MS):
        final = max(ed.values())
    hold_pending = final is None and pending and all(ed[m] is not None for m in ("M1", "M3"))

    def pend_for(key):
        return (key == M2_NAME and pending) or (key == "HOLD" and hold_pending)

    def earned(key):
        return final if key == "HOLD" else ed[key]

    bad = {k: False for k in ["cat", "ms", "amt", "timing", "dup", "rsrc", "ramt", "rtime",
                              "rev", "ids", "rate"]}
    bcount = {k: 0 for k in list(MS) + ["HOLD"]}
    total_billed = 0
    touched_pending = False
    ids = set()
    for e in bes:
        eid = e.get("id")
        if eid in ids:
            bad["ids"] = True
        ids.add(eid)
        edate = str(e.get("date", "9999-12-31"))
        if edate > as_of:
            bad["timing"] = True
        for it in e.get("items") or []:
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if amt is None:
                bad["amt"] = True
                continue
            total_billed += amt
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in MS:
                    bad["ms"] = True
                    continue
                key = m
                exp = MS[m]
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                key = "HOLD"
                exp = HOLD
            else:
                bad["cat"] = True
                continue
            bcount[key] += 1
            if amt != exp:
                bad["amt"] = True
            if pend_for(key):
                touched_pending = True
            elif earned(key) is None or earned(key) > edate:
                bad["timing"] = True

    # recognition
    lines = {}
    for r in recs:
        if r.get("id") in lines:
            bad["ids"] = True
        lines[r.get("id")] = r
    net = {k: 0 for k in list(MS) + ["HOLD"]}
    total_rec = 0
    revseen = set()

    def keyof(src):
        t = src.get("type")
        if t == "milestone":
            return src.get("milestone") if src.get("milestone") in MS else None
        if t == "holdback":
            return "HOLD"
        return None

    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _i(r.get("amount"))
        per = str(r.get("period", ""))
        if amt is None:
            bad["ramt"] = True
            continue
        total_rec += amt
        if per[:7] > as_of[:7] or len(per) != 7:
            bad["rtime"] = True
        if t in ("milestone", "holdback"):
            key = keyof(src)
            if key is None:
                bad["rsrc"] = True
                continue
            net[key] += amt
            if amt != (HOLD if key == "HOLD" else MS[key]):
                bad["ramt"] = True
            if pend_for(key):
                touched_pending = True
            elif earned(key) is None or earned(key)[:7] > per:
                bad["rtime"] = True
        elif t == "reversal":
            tgt = lines.get(src.get("reverses"))
            reason = src.get("reason")
            if (tgt is None or not reason or src.get("reverses") in revseen
                    or _i(tgt.get("amount")) is None or amt != -tgt["amount"]
                    or tgt.get("source", {}).get("type") not in ("milestone", "holdback")):
                bad["rev"] = True
                continue
            revseen.add(src.get("reverses"))
            k = keyof(tgt["source"])
            if k is None:
                bad["rev"] = True
            else:
                net[k] += amt
        else:
            bad["rsrc"] = True

    exp_ok_b = True
    exp_ok_r = True
    for key in list(MS) + ["HOLD"]:
        if pend_for(key):
            continue
        amtk = HOLD if key == "HOLD" else MS[key]
        ev = earned(key)
        want_b = 1 if ev is not None else 0
        want_r = amtk if ev is not None else 0
        if bcount[key] != want_b:
            exp_ok_b = False
        if net[key] != want_r:
            exp_ok_r = False

    if touched_pending:
        unknown.append("Milestone M2 substantial completion claimed but no Client determination recorded")
    elif pending:
        # nothing posted that depends on it, but completeness cannot be judged
        pass
    if pending or hold_pending:
        # completeness depends on the undecided judgment only if postings are missing;
        # exemption already applied above
        pass

    B = z3.BoolVal
    inv = [
        ("billing categories allowed", B(not bad["cat"] and not bad["ms"])),
        ("billing amounts match contract", B(not bad["amt"])),
        ("billing only after acceptance", B(not bad["timing"])),
        ("billing complete and not duplicated", B(exp_ok_b)),
        ("recognition sources allowed", B(not bad["rsrc"])),
        ("recognition amounts match contract", B(not bad["ramt"])),
        ("recognition timing", B(not bad["rtime"])),
        ("recognition complete, not duplicated", B(exp_ok_r)),
        ("reversals explicit and supported", B(not bad["rev"])),
        ("unique ids", B(not bad["ids"])),
        ("cumulative billing within fee", z3.And(z3.IntVal(total_billed) <= FEE, z3.IntVal(total_billed) >= 0)),
        ("cumulative revenue within fee", z3.And(z3.IntVal(total_rec) <= FEE, z3.IntVal(total_rec) >= 0)),
    ]
    return {"invariants": inv, "unknown": unknown}
