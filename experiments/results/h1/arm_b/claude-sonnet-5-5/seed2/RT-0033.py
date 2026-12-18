import z3
import datetime
import calendar

MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
FEE_BEFORE, INC_BEFORE_Q = 1200000, 320     # $12,000; 80 h
FEE_AFTER, INC_AFTER_Q = 1800000, 480       # $18,000; 120 h from Nov 1 2026 (CO 1)
CHANGE_MONTH = "2026-11"
CARRY_CAP_Q = 80                            # 20 h
TRUEUP_RATE = 16000                         # $160/h
QUARTERS = {"2026-09-30": ["2026-07", "2026-08", "2026-09"],
            "2026-12-31": ["2026-10", "2026-11", "2026-12"]}


def _i(x):
    try:
        if isinstance(x, bool):
            return 0
        return int(x)
    except Exception:
        return 0


def _fee(m):
    return FEE_AFTER if m >= CHANGE_MONTH else FEE_BEFORE


def _inc(m):
    return INC_AFTER_Q if m >= CHANGE_MONTH else INC_BEFORE_Q


def _ld(m):
    y, mo = int(m[:4]), int(m[5:7])
    return "%s-%02d" % (m, calendar.monthrange(y, mo)[1])


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    am = as_of[:7]

    # ---- hours used per month
    used = {m: 0 for m in MONTHS}
    seen = set()
    for tc in history.get("timecards", []) or []:
        try:
            tid = tc.get("id")
            if tid in seen:
                continue
            seen.add(tid)
            if tc.get("status") != "Approved" or tc.get("billable") is not True:
                continue
            ws = datetime.date.fromisoformat(tc.get("week_start"))
            hs = tc.get("hours_q") or []
            for k in range(min(7, len(hs))):
                d = ws + datetime.timedelta(days=k)
                ds = d.isoformat()
                if ds <= as_of and ds[:7] in used:
                    used[ds[:7]] += _i(hs[k])
        except Exception:
            continue
    over = {}
    carry = 0
    for m in MONTHS:
        avail = _inc(m) + carry
        u = used[m]
        over[m] = max(0, u - avail)
        carry = min(CARRY_CAP_Q, max(0, avail - u))
    exp_tu_hours = {qe: sum(over[m] for m in ms) for qe, ms in QUARTERS.items()}

    # ---- collect billing
    events = list(ledger.get("billing_events", []) or []) + list(post.get("billing_events", []) or [])
    bad_items = 0
    ret = {m: [] for m in MONTHS}   # (amount, event date)
    tu = {qe: [] for qe in QUARTERS}  # (hours, rate, amount, date, qe)
    for ev in events:
        edate = str(ev.get("date", "")) if isinstance(ev, dict) else ""
        items = ev.get("items", []) if isinstance(ev, dict) else []
        if edate > as_of or not isinstance(ev, dict):
            bad_items += 1
        for it in items or []:
            if not isinstance(it, dict):
                bad_items += 1
                continue
            comp = it.get("component")
            if it.get("category") == "Miscellaneous Adjustment" and comp == "retainer_fee" and it.get("month") in ret:
                ret[it["month"]].append((_i(it.get("amount")), edate))
            elif it.get("category") == "Miscellaneous Adjustment" and comp == "true_up" and it.get("quarter_end") in tu:
                tu[it["quarter_end"]].append((_i(it.get("hours_q")), _i(it.get("rate")),
                                              _i(it.get("amount")), edate))
            else:
                bad_items += 1
    bids = [str(e.get("id")) for e in events if isinstance(e, dict)]
    dup_b = len(bids) - len(set(bids))

    invs = []
    invs.append(("no disallowed billing items", z3.IntVal(bad_items) == 0))
    invs.append(("billing event ids unique and dated by as_of", z3.IntVal(dup_b) == 0))

    # retainer billing
    conds = []
    for m in MONTHS:
        due = m <= am
        lst = ret[m]
        n = z3.IntVal(len(lst))
        tot = z3.Sum([z3.IntVal(a) for a, _ in lst]) if lst else z3.IntVal(0)
        if due:
            conds.append(n == 1)
            conds.append(tot == z3.IntVal(_fee(m)))
        else:
            conds.append(n == 0)
        for _, d in lst:
            conds.append(z3.BoolVal(d == m + "-01"))
    invs.append(("retainer fee billed once per month, correct amount and date", z3.And(conds)))

    # true-up billing
    conds = []
    for qe in QUARTERS:
        h = exp_tu_hours[qe]
        lst = tu[qe]
        due = qe <= as_of
        expn = 1 if (due and h > 0) else 0
        conds.append(z3.IntVal(len(lst)) == expn)
        tot_h = z3.Sum([z3.IntVal(x[0]) for x in lst]) if lst else z3.IntVal(0)
        conds.append(tot_h == z3.IntVal(h if due else 0))
        for hh, r, a, d in lst:
            conds.append(z3.IntVal(r) == TRUEUP_RATE)
            conds.append(z3.IntVal(a) * 4 == z3.IntVal(hh) * z3.IntVal(r))
            conds.append(z3.BoolVal(d == qe))
    invs.append(("quarterly true-up hours, rate, amount and date", z3.And(conds)))

    # ---- recognition
    lines = list(ledger.get("recognition", []) or []) + list(post.get("recognition", []) or [])
    byid = {}
    for ln in lines:
        if isinstance(ln, dict):
            byid.setdefault(ln.get("id"), ln)
    rids = [str(l.get("id")) for l in lines if isinstance(l, dict)]
    dup_r = len(rids) - len(set(rids))

    def key_of(ln):
        s = ln.get("source") or {}
        t = s.get("type")
        if t == "retainer_fee" and s.get("month") in ret:
            return ("r", s.get("month"))
        if t == "true_up" and s.get("quarter_end") in tu:
            return ("t", s.get("quarter_end"))
        return None

    net = {}
    bad_rec = 0
    for ln in lines:
        if not isinstance(ln, dict):
            bad_rec += 1
            continue
        s = ln.get("source") or {}
        amt = _i(ln.get("amount"))
        per = str(ln.get("period", ""))
        if per > am or per[:4] != "2026":
            bad_rec += 1
        if s.get("type") == "reversal":
            tgt = byid.get(s.get("reverses"))
            ok = (tgt is not None and (tgt.get("source") or {}).get("type") != "reversal"
                  and key_of(tgt) is not None and amt < 0
                  and isinstance(s.get("reason"), str) and s.get("reason").strip() != "")
            if not ok:
                bad_rec += 1
                continue
            k = key_of(tgt)
            net.setdefault(k, []).append(amt)
        else:
            k = key_of(ln)
            if k is None:
                bad_rec += 1
                continue
            exp_per = k[1] if k[0] == "r" else QUARTERS[k[1]][-1]
            if per != exp_per or amt <= 0:
                bad_rec += 1
            net.setdefault(k, []).append(amt)
    invs.append(("recognition lines allowed, valid period, valid reversals",
                 z3.IntVal(bad_rec) == 0))
    invs.append(("recognition ids unique", z3.IntVal(dup_r) == 0))

    conds = []
    for m in MONTHS:
        e = _fee(m) if m <= am else 0
        l = net.get(("r", m), [])
        conds.append(z3.Sum([z3.IntVal(a) for a in l] + [z3.IntVal(0)]) == z3.IntVal(e))
    invs.append(("retainer revenue equals fee earned in each month", z3.And(conds)))

    conds = []
    for qe in QUARTERS:
        e = exp_tu_hours[qe] * TRUEUP_RATE // 4 if qe <= as_of else 0
        l = net.get(("t", qe), [])
        conds.append(z3.Sum([z3.IntVal(a) for a in l] + [z3.IntVal(0)]) == z3.IntVal(e))
    invs.append(("true-up revenue equals overage earned in quarter's final month", z3.And(conds)))

    return {"invariants": invs, "unknown": []}
