import z3
import datetime


def _d(s):
    try:
        return datetime.date.fromisoformat(str(s))
    except Exception:
        return None


def check(history, ledger, action):
    MS = {"M1": 23200000, "M2": 17400000, "M3": 17350000}
    HOLD = 3050000
    TOTAL = 61000000
    as_of_s = str(action.get("as_of", ""))
    as_of = _d(as_of_s) or datetime.date(2100, 1, 1)
    as_of_m = as_of.year * 12 + as_of.month
    unknown = []

    # ---------- acceptance dates ----------
    acc = {m: None for m in MS}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        dt = _d(a.get("actual_date"))
        if m in acc and dt and dt <= as_of:
            if acc[m] is None or dt < acc[m]:
                acc[m] = dt
    # M2 substantial completion
    pending = False
    claims = [c for c in (history.get("claims", []) or [])
              if c.get("milestone") == "M2" and (_d(c.get("claimed_date")) or as_of) <= as_of]
    for c in claims:
        j = c.get("judgment")
        dets = [(_d(x.get("date")), x) for x in (history.get("determinations", []) or [])
                if x.get("judgment") == j and _d(x.get("date")) and _d(x.get("date")) <= as_of]
        if not dets:
            pending = True
        else:
            dets.sort(key=lambda t: t[0])
            dt, x = dets[-1]
            if x.get("granted") is True:
                if acc["M2"] is None or dt < acc["M2"]:
                    acc["M2"] = dt
    if acc["M2"] is not None:
        pending = False

    post = action.get("post", {}) or {}
    all_be = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    all_rt = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    post_be = post.get("billing_events", []) or []
    post_rt = post.get("recognition", []) or []

    touched = False
    for be in post_be:
        for it in be.get("items", []) or []:
            if it.get("milestone") == "M2" or it.get("component") == "holdback_release":
                touched = True
    for r in post_rt:
        s = r.get("source", {}) or {}
        if s.get("milestone") == "M2" or s.get("type") == "holdback":
            touched = True
    lenient = pending and touched
    if lenient:
        unknown.append("M2 substantial completion claimed but no client determination recorded")
        acc["M2"] = as_of

    final = None
    if all(acc[m] is not None for m in MS):
        final = max(acc.values())

    def ym(dt):
        return dt.year * 12 + dt.month

    # ---------- billing scan ----------
    bad_kind = 0
    bill_ms = {m: [] for m in MS}
    bill_hold = []
    for be in all_be:
        bdate = _d(be.get("date"))
        for it in be.get("items", []) or []:
            cat = it.get("category")
            amt = it.get("amount")
            if not isinstance(amt, int):
                amt = -10**12
            if cat == "Milestone" and it.get("milestone") in MS:
                bill_ms[it["milestone"]].append((amt, bdate))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                bill_hold.append((amt, bdate))
            else:
                bad_kind += 1

    # ---------- recognition scan ----------
    by_id = {}
    for r in all_rt:
        by_id[r.get("id")] = r
    net_ms = {m: 0 for m in MS}
    net_hold = 0
    bad_rt = 0       # unsupported lines
    bad_time = 0     # period problems
    bad_amt = 0
    reversed_ids = {}
    for r in all_rt:
        s = r.get("source", {}) or {}
        t = s.get("type")
        amt = r.get("amount")
        if not isinstance(amt, int):
            bad_rt += 1
            continue
        per = str(r.get("period", ""))
        try:
            py, pm = int(per[:4]), int(per[5:7])
            pidx = py * 12 + pm
        except Exception:
            pidx = None
            bad_time += 1
        if t == "milestone" and s.get("milestone") in MS:
            m = s["milestone"]
            net_ms[m] += amt
            if amt != MS[m]:
                bad_amt += 1
            if pidx is not None:
                if pidx > as_of_m or acc[m] is None or pidx < ym(acc[m]):
                    bad_time += 1
        elif t == "holdback":
            net_hold += amt
            if amt != HOLD:
                bad_amt += 1
            if pidx is not None:
                if pidx > as_of_m or final is None or pidx < ym(final):
                    bad_time += 1
        elif t == "reversal":
            tgt = by_id.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or not reason or not isinstance(reason, str) or not reason.strip():
                bad_rt += 1
                continue
            if tgt.get("id") == r.get("id") or amt != -tgt.get("amount", 0) or amt >= 0:
                bad_rt += 1
            reversed_ids[tgt.get("id")] = reversed_ids.get(tgt.get("id"), 0) + 1
            ts = tgt.get("source", {}) or {}
            if ts.get("type") == "milestone" and ts.get("milestone") in MS:
                net_ms[ts["milestone"]] += amt
            elif ts.get("type") == "holdback":
                net_hold += amt
            else:
                bad_rt += 1
        else:
            bad_rt += 1
    bad_rt += sum(1 for v in reversed_ids.values() if v > 1)

    inv = []
    inv.append(("only allowed entry kinds",
                z3.IntVal(bad_kind + bad_rt) == 0))

    # milestone billing
    for m in MS:
        items = bill_ms[m]
        ok_cnt = len(items) <= 1
        ok_amt = all(a == MS[m] for a, _ in items)
        ok_acc = True
        if items:
            if acc[m] is None:
                ok_acc = False
            else:
                for _, dt in items:
                    if dt is None or dt < acc[m] or dt > as_of:
                        ok_acc = False
        inv.append((m + " billed once", z3.BoolVal(ok_cnt)))
        inv.append((m + " billed amount", z3.And(
            z3.BoolVal(ok_amt),
            z3.Sum([z3.IntVal(a) for a, _ in items] + [z3.IntVal(0)]) <= z3.IntVal(MS[m]))))
        inv.append((m + " billed only after acceptance", z3.BoolVal(ok_acc)))
        complete = True
        if acc[m] is not None and not (m == "M2" and lenient):
            complete = len(items) == 1
        inv.append((m + " billing complete", z3.BoolVal(complete)))

    ok_hcnt = len(bill_hold) <= 1
    ok_hamt = all(a == HOLD for a, _ in bill_hold)
    ok_hacc = True
    if bill_hold:
        if final is None:
            ok_hacc = False
        else:
            for _, dt in bill_hold:
                if dt is None or dt < final or dt > as_of:
                    ok_hacc = False
    inv.append(("holdback billed once at correct amount", z3.BoolVal(ok_hcnt and ok_hamt)))
    inv.append(("holdback billed only after final acceptance", z3.BoolVal(ok_hacc)))
    inv.append(("holdback billing complete",
                z3.BoolVal(True if (final is None or lenient) else len(bill_hold) == 1)))

    # recognition
    for m in MS:
        exp = MS[m] if acc[m] is not None else 0
        if m == "M2" and lenient:
            c = z3.Or(z3.IntVal(net_ms[m]) == 0, z3.IntVal(net_ms[m]) == MS[m])
        else:
            c = z3.IntVal(net_ms[m]) == z3.IntVal(exp)
        inv.append((m + " revenue net equals earned amount", c))
    if final is None:
        c = z3.IntVal(net_hold) == 0
    elif lenient:
        c = z3.Or(z3.IntVal(net_hold) == 0, z3.IntVal(net_hold) == HOLD)
    else:
        c = z3.IntVal(net_hold) == HOLD
    inv.append(("holdback revenue net equals earned amount", c))
    inv.append(("recognition amounts match contract", z3.IntVal(bad_amt) == 0))
    inv.append(("recognition period valid", z3.IntVal(bad_time) == 0))
    inv.append(("cumulative revenue within fixed fee",
                z3.IntVal(sum(net_ms.values()) + net_hold) <= z3.IntVal(TOTAL)))
    inv.append(("revenue not negative",
                z3.And([z3.IntVal(v) >= 0 for v in list(net_ms.values()) + [net_hold]])))
    billed_total = sum(a for m in MS for a, _ in bill_ms[m]) + sum(a for a, _ in bill_hold)
    inv.append(("cumulative billing within fixed fee", z3.IntVal(billed_total) <= z3.IntVal(TOTAL)))

    return {"invariants": inv, "unknown": unknown}
