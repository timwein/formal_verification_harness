import z3
import datetime


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", "1900-01-01"))

    def di(s):
        try:
            return int(str(s)[:10].replace("-", ""))
        except Exception:
            return 99999999

    asof_i = di(as_of)
    asof_m = as_of[:7]

    TOTAL = 610000_00
    MS = {"M1": 232000_00, "M2": 174000_00, "M3": 173500_00}
    HB = 30500_00

    # acceptance dates
    acc = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = di(a.get("actual_date"))
        if m in MS and d <= asof_i:
            acc[m] = min(acc.get(m, 99999999), d)
    pending = False
    judgments = set()
    claimed = False
    for c in history.get("claims", []) or []:
        if c.get("milestone") == "M2" and di(c.get("claimed_date")) <= asof_i:
            claimed = True
            judgments.add(c.get("judgment"))
    decided = False
    for dt in history.get("determinations", []) or []:
        if dt.get("judgment") in judgments and di(dt.get("date")) <= asof_i:
            decided = True
            if dt.get("granted") is True:
                acc["M2"] = min(acc.get("M2", 99999999), di(dt.get("date")))
    if "M2" not in acc and claimed and not decided:
        pending = True
    hb_acc = None
    if all(m in acc for m in MS):
        hb_acc = max(acc.values())

    def ym(i):
        s = str(i)
        return s[:4] + "-" + s[4:6]

    keys = ["M1", "M2", "M3", "HB"]
    amt = dict(MS)
    amt["HB"] = HB
    accd = dict(acc)
    if hb_acc is not None:
        accd["HB"] = hb_acc
    skip = set()
    if pending:
        skip = {"M2", "HB"}

    # billing
    bad_bill = 0
    bcnt = {k: 0 for k in keys}
    bsum = {k: 0 for k in keys}
    bad_amt = 0
    bad_time = 0
    bill_total = 0
    ids = []
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    for ev in events:
        ids.append(("b", ev.get("id")))
        ed = di(ev.get("date"))
        for it in ev.get("items", []) or []:
            cat = it.get("category")
            a = it.get("amount", 0)
            if not isinstance(a, int):
                a = 0
                bad_bill += 1
            bill_total += a
            k = None
            if cat == "Milestone" and it.get("milestone") in MS:
                k = it.get("milestone")
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                k = "HB"
            if k is None:
                bad_bill += 1
                continue
            bcnt[k] += 1
            bsum[k] += a
            if k in skip:
                continue
            if a != amt[k]:
                bad_amt += 1
            if k not in accd or ed < accd[k] or ed > asof_i:
                bad_time += 1

    # recognition
    lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    byid = {}
    for ln in lines:
        byid[ln.get("id")] = ln

    def keyof(ln):
        s = ln.get("source") or {}
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in MS:
            return s.get("milestone")
        if t == "holdback":
            return "HB"
        return None

    bad_rec = 0
    bad_rper = 0
    bad_rev = 0
    rsum = {k: 0 for k in keys}
    rec_total = 0
    for ln in lines:
        ids.append(("r", ln.get("id")))
        a = ln.get("amount", 0)
        if not isinstance(a, int):
            a = 0
            bad_rec += 1
        rec_total += a
        s = ln.get("source") or {}
        t = s.get("type")
        per = str(ln.get("period", ""))
        if per > asof_m or len(per) != 7:
            bad_rper += 1
        if t == "reversal":
            tgt = byid.get(s.get("reverses"))
            if tgt is None or keyof(tgt) is None or not s.get("reason") or a >= 0 \
                    or -a > tgt.get("amount", 0) or tgt is ln:
                bad_rev += 1
                continue
            rsum[keyof(tgt)] += a
            continue
        k = keyof(ln)
        if k is None:
            bad_rec += 1
            continue
        if a <= 0:
            bad_rec += 1
        rsum[k] += a
        if k not in skip:
            if k not in accd or per != ym(accd[k]):
                bad_rper += 1

    inv = []
    V = z3.IntVal
    inv.append(("only milestone and holdback billing", V(bad_bill) == 0))
    inv.append(("only milestone and holdback revenue", V(bad_rec) == 0))
    inv.append(("reversals explicit and supported", V(bad_rev) == 0))
    inv.append(("billed amounts equal contract amounts", V(bad_amt) == 0))
    inv.append(("billing only after acceptance", V(bad_time) == 0))
    inv.append(("revenue period is acceptance month and not future", V(bad_rper) == 0))
    for k in keys:
        if k in skip:
            inv.append(("billed once " + k, V(bcnt[k]) <= 1))
            continue
        want = amt[k] if k in accd else 0
        inv.append(("billed once " + k, V(bcnt[k]) <= 1))
        inv.append(("billing complete and exact " + k, V(bsum[k]) == V(want)))
        inv.append(("revenue complete and exact " + k, V(rsum[k]) == V(want)))
    inv.append(("billing within fixed fee", V(bill_total) <= V(TOTAL)))
    inv.append(("revenue within fixed fee", V(rec_total) <= V(TOTAL)))
    seen = set()
    dup = 0
    for i in ids:
        if i in seen or i[1] is None:
            dup += 1
        seen.add(i)
    inv.append(("unique ids", V(dup) == 0))

    unknown = []
    if pending:
        touches = bcnt["M2"] + bcnt["HB"] > 0 or rsum["M2"] != 0 or rsum["HB"] != 0
        if touches:
            unknown.append("M2 substantial completion claimed; no client determination recorded")
    return {"invariants": inv, "unknown": unknown}
