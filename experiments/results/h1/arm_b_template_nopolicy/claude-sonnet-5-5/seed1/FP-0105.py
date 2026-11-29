import z3

PRICE_BASE = 53200000
PRICE_CO1 = 5200000
CO1_EFF = "2025-09-26"
AMT = {"M1": 8400000, "M2": 8400000, "M3": 8400000, "M4": 8400000,
       "M5": 5600000, "M6": 14000000, "M7": 5200000}
M7_EFF = CO1_EFF


def _n(x):
    try:
        return int(x)
    except Exception:
        return 0


def _s(x):
    return x if isinstance(x, str) else ""


def _l(x):
    return x if isinstance(x, list) else []


def _d(x):
    return x if isinstance(x, dict) else {}


def check(history, ledger, action):
    history = _d(history)
    ledger = _d(ledger)
    action = _d(action)
    as_of = _s(action.get("as_of"))
    post = _d(action.get("post"))
    new_be = [_d(e) for e in _l(post.get("billing_events"))]
    new_rt = [_d(r) for r in _l(post.get("recognition"))]
    old_be = [_d(e) for e in _l(ledger.get("billing_events"))]
    old_rt = [_d(r) for r in _l(ledger.get("recognition"))]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    price = PRICE_BASE + (PRICE_CO1 if as_of >= CO1_EFF else 0)

    def valid_ms(m):
        if m not in AMT:
            return False
        if m == "M7" and as_of < M7_EFF:
            return False
        return True

    # earliest approval on or before as_of
    appr = {}
    for a in _l(history.get("approvals")):
        a = _d(a)
        m = _s(a.get("milestone"))
        dt = _s(a.get("actual_date"))
        if valid_ms(m) and dt and dt <= as_of:
            if m not in appr or dt < appr[m]:
                appr[m] = dt

    # billing analysis
    bad_cat = False
    bad_ms = False
    bad_amt = False
    bad_unapproved = False
    bad_date = False
    bill_count = {m: 0 for m in AMT}
    bill_total_terms = []
    for e in all_be:
        for it in _l(e.get("items")):
            it = _d(it)
            if it.get("category") != "Milestone":
                bad_cat = True
                continue
            m = _s(it.get("milestone"))
            bill_total_terms.append(z3.IntVal(_n(it.get("amount"))))
            if m not in AMT:
                bad_ms = True
                continue
            bill_count[m] += 1
            if _n(it.get("amount")) != AMT[m]:
                bad_amt = True
            if m not in appr:
                bad_unapproved = True
    for e in new_be:
        dt = _s(e.get("date"))
        if dt > as_of or not dt:
            bad_date = True
        for it in _l(e.get("items")):
            it = _d(it)
            m = _s(it.get("milestone"))
            if m in appr and dt < appr[m]:
                bad_date = True
    ids = [_s(e.get("id")) for e in all_be]
    dup_be_id = len(ids) != len(set(ids)) or "" in ids
    bill_dup = any(c > 1 for c in bill_count.values())
    bill_missing = any(m in appr and bill_count[m] == 0 for m in AMT)

    # recognition analysis
    line_by_id = {}
    for r in all_rt:
        line_by_id[_s(r.get("id"))] = r
    rids = [_s(r.get("id")) for r in all_rt]
    dup_rt_id = len(rids) != len(set(rids)) or "" in rids

    net = {m: 0 for m in AMT}
    bad_src = False
    bad_rev = False
    rt_terms = []
    for r in all_rt:
        src = _d(r.get("source"))
        t = src.get("type")
        amt = _n(r.get("amount"))
        rt_terms.append(z3.IntVal(amt))
        if t == "milestone":
            m = _s(src.get("milestone"))
            if m not in AMT:
                bad_src = True
            else:
                net[m] += amt
        elif t == "reversal":
            orig = line_by_id.get(_s(src.get("reverses")))
            osrc = _d(_d(orig).get("source")) if orig is not None else {}
            if (orig is None or osrc.get("type") != "milestone"
                    or osrc.get("milestone") not in AMT
                    or not _s(src.get("reason")).strip()
                    or amt >= 0 or amt != -_n(_d(orig).get("amount"))):
                bad_rev = True
            else:
                net[osrc.get("milestone")] += amt
        else:
            bad_src = True
    bad_net = False
    for m in AMT:
        want = AMT[m] if m in appr else 0
        if net[m] != want:
            bad_net = True
    bad_period = False
    for r in new_rt:
        p = _s(r.get("period"))
        src = _d(r.get("source"))
        if len(p) != 7 or p > as_of[:7]:
            bad_period = True
            continue
        m = _s(src.get("milestone"))
        if src.get("type") == "milestone" and m in appr and p < appr[m][:7]:
            bad_period = True
        if src.get("type") == "milestone" and m not in appr:
            bad_period = True

    b = lambda x: z3.BoolVal(bool(x))
    rev_total = z3.Sum(rt_terms) if rt_terms else z3.IntVal(0)
    bill_total = z3.Sum(bill_total_terms) if bill_total_terms else z3.IntVal(0)

    invariants = [
        ("only milestone billing items", b(not bad_cat)),
        ("known and effective milestones billed", b(not bad_ms)),
        ("billed amount equals milestone amount", b(not bad_amt)),
        ("billing only after written acceptance", b(not bad_unapproved)),
        ("billing date valid", b(not bad_date)),
        ("no duplicate milestone billing", b(not bill_dup)),
        ("accepted milestones are billed", b(not bill_missing)),
        ("unique billing ids", b(not dup_be_id)),
        ("unique recognition ids", b(not dup_rt_id)),
        ("recognition sources allowed", b(not bad_src)),
        ("reversals explicit and supported", b(not bad_rev)),
        ("net milestone revenue equals accepted amount", b(not bad_net)),
        ("recognition period valid", b(not bad_period)),
        ("cumulative revenue within transaction price", rev_total <= z3.IntVal(price)),
        ("cumulative billing within transaction price", bill_total <= z3.IntVal(price)),
    ]
    return {"invariants": invariants, "unknown": []}
