import z3

FEE = 561000_00
HOLD = 56100_00
CO1_EFF = "2026-02-20"
ORIG = {"M1": 216500_00, "M2": 72000_00, "M3": 216400_00}
REV = {"M1": 216500_00, "M2": 107500_00, "M3": 180900_00}
MS = ["M1", "M2", "M3"]


def _amt(m, d):
    return REV[m] if d >= CO1_EFF else ORIG[m]


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    as_of = str(action.get("as_of", ""))
    am = as_of[:7]
    post = action.get("post") or {}

    appr = {}
    for a in history.get("approvals", []) or []:
        m = a.get("milestone")
        d = str(a.get("actual_date", ""))
        if m in ORIG and d and d <= as_of:
            if m not in appr or d < appr[m]:
                appr[m] = d
    final = max(appr.values()) if all(m in appr for m in MS) else None

    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    post_lines = list(post.get("recognition", []) or [])

    B = z3.BoolVal
    allowed, msamt, msonce, hbok, hbonce, dates, ids = [], [], [], [], [], [], []
    ms_count = {m: 0 for m in MS}
    hb_count = 0
    for e in events:
        d = str(e.get("date", ""))
        dates.append(B(d <= as_of and d != ""))
        for it in e.get("items", []) or []:
            cat = it.get("category")
            amount = it.get("amount", 0)
            if cat == "Milestone":
                m = it.get("milestone")
                ok = m in ORIG and m in appr and d >= appr[m] and amount == _amt(m, appr[m])
                msamt.append(B(bool(ok)))
                if m in ms_count:
                    ms_count[m] += 1
                allowed.append(B(True))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                ok = final is not None and d >= final and amount == HOLD
                hbok.append(B(bool(ok)))
                hb_count += 1
                allowed.append(B(True))
            else:
                allowed.append(B(False))
    bids = [e.get("id") for e in events]
    ids.append(B(len(bids) == len(set(bids))))
    msonce = [B(c <= 1) for c in ms_count.values()]
    hbonce = [B(hb_count <= 1)]

    # recognition
    lid = {}
    for l in lines:
        lid[l.get("id")] = l

    def key(l, depth=0):
        s = l.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            return s.get("milestone") if s.get("milestone") in ORIG else None
        if t == "holdback":
            return "holdback"
        if t == "reversal" and depth < 5:
            tgt = lid.get(s.get("reverses"))
            if tgt is not None and tgt is not l:
                return key(tgt, depth + 1)
        return None

    src_ok, per_ok, net = [], [], {k: 0 for k in MS + ["holdback"]}
    for l in lines:
        s = l.get("source") or {}
        t = s.get("type")
        a = l.get("amount", 0)
        p = str(l.get("period", ""))
        k = key(l)
        if t in ("milestone", "holdback"):
            good = k is not None and a > 0 and p <= am and p != ""
            if k in appr:
                good = good and p >= appr[k][:7]
            elif k == "holdback":
                good = good and final is not None and p >= final[:7]
            else:
                good = False
            src_ok.append(B(bool(good)))
        elif t == "reversal":
            tgt = lid.get(s.get("reverses"))
            good = (k is not None and a < 0 and tgt is not None and bool(s.get("reason"))
                    and p <= am and p != "")
            if good and tgt.get("source", {}).get("type") == "reversal":
                good = False
            src_ok.append(B(bool(good)))
        else:
            src_ok.append(B(False))
        if k in net and isinstance(a, int):
            net[k] += a
    lids = [l.get("id") for l in lines]
    ids.append(B(len(lids) == len(set(lids))))

    exp = {m: (_amt(m, appr[m]) if m in appr else 0) for m in MS}
    exp["holdback"] = HOLD if final is not None else 0
    net_ok = [B(net[k] == exp[k]) for k in exp]
    total = sum(net.values())

    def A(xs):
        return z3.And(*xs) if xs else B(True)

    return {
        "invariants": [
            ("only milestone and holdback billing allowed", A(allowed)),
            ("milestone billed only when accepted, at amount in effect", A(msamt)),
            ("milestone billed at most once", A(msonce)),
            ("holdback billed only on final acceptance at 56100", A(hbok)),
            ("holdback billed at most once", A(hbonce)),
            ("billing dates not after as_of", A(dates)),
            ("ids unique", A(ids)),
            ("recognition lines valid source, period, sign", A(src_ok)),
            ("recognized revenue equals earned amounts", A(net_ok)),
            ("cumulative revenue within fixed fee", z3.IntVal(total) <= z3.IntVal(FEE)),
        ],
        "unknown": [],
    }
