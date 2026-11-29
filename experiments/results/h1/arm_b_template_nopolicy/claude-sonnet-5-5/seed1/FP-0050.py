import z3

MS = {"M1": 10800000, "M2": 9000000, "M3": 9000000, "M4": 10800000}
TOTAL = 39600000


def _I(x):
    return z3.IntVal(int(x))


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    pm = as_of[:7]

    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in MS and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d

    led_be = list(ledger.get("billing_events", []) or [])
    new_be = list(post.get("billing_events", []) or [])
    led_rt = list(ledger.get("recognition", []) or [])
    new_rt = list(post.get("recognition", []) or [])

    # Billing
    bad_items = 0
    bad_amt = 0
    bad_date = 0
    bad_unapproved = 0
    bcount = {m: 0 for m in MS}
    btotal = 0
    for tag, evs in (("old", led_be), ("new", new_be)):
        for e in evs:
            ed = str(e.get("date", ""))
            for it in e.get("items", []) or []:
                amt = it.get("amount", 0)
                amt = amt if isinstance(amt, int) else 0
                btotal += amt
                if it.get("category") != "Milestone" or it.get("milestone") not in MS:
                    bad_items += 1
                    continue
                m = it["milestone"]
                bcount[m] += 1
                if it.get("amount") != MS[m]:
                    bad_amt += 1
                if m not in appr:
                    bad_unapproved += 1
                elif tag == "new" and not (appr[m] <= ed <= as_of):
                    bad_date += 1
            if tag == "new" and ed > as_of:
                bad_date += 1

    # Recognition
    all_rt = led_rt + new_rt
    byid = {}
    for r in all_rt:
        byid[r.get("id")] = r
    net = {m: 0 for m in MS}
    bad_rt = 0
    bad_rev = 0
    rtotal = 0
    for r in all_rt:
        amt = r.get("amount", 0)
        amt = amt if isinstance(amt, int) else 0
        rtotal += amt
        s = r.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            m = s.get("milestone")
            if m not in MS:
                bad_rt += 1
            else:
                net[m] += amt
                if m not in appr or amt != MS[m] and amt <= 0:
                    bad_rt += 1
                if m in appr and str(r.get("period", "")) < appr[m][:7]:
                    bad_rt += 1
        elif t == "reversal":
            tgt = byid.get(s.get("reverses"))
            reason = s.get("reason")
            if tgt is None or not reason or amt >= 0:
                bad_rev += 1
                continue
            ts = tgt.get("source") or {}
            if ts.get("type") != "milestone" or ts.get("milestone") not in MS:
                bad_rev += 1
                continue
            if -amt > tgt.get("amount", 0):
                bad_rev += 1
            net[ts["milestone"]] += amt
        else:
            bad_rt += 1
    bad_period = 0
    for r in new_rt:
        if str(r.get("period", "")) != pm:
            bad_period += 1

    inv = []
    inv.append(("only milestone billing", _I(bad_items) == 0))
    inv.append(("milestone billing amount", _I(bad_amt) == 0))
    inv.append(("billing only after acceptance", _I(bad_unapproved) == 0))
    inv.append(("billing date", _I(bad_date) == 0))
    for m in MS:
        exp = 1 if m in appr else 0
        inv.append(("billed exactly once " + m, _I(bcount[m]) == _I(exp)))
        inv.append(("recognised net " + m, _I(net[m]) == _I(MS[m] if m in appr else 0)))
    inv.append(("billing within fee", _I(btotal) <= _I(TOTAL)))
    inv.append(("recognition within fee", z3.And(_I(rtotal) >= 0, _I(rtotal) <= _I(TOTAL))))
    inv.append(("recognition lines valid", _I(bad_rt) == 0))
    inv.append(("reversals supported", _I(bad_rev) == 0))
    inv.append(("recognition period", _I(bad_period) == 0))
    return {"invariants": inv, "unknown": []}
