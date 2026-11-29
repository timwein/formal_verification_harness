import z3
import datetime
import calendar
from collections import defaultdict

START = (2026, 2)
N_MONTHS = 24
FEE_OLD = 560000        # $5,600 (Feb 2026 - Jan 2027)
FEE_NEW = 580000        # $5,800 from CO1 effective 2027-02-01 (later prevails over the 5% adjustment)
CO1_MONTH = "2027-02"
RATE = 16000            # $160/hour
MONTH_Q = 160           # 40 hours
CAP_Q = 80              # 20 hours
QLEN = 3


def _months():
    out = []
    y, m = START
    for _ in range(N_MONTHS):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def _fee(m):
    return FEE_NEW if m >= CO1_MONTH else FEE_OLD


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _eom(m):
    y, mo = int(m[:4]), int(m[5:7])
    return datetime.date(y, mo, calendar.monthrange(y, mo)[1])


def check(history, ledger, action):
    history = history or {}
    ledger = ledger or {}
    action = action or {}
    post = action.get("post") or {}
    as_of = str(action.get("as_of", ""))
    amonth = as_of[:7]
    try:
        as_of_d = datetime.date.fromisoformat(as_of)
    except Exception:
        as_of_d = datetime.date(1900, 1, 1)

    months = _months()
    quarters = []
    for i in range(0, N_MONTHS, QLEN):
        ms = months[i:i + QLEN]
        quarters.append((ms, _eom(ms[-1])))

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    recs = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])

    bad = 0
    retainer = defaultdict(list)   # month -> [(amount, date)]
    trueup = defaultdict(list)     # quarter_end -> [(amount, hours, rate, date)]
    ids = []
    for ev in events:
        if not isinstance(ev, dict):
            bad += 1
            continue
        ids.append(("e", ev.get("id")))
        d = ev.get("date")
        for it in (ev.get("items") or []):
            if not isinstance(it, dict):
                bad += 1
                continue
            cat = it.get("category")
            comp = it.get("component")
            amt = it.get("amount")
            if cat == "Miscellaneous Adjustment" and comp == "retainer_fee" and _isint(amt):
                retainer[it.get("month")].append((amt, d))
            elif cat == "Miscellaneous Adjustment" and comp == "true_up" and _isint(amt):
                trueup[it.get("quarter_end")].append((amt, it.get("hours_q"), it.get("rate"), d))
            else:
                bad += 1

    # usage per quarter and overage
    tcs = history.get("timecards") or []
    def used(qstart, qend):
        tot = 0
        for tc in tcs:
            try:
                if tc.get("status") != "Approved" or not tc.get("billable"):
                    continue
                ws = datetime.date.fromisoformat(tc["week_start"])
                for i, h in enumerate(tc.get("hours_q") or []):
                    d = ws + datetime.timedelta(days=i)
                    if qstart <= d <= qend and d <= as_of_d and _isint(h):
                        tot += h
            except Exception:
                continue
        return tot

    carry = 0
    qinfo = {}   # quarter_end iso -> (overage_q, completed, period)
    for ms, qend in quarters:
        qstart = datetime.date(int(ms[0][:4]), int(ms[0][5:7]), 1)
        u = used(qstart, qend)
        incl = MONTH_Q * len(ms)
        ov = max(0, u - incl - carry)
        carry = min(CAP_Q, max(0, carry + incl - u))
        qinfo[qend.isoformat()] = (ov, qend <= as_of_d, ms[-1])

    inv = []
    inv.append(("no disallowed or malformed billing items", z3.IntVal(bad) == 0))

    # retainer billing
    outside = sum(len(v) for k, v in retainer.items() if k not in months)
    inv.append(("retainer month within term", z3.IntVal(outside) == 0))
    cnt_ok, amt_ok, date_ok = [], [], []
    for m in months:
        items = retainer.get(m, [])
        exp_n = 1 if m <= amonth else 0
        cnt_ok.append(z3.IntVal(len(items)) == z3.IntVal(exp_n))
        if m <= amonth:
            amt_ok.append(z3.Sum([z3.IntVal(a) for a, _ in items] + [z3.IntVal(0)]) == z3.IntVal(_fee(m)))
        date_ok.append(z3.IntVal(sum(1 for _, d in items if d != m + "-01")) == 0)
    inv.append(("retainer billed exactly once per month to date", z3.And(cnt_ok)))
    inv.append(("retainer fee amount", z3.And(amt_ok + [z3.BoolVal(True)])))
    inv.append(("retainer invoiced on first day of month", z3.And(date_ok)))

    # true-up billing
    badq = sum(len(v) for k, v in trueup.items() if k not in qinfo)
    inv.append(("true-up on a valid quarter end", z3.IntVal(badq) == 0))
    tc_, ta_, tf_, td_ = [], [], [], []
    for qe, (ov, done, per) in qinfo.items():
        items = trueup.get(qe, [])
        if done:
            exp_n = 1 if ov > 0 else 0
            tc_.append(z3.IntVal(len(items)) >= z3.IntVal(exp_n))
            tc_.append(z3.IntVal(len(items)) <= z3.IntVal(1))
            ta_.append(z3.Sum([z3.IntVal(a) for a, _, _, _ in items] + [z3.IntVal(0)]) == z3.IntVal(ov * RATE // 4))
        else:
            tc_.append(z3.IntVal(len(items)) == 0)
        for a, h, r, d in items:
            tf_.append(z3.BoolVal(_isint(h) and _isint(r) and r == RATE and h == ov and a == h * r // 4))
            td_.append(z3.BoolVal(d == qe))
    inv.append(("true-up billed once per completed quarter, none early", z3.And(tc_ + [z3.BoolVal(True)])))
    inv.append(("true-up amount equals overage at rate", z3.And(ta_ + [z3.BoolVal(True)])))
    inv.append(("true-up hours, rate and arithmetic", z3.And(tf_ + [z3.BoolVal(True)])))
    inv.append(("true-up invoiced on quarter end", z3.And(td_ + [z3.BoolVal(True)])))

    # recognition
    byid = {}
    for r in recs:
        if isinstance(r, dict):
            byid[r.get("id")] = r
    rbad = 0
    net = defaultdict(int)
    reversed_seen = defaultdict(int)
    for r in recs:
        if not isinstance(r, dict):
            rbad += 1
            continue
        ids.append(("r", r.get("id")))
        src = r.get("source") or {}
        amt = r.get("amount")
        per = r.get("period")
        if not _isint(amt) or not isinstance(src, dict) or not isinstance(per, str):
            rbad += 1
            continue
        if per > amonth:
            rbad += 1
        t = src.get("type")
        if t == "retainer_fee":
            k = ("r", src.get("month"))
            if per != src.get("month"):
                rbad += 1
            net[k] += amt
        elif t == "true_up":
            k = ("t", src.get("quarter_end"))
            if k[1] in qinfo:
                if per != qinfo[k[1]][2]:
                    rbad += 1
            net[k] += amt
        elif t == "reversal":
            o = byid.get(src.get("reverses"))
            reason = src.get("reason")
            if (o is None or not isinstance(reason, str) or not reason.strip()
                    or not isinstance(o.get("source"), dict) or not _isint(o.get("amount"))
                    or amt != -o["amount"] or o["amount"] <= 0
                    or o["source"].get("type") not in ("retainer_fee", "true_up")):
                rbad += 1
                continue
            reversed_seen[src.get("reverses")] += 1
            if reversed_seen[src.get("reverses")] > 1:
                rbad += 1
            os_ = o["source"]
            if os_.get("type") == "retainer_fee":
                net[("r", os_.get("month"))] += amt
            else:
                net[("t", os_.get("quarter_end"))] += amt
        else:
            rbad += 1
    inv.append(("recognition lines valid, timely and supported", z3.IntVal(rbad) == 0))
    dup = len(ids) - len(set(ids))
    inv.append(("no duplicate ids", z3.IntVal(dup) == 0))

    exp_net = {}
    for m in months:
        exp_net[("r", m)] = _fee(m) if m <= amonth else 0
    for qe, (ov, done, per) in qinfo.items():
        exp_net[("t", qe)] = ov * RATE // 4 if done else 0
    rc = []
    for k, v in exp_net.items():
        rc.append(z3.IntVal(net.get(k, 0)) == z3.IntVal(v))
    unk = sum(1 for k in net if k not in exp_net)
    inv.append(("revenue recognised once at the earned amount", z3.And(rc)))
    inv.append(("no recognition for unknown periods", z3.IntVal(unk) == 0))

    return {"invariants": inv, "unknown": []}
