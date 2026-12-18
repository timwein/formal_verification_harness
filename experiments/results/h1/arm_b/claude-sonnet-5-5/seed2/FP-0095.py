import z3

EFF = "2026-04-27"
MS = {"M1": 5350000, "M2": 3200000, "M3": 4300000, "M4": 4300000,
      "M5": 3200000, "M6": 6510000, "M7": 6205000}
HB_OLD = 4740000
HB_NEW = 5835000
PRICE_OLD = 31600000
PRICE_NEW = 38900000


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    post = action.get("post") or {}
    month = as_of[:7]
    co = as_of >= EFF

    # ---- acceptance status
    accepted = {}
    for m in MS:
        if m == "M7" and not co:
            accepted[m] = False
            continue
        ok = any(a.get("milestone") == m and str(a.get("actual_date", "9999")) <= as_of
                 for a in history.get("approvals", []))
        accepted[m] = ok
    pending = False
    if not accepted["M6"]:
        claims = [c for c in history.get("claims", [])
                  if c.get("milestone") == "M6" and str(c.get("claimed_date", "9999")) <= as_of]
        for c in claims:
            dets = [d for d in history.get("determinations", [])
                    if d.get("judgment") == c.get("judgment") and str(d.get("date", "9999")) <= as_of]
            if dets:
                dets.sort(key=lambda d: str(d.get("date")))
                if dets[-1].get("granted") is True:
                    accepted["M6"] = True
            else:
                pending = True
        if accepted["M6"]:
            pending = False
    req = ["M1", "M2", "M3", "M4", "M5", "M6"] + (["M7"] if co else [])
    final = all(accepted[m] for m in req)
    hb_amt = HB_NEW if co else HB_OLD
    price = PRICE_NEW if co else PRICE_OLD
    expected = {m: (MS[m] if accepted[m] else 0) for m in MS}
    expected["hb"] = hb_amt if final else 0

    bad = []  # structural problems
    billed = {}
    rec = {}
    touched = set()

    def add_bill(ev, is_new):
        for it in (ev.get("items") or []):
            cat = it.get("category")
            amt = _i(it.get("amount", 0))
            key = None
            if cat == "Milestone":
                key = str(it.get("milestone"))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                key = "hb"
            else:
                if is_new:
                    bad.append("disallowed billing item")
                else:
                    bad.append("disallowed billing item in ledger")
                continue
            billed[key] = billed.get(key, 0) + amt
            if is_new:
                touched.add(key)

    for ev in ledger.get("billing_events", []):
        add_bill(ev, False)
    for ev in post.get("billing_events", []):
        d = str(ev.get("date", ""))
        if d > as_of or d[:7] != month:
            bad.append("billing date outside month")
        add_bill(ev, True)

    lines = {}
    allrec = [(l, False) for l in ledger.get("recognition", [])] + \
             [(l, True) for l in post.get("recognition", [])]
    for l, n in allrec:
        lines[l.get("id")] = l

    def keyof(l, depth=0):
        s = l.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            return str(s.get("milestone"))
        if t == "holdback":
            return "hb"
        if t == "reversal" and depth < 5:
            r = lines.get(s.get("reverses"))
            if r is None:
                return None
            return keyof(r, depth + 1)
        return None

    for l, n in allrec:
        amt = _i(l.get("amount", 0))
        s = l.get("source") or {}
        if n and str(l.get("period", "")) != month:
            bad.append("recognition period")
        k = keyof(l)
        if k is None:
            bad.append("disallowed or unlinked recognition")
            continue
        if s.get("type") == "reversal":
            if amt >= 0 or not s.get("reason"):
                bad.append("unsupported reversal")
        rec[k] = rec.get(k, 0) + amt
        if n:
            touched.add(k)

    unknown = []
    skip = set()
    if pending and ("M6" in touched or "hb" in touched):
        unknown.append("M6 substantial completion claimed but no client determination recorded")
        skip = {"M6", "hb"}

    keys = set(expected) | set(billed) | set(rec)
    bl, rl = [], []
    for k in sorted(keys):
        if k in skip:
            continue
        e = z3.IntVal(expected.get(k, 0))
        bl.append(z3.IntVal(billed.get(k, 0)) == e)
        rl.append(z3.IntVal(rec.get(k, 0)) == e)

    tb = sum(billed.values())
    tr = sum(rec.values())
    return {
        "invariants": [
            ("billing matches acceptance", z3.And(bl) if bl else z3.BoolVal(True)),
            ("recognition matches acceptance", z3.And(rl) if rl else z3.BoolVal(True)),
            ("billing within fixed fee", z3.IntVal(tb) <= z3.IntVal(price)),
            ("revenue within fixed fee", z3.IntVal(tr) <= z3.IntVal(price)),
            ("posting structure allowed", z3.BoolVal(len(bad) == 0)),
        ],
        "unknown": unknown,
    }
