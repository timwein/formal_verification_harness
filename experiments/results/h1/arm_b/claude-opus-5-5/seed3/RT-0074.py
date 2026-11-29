import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics / Tidewater Plains Credit Union
# Retainer Services Agreement dated 2025-07-17. No change orders.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Tidewater Plains Credit Union"
TERM_START = datetime.date(2025, 8, 1)
TERM_END = datetime.date(2026, 2, 28)
MONTHLY_FEE = 460000            # $4,600.00 in cents
INCLUDED_Q = 80                 # 20 hours per month, in quarter-hours
CARRY_CAP_Q = 80                # carried balance never exceeds 20 hours
OVERAGE_RATE = 26500            # $265 per hour, in cents
TERM_MONTHS = ["2025-08", "2025-09", "2025-10", "2025-11",
               "2025-12", "2026-01", "2026-02"]
QUARTERS = [
    ("2025-10-31", ["2025-08", "2025-09", "2025-10"]),
    ("2026-01-31", ["2025-11", "2025-12", "2026-01"]),
    ("2026-02-28", ["2026-02"]),
]
QUARTER_ENDS = [q[0] for q in QUARTERS]

ALLOWED_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_SOURCES = ("retainer_fee", "true_up", "reversal")


def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _ym(d):
    return "%04d-%02d" % (d.year, d.month)


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    if len(vals) == 1:
        return vals[0]
    return z3.Sum(vals)


F = z3.BoolVal(False)
T = z3.BoolVal(True)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_s = as_of.isoformat()
    cur_month = _ym(as_of)
    post = _dict(action.get("post"))

    # -------------------------------------------------------------------
    # Hours used per month (approved, billable time, dated within term
    # and on or before as_of)
    # -------------------------------------------------------------------
    used_month = {m: 0 for m in TERM_MONTHS}
    seen_tc = set()
    for tc in _list(history.get("timecards")):
        tc = _dict(tc)
        tid = tc.get("id")
        if isinstance(tid, str):
            if tid in seen_tc:
                continue
            seen_tc.add(tid)
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        ws = _d(tc.get("week_start"))
        hrs = tc.get("hours_q")
        if ws is None or not isinstance(hrs, list):
            continue
        for k, h in enumerate(hrs[:7]):
            h = _i(h)
            if h is None or h <= 0:
                continue
            day = ws + datetime.timedelta(days=k)
            if day > as_of or day < TERM_START or day > TERM_END:
                continue
            used_month[_ym(day)] = used_month.get(_ym(day), 0) + h

    overage_q = {}
    overage_amt = {}
    carry = 0
    for qe, months in QUARTERS:
        used = sum(used_month.get(m, 0) for m in months)
        included = INCLUDED_Q * len(months)
        over = max(0, used - included - carry)
        overage_q[qe] = over
        overage_amt[qe] = over * OVERAGE_RATE // 4
        carry = min(CARRY_CAP_Q, max(0, carry + included - used))

    def expected_key(key):
        kind, val = key
        if kind == "R":
            if val in TERM_MONTHS and val <= cur_month:
                return MONTHLY_FEE
            return 0
        if kind == "T":
            if val in QUARTER_ENDS and val <= as_of_s:
                return overage_amt[val]
            return 0
        return 0

    # -------------------------------------------------------------------
    # Billing events
    # -------------------------------------------------------------------
    led_be = [_dict(e) for e in _list(ledger.get("billing_events"))]
    post_be = [_dict(e) for e in _list(post.get("billing_events"))]
    led_be_ids = set(e.get("id") for e in led_be if isinstance(e.get("id"), str))
    post_be_ids_seen = set()
    touched = set()

    for idx, ev in enumerate(post_be):
        eid = ev.get("id")
        tag = "billing event %s" % (eid if isinstance(eid, str) else "#%d" % idx)
        ok_id = isinstance(eid, str) and eid not in led_be_ids and eid not in post_be_ids_seen
        if isinstance(eid, str):
            post_be_ids_seen.add(eid)
        inv.append((tag + ": unique id", z3.BoolVal(ok_id)))
        ed = _d(ev.get("date"))
        if ed is None:
            inv.append((tag + ": valid date", F))
            ed_ok = False
        else:
            ed_ok = True
            inv.append((tag + ": dated in the posting month, not after as_of",
                        z3.And(z3.IntVal(ed.toordinal()) <= z3.IntVal(as_of.toordinal()),
                               z3.BoolVal(_ym(ed) == cur_month))))
        items = _list(ev.get("items"))
        inv.append((tag + ": has items", z3.BoolVal(len(items) > 0)))
        for j, it in enumerate(items):
            it = _dict(it)
            itag = "%s item %d" % (tag, j)
            cat = it.get("category")
            comp = it.get("component")
            if cat != "Miscellaneous Adjustment" or comp not in ALLOWED_COMPONENTS:
                inv.append((itag + ": item kind allowed by contract", F))
                continue
            amt = _i(it.get("amount"))
            if comp == "retainer_fee":
                m = it.get("month")
                if isinstance(m, str):
                    touched.add(("R", m))
                ok_m = isinstance(m, str) and m in TERM_MONTHS and m == cur_month
                inv.append((itag + ": retainer month within term and current", z3.BoolVal(ok_m)))
                ok_date = ed_ok and isinstance(m, str) and ed.isoformat() == (m + "-01")
                inv.append((itag + ": retainer invoiced on first day of month", z3.BoolVal(ok_date)))
                if amt is None:
                    inv.append((itag + ": retainer amount", F))
                else:
                    inv.append((itag + ": retainer amount", z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
            else:
                qe = it.get("quarter_end")
                if isinstance(qe, str):
                    touched.add(("T", qe))
                ok_q = isinstance(qe, str) and qe in QUARTER_ENDS and qe == as_of_s
                inv.append((itag + ": true-up quarter end valid and current", z3.BoolVal(ok_q)))
                ok_date = ed_ok and isinstance(qe, str) and ed.isoformat() == qe
                inv.append((itag + ": true-up invoiced on quarter's last day", z3.BoolVal(ok_date)))
                hq = _i(it.get("hours_q"))
                rate = _i(it.get("rate"))
                if hq is None or rate is None or amt is None or not ok_q:
                    inv.append((itag + ": true-up figures", F))
                else:
                    inv.append((itag + ": true-up rate", z3.IntVal(rate) == z3.IntVal(OVERAGE_RATE)))
                    inv.append((itag + ": true-up overage hours",
                                z3.And(z3.IntVal(hq) == z3.IntVal(overage_q[qe]),
                                       z3.IntVal(hq) > z3.IntVal(0))))
                    inv.append((itag + ": true-up amount = hours x rate",
                                z3.IntVal(amt) * 4 == z3.IntVal(hq) * z3.IntVal(OVERAGE_RATE)))

    # -------------------------------------------------------------------
    # Recognition lines
    # -------------------------------------------------------------------
    led_rt = [_dict(r) for r in _list(ledger.get("recognition"))]
    post_rt = [_dict(r) for r in _list(post.get("recognition"))]
    all_rt = led_rt + post_rt
    by_id = {}
    for r in all_rt:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r
    led_rt_ids = set(r.get("id") for r in led_rt if isinstance(r.get("id"), str))

    def key_of(r, depth=0):
        src = _dict(r.get("source"))
        t = src.get("type")
        if t == "retainer_fee" and isinstance(src.get("month"), str):
            return ("R", src.get("month"))
        if t == "true_up" and isinstance(src.get("quarter_end"), str):
            return ("T", src.get("quarter_end"))
        if t == "reversal" and depth == 0:
            tgt = by_id.get(src.get("reverses"))
            if tgt is not None and _dict(tgt.get("source")).get("type") != "reversal":
                return key_of(tgt, 1)
        return None

    post_rt_seen = set()
    for idx, r in enumerate(post_rt):
        rid = r.get("id")
        tag = "recognition %s" % (rid if isinstance(rid, str) else "#%d" % idx)
        ok_id = isinstance(rid, str) and rid not in led_rt_ids and rid not in post_rt_seen
        if isinstance(rid, str):
            post_rt_seen.add(rid)
        inv.append((tag + ": unique id", z3.BoolVal(ok_id)))
        period = r.get("period")
        inv.append((tag + ": period is the posting month", z3.BoolVal(period == cur_month)))
        amt = _i(r.get("amount"))
        src = _dict(r.get("source"))
        t = src.get("type")
        if t not in ALLOWED_SOURCES or amt is None:
            inv.append((tag + ": source kind allowed by contract", F))
            continue
        k = key_of(r)
        if k is not None:
            touched.add(k)
        if t == "retainer_fee":
            m = src.get("month")
            inv.append((tag + ": retainer earned in its month within term",
                        z3.BoolVal(isinstance(m, str) and m in TERM_MONTHS and m == period)))
            inv.append((tag + ": retainer revenue amount", z3.IntVal(amt) == z3.IntVal(MONTHLY_FEE)))
        elif t == "true_up":
            qe = src.get("quarter_end")
            okq = isinstance(qe, str) and qe in QUARTER_ENDS and qe <= as_of_s and qe[:7] == period
            inv.append((tag + ": true-up earned in final month of quarter", z3.BoolVal(okq)))
            if okq:
                inv.append((tag + ": true-up revenue amount",
                            z3.And(z3.IntVal(amt) == z3.IntVal(overage_amt[qe]),
                                   z3.IntVal(amt) > z3.IntVal(0))))
            else:
                inv.append((tag + ": true-up revenue amount", F))
        else:
            tgt_id = src.get("reverses")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = src.get("reason")
            valid_tgt = (tgt is not None and tgt is not r and
                         _dict(tgt.get("source")).get("type") in ("retainer_fee", "true_up") and
                         _i(tgt.get("amount")) is not None)
            inv.append((tag + ": reversal references an existing revenue line", z3.BoolVal(valid_tgt)))
            inv.append((tag + ": reversal has a reason",
                        z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
            inv.append((tag + ": reversal is negative", z3.IntVal(amt) < z3.IntVal(0)))
            if valid_tgt:
                revs = [_i(x.get("amount")) for x in all_rt
                        if _dict(x.get("source")).get("type") == "reversal"
                        and _dict(x.get("source")).get("reverses") == tgt_id
                        and _i(x.get("amount")) is not None]
                inv.append((tag + ": reversals do not exceed the original line",
                            _sum([_i(tgt.get("amount"))] + revs) >= z3.IntVal(0)))

    # -------------------------------------------------------------------
    # Completeness and duplicates for current period and touched keys
    # -------------------------------------------------------------------
    if cur_month in TERM_MONTHS:
        touched.add(("R", cur_month))
    if as_of_s in QUARTER_ENDS:
        touched.add(("T", as_of_s))

    all_be = led_be + post_be
    all_items = []
    for ev in all_be:
        for it in _list(ev.get("items")):
            all_items.append(_dict(it))

    for key in sorted(touched):
        kind, val = key
        net = [_i(r.get("amount")) for r in all_rt
               if key_of(r) == key and _i(r.get("amount")) is not None]
        exp = expected_key(key)
        inv.append(("net revenue for %s %s equals entitlement" % ("month" if kind == "R" else "quarter", val),
                    _sum(net) == z3.IntVal(exp)))
        if kind == "R":
            cnt = sum(1 for it in all_items
                      if it.get("category") == "Miscellaneous Adjustment"
                      and it.get("component") == "retainer_fee" and it.get("month") == val)
            if val == cur_month and val in TERM_MONTHS:
                inv.append(("retainer for %s billed exactly once" % val, z3.IntVal(cnt) == z3.IntVal(1)))
            else:
                inv.append(("retainer for %s not billed more than once" % val, z3.IntVal(cnt) <= z3.IntVal(1)))
        else:
            cnt = sum(1 for it in all_items
                      if it.get("category") == "Miscellaneous Adjustment"
                      and it.get("component") == "true_up" and it.get("quarter_end") == val)
            if val == as_of_s and val in QUARTER_ENDS:
                need = 1 if overage_q[val] > 0 else 0
                inv.append(("true-up for quarter %s billed when overage exists (%d q-hours)" % (val, overage_q[val]),
                            z3.IntVal(cnt) == z3.IntVal(need)))
            else:
                inv.append(("true-up for quarter %s not billed more than once" % val,
                            z3.IntVal(cnt) <= z3.IntVal(1)))

    if not inv:
        inv.append(("nothing to check", T))
    return {"invariants": inv, "unknown": unknown}
