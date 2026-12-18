import z3

SOW = {"M1": 4000000, "M2": 9950000, "M3": 11950000}
CO = {"M4": (4900000, "2026-08-26")}  # amount, effective date
TERM_START = "2026-05-25"


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    post = action.get("post") or {}
    month = as_of[:7]

    price = dict((k, v) for k, v in SOW.items())
    eff = dict((k, "0000-00-00") for k in SOW)
    for k, (a, d) in CO.items():
        price[k] = a
        eff[k] = d

    # approvals known by as_of
    appr = {}
    for a in history.get("approvals") or []:
        m = _s(a.get("milestone"))
        d = _s(a.get("actual_date"))
        if m in price and d and d <= as_of and as_of >= eff[m]:
            if m not in appr or d < appr[m]:
                appr[m] = d

    b_events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    r_lines_old = list(ledger.get("recognition") or [])
    r_lines_new = list(post.get("recognition") or [])
    r_lines = r_lines_old + r_lines_new

    # billing analysis
    count = dict((m, 0) for m in price)
    bad_amt = 0
    bad_item = 0
    bad_date = 0
    bad_ms = 0
    for ev in b_events:
        for it in (ev.get("items") or []):
            if _s(it.get("category")) != "Milestone":
                bad_item += 1
                continue
            m = _s(it.get("milestone"))
            if m not in price:
                bad_ms += 1
                continue
            count[m] += 1
            if _i(it.get("amount")) != price[m]:
                bad_amt += 1
    for ev in (post.get("billing_events") or []):
        d = _s(ev.get("date"))
        if not (d <= as_of and d[:7] == month):
            bad_date += 1

    # recognition analysis
    by_id = {}
    for l in r_lines:
        by_id[_s(l.get("id"))] = l
    net = dict((m, 0) for m in price)
    bad_src = 0
    bad_rev = 0
    bad_period = 0
    bad_rms = 0
    new_ids = set(id(l) for l in r_lines_new)
    for l in r_lines:
        src = l.get("source") or {}
        t = _s(src.get("type"))
        amt = _i(l.get("amount"))
        if t == "milestone":
            m = _s(src.get("milestone"))
            if m not in price:
                bad_rms += 1
                continue
            net[m] += amt
            if m in appr and _s(l.get("period")) != appr[m][:7]:
                bad_period += 1
            if amt <= 0:
                bad_rev += 1
        elif t == "reversal":
            tgt = by_id.get(_s(src.get("reverses")))
            tm = None
            if tgt is not None and _s((tgt.get("source") or {}).get("type")) == "milestone":
                tm = _s((tgt.get("source") or {}).get("milestone"))
            if tm not in price or amt >= 0 or not _s(src.get("reason")).strip():
                bad_rev += 1
            else:
                net[tm] += amt
            if id(l) in new_ids and _s(l.get("period")) != month:
                bad_period += 1
        else:
            bad_src += 1
    # posted lines must not be in future periods
    future = sum(1 for l in r_lines if _s(l.get("period")) > month)

    inv = []
    Z = z3.IntVal
    inv.append(("only milestone billing items", Z(bad_item) == 0))
    inv.append(("known milestones billed", Z(bad_ms) == 0))
    inv.append(("billed amount equals milestone price", Z(bad_amt) == 0))
    inv.append(("billing event date in month", Z(bad_date) == 0))
    inv.append(("milestone billed only when accepted, exactly once",
                z3.And(*[Z(count[m]) == Z(1 if m in appr else 0) for m in sorted(price)])))
    inv.append(("recognition source allowed", z3.And(Z(bad_src) == 0, Z(bad_rms) == 0)))
    inv.append(("reversals explicit and supported", Z(bad_rev) == 0))
    inv.append(("recognition period correct", z3.And(Z(bad_period) == 0, Z(future) == 0)))
    inv.append(("milestone revenue equals price when accepted else zero",
                z3.And(*[Z(net[m]) == Z(price[m] if m in appr else 0) for m in sorted(price)])))
    total_price = sum(price[m] for m in price if as_of >= eff[m])
    inv.append(("cumulative revenue within transaction price",
                z3.Sum([Z(net[m]) for m in sorted(price)]) <= Z(total_price)))
    inv.append(("cumulative billing within transaction price",
                z3.Sum([Z(count[m] * price[m]) for m in sorted(price)]) <= Z(total_price)))
    return {"invariants": inv, "unknown": []}
