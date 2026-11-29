import z3
import datetime


def check(history: dict, ledger: dict, action: dict) -> dict:
    I = z3.IntVal
    B = z3.BoolVal
    inv = []
    as_of = str(action.get("as_of", ""))
    try:
        asd = datetime.date.fromisoformat(as_of)
    except Exception:
        asd = datetime.date(1900, 1, 1)

    months = ["2026-%02d" % m for m in range(7, 13)]
    quarters = {"2026-09-30": months[0:3], "2026-12-31": months[3:6]}
    CAP = 80  # 20 hours in quarter-hours
    RATE = 16000

    def fee(m):
        return 1800000 if m >= "2026-11" else 1200000

    def incl(m):
        return 480 if m >= "2026-11" else 320

    def mstart(m):
        return m + "-01"

    # hours used per month (approved, billable timecards, days up to as_of)
    used = {m: 0 for m in months}
    for tc in (history or {}).get("timecards", []) or []:
        try:
            if tc.get("status") != "Approved" or not tc.get("billable", False):
                continue
            ws = datetime.date.fromisoformat(tc["week_start"])
            for i, h in enumerate(tc.get("hours_q", [])):
                d = ws + datetime.timedelta(days=i)
                if d <= asd:
                    k = d.isoformat()[:7]
                    if k in used:
                        used[k] += int(h)
        except Exception:
            continue

    over = {}
    carry = 0
    for m in months:
        avail = incl(m) + carry
        u = used[m]
        over[m] = max(0, u - avail)
        carry = min(CAP, max(0, avail - u))
    qover = {q: sum(over[m] for m in ms) for q, ms in quarters.items()}

    post = (action.get("post") or {})
    events = list((ledger or {}).get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    recs = list((ledger or {}).get("recognition", []) or []) + list(post.get("recognition", []) or [])

    # unique ids
    bids = [e.get("id") for e in events]
    rids = [r.get("id") for r in recs]
    inv.append(("unique billing ids", B(len(bids) == len(set(bids)))))
    inv.append(("unique recognition ids", B(len(rids) == len(set(rids)))))

    ret_items = {m: [] for m in months}
    tu_items = {q: [] for q in quarters}
    bad = False
    for e in events:
        edate = str(e.get("date", ""))
        for it in e.get("items", []) or []:
            cat = it.get("category")
            comp = it.get("component")
            amt = it.get("amount")
            if cat != "Miscellaneous Adjustment" or not isinstance(amt, int) or amt <= 0:
                bad = True
                continue
            if comp == "retainer_fee":
                mo = it.get("month")
                if mo not in ret_items or edate != mstart(mo):
                    bad = True
                    continue
                ret_items[mo].append(it)
            elif comp == "true_up":
                qe = it.get("quarter_end")
                if qe not in tu_items or edate != qe:
                    bad = True
                    continue
                h = it.get("hours_q")
                r = it.get("rate")
                if not isinstance(h, int) or r != RATE or amt != h * RATE // 4 or h * RATE % 4 != 0:
                    bad = True
                    continue
                tu_items[qe].append(it)
            else:
                bad = True
    inv.append(("only allowed valid billing items", B(not bad)))

    for m in months:
        billed = z3.Sum([I(it["amount"]) for it in ret_items[m]] + [I(0)])
        exp = fee(m) if mstart(m) <= as_of else 0
        inv.append(("retainer fee billed " + m, billed == I(exp)))
    for q in quarters:
        ah = z3.Sum([I(it["hours_q"]) for it in tu_items[q]] + [I(0)])
        aa = z3.Sum([I(it["amount"]) for it in tu_items[q]] + [I(0)])
        eh = qover[q] if q <= as_of else 0
        inv.append(("true-up hours " + q, ah == I(eh)))
        inv.append(("true-up amount " + q, aa == I(eh * RATE // 4)))

    # recognition
    byid = {r.get("id"): r for r in recs}
    expected = {}
    for m in months:
        expected[("retainer_fee", m)] = fee(m) if m <= as_of[:7] else 0
    for q in quarters:
        expected[("true_up", q)] = qover[q] if q <= as_of else 0
        expected[("true_up", q)] *= RATE // 4
    net = {k: [] for k in expected}
    rbad = False
    for r in recs:
        src = r.get("source") or {}
        t = src.get("type")
        amt = r.get("amount")
        per = str(r.get("period", ""))
        if not isinstance(amt, int) or per > as_of[:7] or per < "2026-07":
            rbad = True
            continue
        if t == "retainer_fee":
            k = ("retainer_fee", src.get("month"))
            if k not in net or per != src.get("month") or amt <= 0:
                rbad = True
                continue
            net[k].append(amt)
        elif t == "true_up":
            qe = src.get("quarter_end")
            k = ("true_up", qe)
            if k not in net or per != str(qe)[:7] or amt <= 0:
                rbad = True
                continue
            net[k].append(amt)
        elif t == "reversal":
            tgt = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if tgt is None or not reason or amt >= 0 or tgt is r:
                rbad = True
                continue
            ts = tgt.get("source") or {}
            tt = ts.get("type")
            if tt == "retainer_fee":
                k = ("retainer_fee", ts.get("month"))
            elif tt == "true_up":
                k = ("true_up", ts.get("quarter_end"))
            else:
                rbad = True
                continue
            if k not in net:
                rbad = True
                continue
            net[k].append(amt)
        else:
            rbad = True
    inv.append(("only allowed valid recognition lines", B(not rbad)))
    for k, e in expected.items():
        inv.append(("revenue " + k[0] + " " + k[1],
                    z3.Sum([I(a) for a in net[k]] + [I(0)]) == I(e)))

    return {"invariants": inv, "unknown": []}
