import z3
import datetime
import calendar

FEE = 410000
INCLUDED_Q = 80
CARRY_CAP_Q = 40
RATE = 21500
TERM_START = (2025, 11)
N_MONTHS = 18  # Nov 2025 .. Apr 2027


def _months():
    out = []
    y, m = TERM_START
    for _ in range(N_MONTHS):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


MONTHS = _months()


def _qend(i):
    ym = MONTHS[3 * i + 2]
    y, m = int(ym[:4]), int(ym[5:])
    return "%s-%02d" % (ym, calendar.monthrange(y, m)[1])


QENDS = [_qend(i) for i in range(6)]


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def check(history, ledger, action):
    inv = []
    bad = []  # structural problems
    try:
        as_of = action.get("as_of")
        ad = _date(as_of)
        if ad is None:
            return {"invariants": [("valid as_of", z3.BoolVal(False))], "unknown": []}
        aoym = as_of[:7]
        post = action.get("post") or {}
        led_ev = list((ledger or {}).get("billing_events") or [])
        led_rec = list((ledger or {}).get("recognition") or [])
        ev = led_ev + list(post.get("billing_events") or [])
        rec = led_rec + list(post.get("recognition") or [])
        history = history or {}

        # ---- usage and overage ----
        assign = {}
        used = {m: 0 for m in MONTHS}
        for tc in history.get("timecards") or []:
            try:
                if tc.get("status") != "Approved" or tc.get("billable") is not True:
                    continue
                ws = _date(tc.get("week_start"))
                if ws is None:
                    continue
                for i, h in enumerate(tc.get("hours_q") or []):
                    d = ws + datetime.timedelta(days=i)
                    if d > ad:
                        continue
                    k = "%04d-%02d" % (d.year, d.month)
                    if k in used and _int(h) is not None:
                        used[k] += h
            except Exception:
                continue
        overage = {}
        carry = 0
        qover = [0] * 6
        for idx, m in enumerate(MONTHS):
            avail = INCLUDED_Q + carry
            u = used[m]
            ov = max(0, u - avail)
            carry = min(CARRY_CAP_Q, max(0, avail - u))
            qover[idx // 3] += ov

        # ---- ids unique ----
        eids = [e.get("id") for e in ev if isinstance(e, dict)]
        rids = [r.get("id") for r in rec if isinstance(r, dict)]
        inv.append(("unique billing event ids", z3.BoolVal(len(set(map(str, eids))) == len(eids))))
        inv.append(("unique recognition ids", z3.BoolVal(len(set(map(str, rids))) == len(rids))))

        # ---- billing ----
        ret_cnt = {m: 0 for m in MONTHS}
        ret_amt = {m: 0 for m in MONTHS}
        tu_hours = [0] * 6
        tu_amt = [0] * 6
        for e in ev:
            if not isinstance(e, dict):
                bad.append("event")
                continue
            ed = _date(e.get("date"))
            if ed is None or ed > ad:
                bad.append("event date")
            for it in e.get("items") or []:
                if not isinstance(it, dict) or it.get("category") != "Miscellaneous Adjustment":
                    bad.append("item category not allowed")
                    continue
                comp = it.get("component")
                amt = _int(it.get("amount"))
                if amt is None:
                    bad.append("amount")
                    continue
                if comp == "retainer_fee":
                    mo = it.get("month")
                    if mo not in ret_cnt:
                        bad.append("retainer month")
                        continue
                    if mo > aoym or e.get("date") != mo + "-01":
                        bad.append("retainer timing")
                    ret_cnt[mo] += 1
                    ret_amt[mo] += amt
                elif comp == "true_up":
                    qe = it.get("quarter_end")
                    h = _int(it.get("hours_q"))
                    r = _int(it.get("rate"))
                    if qe not in QENDS or h is None or r is None:
                        bad.append("true_up fields")
                        continue
                    if qe > as_of or r != RATE or amt * 4 != h * r:
                        bad.append("true_up terms")
                    qi = QENDS.index(qe)
                    tu_hours[qi] += h
                    tu_amt[qi] += amt
                else:
                    bad.append("component not allowed")
        inv.append(("billing entries allowed and well-formed", z3.BoolVal(len(bad) == 0)))

        for i, m in enumerate(MONTHS):
            if m <= aoym:
                inv.append(("retainer billed once " + m,
                            z3.And(z3.IntVal(ret_cnt[m]) == 1, z3.IntVal(ret_amt[m]) == FEE)))
            else:
                inv.append(("no retainer billed " + m, z3.IntVal(ret_cnt[m]) == 0))
        for i, qe in enumerate(QENDS):
            if qe <= as_of:
                inv.append(("true-up hours " + qe, z3.IntVal(tu_hours[i]) == qover[i]))
                inv.append(("true-up amount " + qe,
                            z3.IntVal(tu_amt[i] * 4) == z3.IntVal(qover[i] * RATE)))
            else:
                inv.append(("no true-up before quarter end " + qe,
                            z3.And(z3.IntVal(tu_hours[i]) == 0, z3.IntVal(tu_amt[i]) == 0)))

        # ---- recognition ----
        byid = {}
        for r in rec:
            if isinstance(r, dict):
                byid[r.get("id")] = r
        rbad = []
        ret_net = {m: 0 for m in MONTHS}
        tu_net = [0] * 6
        for r in rec:
            if not isinstance(r, dict):
                rbad.append("rec")
                continue
            amt = _int(r.get("amount"))
            per = r.get("period")
            src = r.get("source")
            if amt is None or not isinstance(per, str) or not isinstance(src, dict):
                rbad.append("fields")
                continue
            if per > aoym:
                rbad.append("future period")
            t = src.get("type")
            if t == "reversal":
                tgt = byid.get(src.get("reverses"))
                reason = src.get("reason")
                if tgt is None or not isinstance(reason, str) or not reason.strip():
                    rbad.append("unsupported reversal")
                    continue
                ts = tgt.get("source") or {}
                ta = _int(tgt.get("amount"))
                if ts.get("type") not in ("retainer_fee", "true_up") or ta is None \
                        or not (-ta <= amt <= 0):
                    rbad.append("reversal terms")
                    continue
                t, src, sgn = ts.get("type"), ts, 1
            elif t in ("retainer_fee", "true_up"):
                sgn = 1
            else:
                rbad.append("source not allowed")
                continue
            if t == "retainer_fee":
                mo = src.get("month")
                if mo not in ret_net:
                    rbad.append("retainer month")
                    continue
                if src is r.get("source") and per != mo:
                    rbad.append("retainer period")
                ret_net[mo] += amt
            else:
                qe = src.get("quarter_end")
                if qe not in QENDS:
                    rbad.append("quarter_end")
                    continue
                if src is r.get("source") and per != qe[:7]:
                    rbad.append("true_up period")
                tu_net[QENDS.index(qe)] += amt
        inv.append(("recognition entries allowed and well-formed", z3.BoolVal(len(rbad) == 0)))
        for m in MONTHS:
            exp = FEE if m <= aoym else 0
            inv.append(("retainer revenue " + m, z3.IntVal(ret_net[m]) == exp))
        for i, qe in enumerate(QENDS):
            exp = qover[i] * RATE // 4 if qe <= as_of else 0
            inv.append(("true-up revenue " + qe, z3.IntVal(tu_net[i]) == exp))
    except Exception:
        inv.append(("well-formed input", z3.BoolVal(False)))
    return {"invariants": inv, "unknown": []}
