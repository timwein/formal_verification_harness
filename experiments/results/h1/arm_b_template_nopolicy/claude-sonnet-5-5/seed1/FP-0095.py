import z3

FEE_BASE = 31600000
EFF = "2026-04-27"
MS = {"M1": 5350000, "M2": 3200000, "M3": 4300000, "M4": 4300000,
      "M5": 3200000, "M6": 6510000}
M7 = ("M7", 6205000)
HOLD_BASE = 4740000
HOLD_CO = 5835000


def _s(x):
    return x if isinstance(x, str) else ""


def _i(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = _s(action.get("as_of"))
    month = as_of[:7]
    post = action.get("post") or {}
    unknown = []

    ms = dict(MS)
    hold = HOLD_BASE
    if as_of >= EFF:
        ms[M7[0]] = M7[1]
        hold = HOLD_CO

    # acceptance
    accepted = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = _s(a.get("actual_date"))
        if m in ms and d and d <= as_of:
            accepted[m] = True
    claim_j = None
    for c in history.get("claims", []) or []:
        if c.get("milestone") == "M6" and _s(c.get("claimed_date")) <= as_of:
            claim_j = c.get("judgment")
    if claim_j is not None and "M6" not in accepted:
        decided = False
        for d in history.get("determinations", []) or []:
            if d.get("judgment") == claim_j and _s(d.get("date")) <= as_of:
                decided = True
                if d.get("granted") is True:
                    accepted["M6"] = True
        if not decided:
            unknown.append("M6 substantial completion claimed; no client determination recorded")
    final = all(m in accepted for m in ms)

    b_events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    r_lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])

    ok_items = True
    pos_items = True
    ms_billed = {m: [] for m in ms}
    hold_billed = []
    for e in b_events:
        for it in (e.get("items", []) or []):
            cat = it.get("category")
            amt = _i(it.get("amount"))
            if amt <= 0:
                pos_items = False
            if cat == "Milestone" and it.get("milestone") in ms:
                ms_billed[it.get("milestone")].append(amt)
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                hold_billed.append(amt)
            else:
                ok_items = False

    # dates of new events
    date_ok = True
    for e in post.get("billing_events", []) or []:
        d = _s(e.get("date"))
        if d[:7] != month or d > as_of:
            date_ok = False
    for r in post.get("recognition", []) or []:
        if _s(r.get("period")) != month:
            date_ok = False

    by_id = {}
    for r in r_lines:
        by_id[r.get("id")] = r

    def resolve(r, depth=0):
        src = r.get("source") or {}
        if src.get("type") == "reversal" and depth < 20:
            t = by_id.get(src.get("reverses"))
            if t is None:
                return None
            return resolve(t, depth + 1)
        return src

    ok_rec = True
    rev_ok = True
    ms_rec = {m: [] for m in ms}
    hold_rec = []
    for r in r_lines:
        src = r.get("source") or {}
        t = src.get("type")
        amt = _i(r.get("amount"))
        if t == "reversal":
            if not (_s(src.get("reason")).strip() and src.get("reverses") in by_id
                    and src.get("reverses") != r.get("id") and amt < 0):
                rev_ok = False
        elif amt <= 0:
            ok_rec = False
        base = resolve(r)
        if base is None:
            rev_ok = False
            continue
        bt = base.get("type")
        if bt == "milestone" and base.get("milestone") in ms:
            ms_rec[base.get("milestone")].append(amt)
        elif bt == "holdback":
            hold_rec.append(amt)
        else:
            ok_rec = False

    def S(l):
        return z3.Sum([z3.IntVal(0)] + [z3.IntVal(x) for x in l])

    inv = []
    inv.append(("only milestone and holdback billing items", z3.BoolVal(ok_items)))
    inv.append(("billing amounts positive", z3.BoolVal(pos_items)))
    inv.append(("only milestone and holdback revenue lines", z3.BoolVal(ok_rec)))
    inv.append(("revenue lines positive unless valid reversal", z3.BoolVal(rev_ok)))
    inv.append(("posting dates in period", z3.BoolVal(date_ok)))
    for m in sorted(ms):
        tgt = ms[m] if m in accepted else 0
        inv.append(("billing " + m, S(ms_billed[m]) == z3.IntVal(tgt)))
        inv.append(("revenue " + m, S(ms_rec[m]) == z3.IntVal(tgt)))
    ht = hold if final else 0
    inv.append(("holdback billing", S(hold_billed) == z3.IntVal(ht)))
    inv.append(("holdback revenue", S(hold_rec) == z3.IntVal(ht)))
    total_rec = S(sum(ms_rec.values(), []) + hold_rec)
    price = sum(ms.values()) + hold
    inv.append(("cumulative revenue within price", total_rec <= z3.IntVal(price)))
    return {"invariants": inv, "unknown": unknown}
