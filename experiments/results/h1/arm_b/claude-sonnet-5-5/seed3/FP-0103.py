import z3

BASE = {"M1": 5650000, "M2": 11250000, "M3": 11250000, "M4": 8450000,
        "M5": 11250000, "M6": 8490000}
CO = [("2026-05-01", {"M1": 3900000, "M3": 13000000, "M7": 10890000}),
      ("2026-06-26", {"M3": 10700000, "M5": 13550000})]
ALL_MS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
CO1_DATE = "2026-05-01"
PRICE_BEFORE = 62600000
PRICE_AFTER = 74700000
HOLDBACK = 7470000


def _amt(ms, d):
    a = BASE.get(ms)
    for eff, ch in CO:
        if d >= eff and ms in ch:
            a = ch[ms]
    if ms == "M7" and a is None:
        a = 10890000
    return a


def _d(x):
    return x if isinstance(x, dict) else {}


def _l(x):
    return x if isinstance(x, list) else []


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def check(history, ledger, action):
    history = _d(history); ledger = _d(ledger); action = _d(action)
    as_of = str(action.get("as_of", "9999-12-31"))
    am = as_of[:7]
    post = _d(action.get("post"))
    led_be = [e for e in _l(ledger.get("billing_events")) if isinstance(e, dict)]
    led_rt = [e for e in _l(ledger.get("recognition")) if isinstance(e, dict)]
    post_be = [e for e in _l(post.get("billing_events")) if isinstance(e, dict)]
    post_rt = [e for e in _l(post.get("recognition")) if isinstance(e, dict)]
    all_be = led_be + post_be
    all_rt = led_rt + post_rt

    # approvals (earliest on/before as_of)
    appr = {}
    for a in _l(history.get("approvals")):
        a = _d(a)
        m = a.get("milestone"); dt = a.get("actual_date")
        if m in ALL_MS and isinstance(dt, str) and dt <= as_of:
            if m not in appr or dt < appr[m]:
                appr[m] = dt
    final = all(m in appr for m in ALL_MS)
    final_date = max(appr[m] for m in ALL_MS) if final else None
    price = PRICE_AFTER if as_of >= CO1_DATE else PRICE_BEFORE

    bad_kind = 0
    bad_item = 0
    bad_ev = 0
    billed = {m: 0 for m in ALL_MS}
    hb_billed = 0
    for e in all_be:
        items = _l(e.get("items"))
        for it in items:
            if not isinstance(it, dict):
                bad_kind += 1
                continue
            cat = it.get("category"); amt = _int(it.get("amount"))
            if cat == "Milestone":
                m = it.get("milestone")
                if m not in ALL_MS or amt is None or amt <= 0 or m not in appr:
                    bad_item += 1
                    if m in ALL_MS and amt is not None:
                        billed[m] += amt
                    continue
                billed[m] += amt
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                if amt is None or amt <= 0:
                    bad_item += 1
                else:
                    hb_billed += amt
            else:
                bad_kind += 1
    for e in post_be:
        dt = e.get("date")
        if not (isinstance(dt, str) and dt <= as_of and dt[:7] == am):
            bad_ev += 1
    ids = [str(e.get("id")) for e in all_be]
    dup_be = len(ids) - len(set(ids))
    rids = [str(e.get("id")) for e in all_rt]
    dup_rt = len(rids) - len(set(rids))

    # recognition
    byid = {}
    for e in all_rt:
        byid[e.get("id")] = e

    def key_of(e):
        s = _d(e.get("source"))
        t = s.get("type")
        if t == "milestone" and s.get("milestone") in ALL_MS:
            return ("m", s.get("milestone"))
        if t == "holdback":
            return ("h", None)
        return None

    net = {("m", m): 0 for m in ALL_MS}
    net[("h", None)] = 0
    bad_rec = 0
    bad_time = 0
    for e in all_rt:
        s = _d(e.get("source")); t = s.get("type"); amt = _int(e.get("amount"))
        per = e.get("period")
        if amt is None or not isinstance(per, str):
            bad_rec += 1
            continue
        if t in ("milestone", "holdback"):
            k = key_of(e)
            if k is None or amt <= 0:
                bad_rec += 1
                continue
            net[k] += amt
            if k[0] == "m":
                if k[1] not in appr or per < appr[k[1]][:7]:
                    bad_time += 1
            else:
                if not final or per < final_date[:7]:
                    bad_time += 1
        elif t == "reversal":
            tg = byid.get(s.get("reverses"))
            reason = s.get("reason")
            if (tg is None or tg is e or amt >= 0 or not isinstance(reason, str)
                    or not reason.strip()):
                bad_rec += 1
                continue
            k = key_of(tg)
            if k is None:
                bad_rec += 1
                continue
            net[k] += amt
        else:
            bad_rec += 1
    for e in post_rt:
        if e.get("period") != am:
            bad_time += 1

    Z = z3.IntVal
    inv = []
    inv.append(("only milestone and holdback billing allowed", Z(bad_kind) == 0))
    inv.append(("billing items valid and milestone accepted", Z(bad_item) == 0))
    inv.append(("billing event date in posting month", Z(bad_ev) == 0))
    inv.append(("unique billing event ids", Z(dup_be) == 0))
    inv.append(("unique recognition ids", Z(dup_rt) == 0))
    for m in ALL_MS:
        exp = _amt(m, appr[m]) if m in appr else 0
        inv.append(("milestone %s billed exactly once at accepted amount" % m,
                    Z(billed[m]) == Z(exp)))
        inv.append(("milestone %s revenue equals earned amount" % m,
                    Z(net[("m", m)]) == Z(exp)))
    inv.append(("holdback billed only on final acceptance, once",
                Z(hb_billed) == Z(HOLDBACK if final else 0)))
    inv.append(("holdback revenue only on final acceptance",
                Z(net[("h", None)]) == Z(HOLDBACK if final else 0)))
    tot_rev = z3.Sum([Z(0)] + [Z(v) for v in net.values()])
    tot_bill = z3.Sum([Z(0)] + [Z(v) for v in billed.values()] + [Z(hb_billed)])
    inv.append(("cumulative revenue within transaction price", tot_rev <= Z(price)))
    inv.append(("cumulative billing within transaction price", tot_bill <= Z(price)))
    inv.append(("recognition lines valid, reversals supported", Z(bad_rec) == 0))
    inv.append(("recognition timing", Z(bad_time) == 0))
    return {"invariants": inv, "unknown": []}
