import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Sablewood Analytics, Inc. / Tidewater Plains Credit Union
# Case Management Replacement Program SOW, Agreement Date 2026-04-06.
# No Change Orders are on file.
# ---------------------------------------------------------------------------
PROVIDER = "Sablewood Analytics, Inc."
CLIENT = "Tidewater Plains Credit Union"
AGREEMENT_DATE = datetime.date(2026, 4, 6)
TERM_START = datetime.date(2026, 4, 20)
TERM_END = datetime.date(2027, 1, 1)            # inclusive
SUPPORT_START = datetime.date(2026, 8, 31)      # hourly work charged from this date

FIXED_FEE = 30900000                            # $309,000 in cents
MILESTONES = {                                  # earned and payable on written acceptance
    "M1": 11250000,                             # Configuration Complete, $112,500
    "M2": 8450000,                              # SIT Complete, $84,500
    "M3": 11200000,                             # Hypercare Complete, $112,000
}
RATES = {"Consultant": 16500, "Project Coordinator": 11000}   # cents per hour
NTE_HOURLY = 31200000                           # $312,000 cap on hourly fees
MAX_QUARTER_HOUR_VALUE = max(RATES.values()) // 4

ALLOWED_BILLING_CATEGORIES = ("Timecard", "Milestone")
ALLOWED_RECOGNITION_SOURCES = ("milestone", "timecard", "reversal")


def _lst(x):
    return [i for i in x if isinstance(i, dict)] if isinstance(x, list) else []


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10])) if s[4] == "-" and s[7] == "-" else None
    except Exception:
        return None


def _S(vals):
    return z3.Sum([z3.IntVal(0), z3.IntVal(0)] + [z3.IntVal(v) for v in vals])


def _and(conds):
    cs = [c if isinstance(c, z3.BoolRef) else z3.BoolVal(bool(c)) for c in conds]
    if not cs:
        return z3.BoolVal(True)
    if len(cs) == 1:
        return cs[0]
    return z3.And(cs)


def _str(x):
    return x if isinstance(x, str) else None


def _check(history, ledger, action):
    inv = []
    H = history if isinstance(history, dict) else {}
    L = ledger if isinstance(ledger, dict) else {}
    A = action if isinstance(action, dict) else {}
    post = A.get("post") if isinstance(A.get("post"), dict) else {}

    as_of = _date(A.get("as_of"))
    if as_of is None:
        return [("action has a valid as_of date", z3.BoolVal(False))]
    asof_month = "%04d-%02d" % (as_of.year, as_of.month)
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("posting made at a month end", z3.BoolVal(as_of.day == last_day)))

    # ---------------- history (only facts dated on or before as_of) ----------------
    approved = {}
    for a in _lst(H.get("approvals")):
        m = _str(a.get("milestone"))
        d = _date(a.get("actual_date"))
        if m in MILESTONES and d is not None and d <= as_of:
            if m not in approved or d < approved[m]:
                approved[m] = d

    roles = {}
    for a in _lst(H.get("assignments")):
        aid = _str(a.get("id"))
        if aid is not None:
            roles[aid] = a.get("role")

    tcs = {}
    for t in _lst(H.get("timecards")):
        tid = _str(t.get("id"))
        ws = _date(t.get("week_start"))
        if tid is not None and ws is not None and ws <= as_of:
            tcs[tid] = t

    win_lo = max(SUPPORT_START, TERM_START)
    win_hi = min(TERM_END, as_of)

    def tc_ok(t):
        return t.get("status") == "Approved" and t.get("billable") is True

    def tc_hours(t):
        h = t.get("hours_q")
        if not isinstance(h, list) or len(h) != 7:
            return None
        out = []
        for v in h:
            iv = _int(v)
            if iv is None or iv < 0:
                return None
            out.append(iv)
        return out

    def tc_rate(t):
        aid = _str(t.get("assignment"))
        if aid is None:
            return None
        role = roles.get(aid)
        if not isinstance(role, str):
            return None
        return RATES.get(role)

    def elig(t, frm, to):
        hs = tc_hours(t)
        ws = _date(t.get("week_start"))
        if hs is None or ws is None or not tc_ok(t):
            return 0
        tot = 0
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if frm <= d <= to and win_lo <= d <= win_hi:
                tot += hs[i]
        return tot

    # ---------------- billing events ----------------
    old_events = _lst(L.get("billing_events"))
    new_events = _lst(post.get("billing_events"))
    all_events = [(e, False) for e in old_events] + [(e, True) for e in new_events]

    ev_ids = [e.get("id") for e, _ in all_events]
    inv.append(("billing event ids are present and unique",
                z3.BoolVal(all(isinstance(i, str) for i in ev_ids) and
                           len(set(i for i in ev_ids if isinstance(i, str))) == len(ev_ids))))

    inv.append(("new invoices dated on the posting month end",
                _and([_date(e.get("date")) == as_of for e in new_events])))

    items = []  # (item, event, is_new)
    for e, is_new in all_events:
        for it in _lst(e.get("items")):
            items.append((it, e, is_new))
        if is_new and not isinstance(e.get("items"), list):
            items.append(({"category": None}, e, True))

    inv.append(("billing items only of categories this contract allows (hourly time, milestones)",
                _and([it.get("category") in ALLOWED_BILLING_CATEGORIES
                      for it, e, n in items if n])))

    # ---- timecard items ----
    tc_items = []
    for it, e, n in items:
        if it.get("category") != "Timecard":
            continue
        tc_items.append({
            "tid": _str(it.get("timecard")),
            "frm": _date(it.get("work_from")),
            "to": _date(it.get("work_to")),
            "h": _int(it.get("hours_q")),
            "rate": _int(it.get("rate")),
            "amt": _int(it.get("amount")),
            "event": e,
            "new": n,
        })

    c_ident, c_rate, c_dates, c_hours, c_amt = [], [], [], [], []
    for x in tc_items:
        if not x["new"]:
            continue
        t = tcs.get(x["tid"]) if x["tid"] is not None else None
        c_ident.append(t is not None and tc_ok(t) and tc_rate(t) is not None)
        exp_rate = tc_rate(t) if t is not None else None
        if x["rate"] is None or exp_rate is None:
            c_rate.append(False)
        else:
            c_rate.append(z3.IntVal(x["rate"]) == z3.IntVal(exp_rate))
        ws = _date(t.get("week_start")) if t is not None else None
        frm, to = x["frm"], x["to"]
        if frm is None or to is None or ws is None:
            c_dates.append(False)
            c_hours.append(False)
        else:
            c_dates.append(frm <= to and ws <= frm and to <= ws + datetime.timedelta(days=6)
                           and frm >= win_lo and to <= win_hi)
            if x["h"] is None:
                c_hours.append(False)
            else:
                c_hours.append(z3.And(z3.IntVal(x["h"]) >= 0,
                                      z3.IntVal(x["h"]) <= z3.IntVal(elig(t, frm, to))))
        if x["amt"] is None or x["h"] is None or x["rate"] is None:
            c_amt.append(False)
        else:
            c_amt.append(z3.IntVal(x["amt"]) * 4 == z3.IntVal(x["h"]) * z3.IntVal(x["rate"]))

    inv.append(("time billed only from approved, billable timecards with a rated role", _and(c_ident)))
    inv.append(("hourly rate equals the contract rate for the role", _and(c_rate)))
    inv.append(("time billed only for work from 2026-08-31, within the term and not after as_of", _and(c_dates)))
    inv.append(("hours billed do not exceed hours on the timecard for the dates billed", _and(c_hours)))
    inv.append(("time item amount equals hours x rate", _and(c_amt)))

    overlap_ok = True
    for i in range(len(tc_items)):
        for j in range(i + 1, len(tc_items)):
            a, b = tc_items[i], tc_items[j]
            if not (a["new"] or b["new"]):
                continue
            if a["tid"] is None or a["tid"] != b["tid"]:
                continue
            if None in (a["frm"], a["to"], b["frm"], b["to"]):
                continue
            if a["frm"] <= b["to"] and b["frm"] <= a["to"]:
                overlap_ok = False
    inv.append(("no timecard hours billed twice", z3.BoolVal(overlap_ok)))

    billed_hourly = _S([x["amt"] for x in tc_items if x["amt"] is not None])
    inv.append(("hourly fees within the $312,000 not-to-exceed amount",
                billed_hourly <= z3.IntVal(NTE_HOURLY)))

    eligible_vals = []
    for tid, t in tcs.items():
        r = tc_rate(t)
        ws = _date(t.get("week_start"))
        if r is None or ws is None or not tc_ok(t):
            continue
        eligible_vals.append(elig(t, ws, ws + datetime.timedelta(days=6)) * r // 4)
    E = _S(eligible_vals)
    inv.append(("all approved billable support hours to date invoiced (up to the not-to-exceed amount)",
                z3.If(E <= z3.IntVal(NTE_HOURLY),
                      billed_hourly == E,
                      z3.And(billed_hourly <= z3.IntVal(NTE_HOURLY),
                             billed_hourly > z3.IntVal(NTE_HOURLY - MAX_QUARTER_HOUR_VALUE)))))

    # ---- milestone items ----
    ms_items = []
    for it, e, n in items:
        if it.get("category") != "Milestone":
            continue
        ms_items.append((_str(it.get("milestone")), _int(it.get("amount")), n))

    c_ms = []
    for m, amt, n in ms_items:
        if not n:
            continue
        if m not in MILESTONES or amt is None:
            c_ms.append(False)
        else:
            c_ms.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
    inv.append(("milestone billed at its contract amount", _and(c_ms)))
    inv.append(("milestone billed only after written acceptance",
                _and([(m in approved) for m, amt, n in ms_items if n])))
    once = True
    for m in MILESTONES:
        if sum(1 for mm, a, n in ms_items if mm == m) > 1:
            once = False
    inv.append(("each milestone billed at most once", z3.BoolVal(once)))
    comp = []
    for m in approved:
        comp.append(_S([a for mm, a, n in ms_items if mm == m and a is not None]) == z3.IntVal(MILESTONES[m]))
    inv.append(("accepted milestones invoiced", _and(comp)))
    inv.append(("milestone billings within the $309,000 fixed fee",
                _S([a for mm, a, n in ms_items if a is not None]) <= z3.IntVal(FIXED_FEE)))

    # ---------------- recognition ----------------
    old_rec = _lst(L.get("recognition"))
    new_rec = _lst(post.get("recognition"))
    all_rec = [(r, False) for r in old_rec] + [(r, True) for r in new_rec]

    rec_ids = [r.get("id") for r, _ in all_rec]
    inv.append(("recognition line ids are present and unique",
                z3.BoolVal(all(isinstance(i, str) for i in rec_ids) and
                           len(set(i for i in rec_ids if isinstance(i, str))) == len(rec_ids))))
    idmap = {}
    for r, _ in all_rec:
        rid = _str(r.get("id"))
        if rid is not None and rid not in idmap:
            idmap[rid] = r

    inv.append(("new recognition recorded in the posting month",
                _and([r.get("period") == asof_month for r in new_rec])))

    def src(r):
        s = r.get("source")
        return s if isinstance(s, dict) else {}

    inv.append(("recognition sources only of types this contract allows",
                _and([src(r).get("type") in ALLOWED_RECOGNITION_SOURCES for r in new_rec])))
    inv.append(("recognition amounts are integer cents",
                _and([_int(r.get("amount")) is not None for r in new_rec])))

    ev_by_id = {}
    for e, _ in all_events:
        eid = _str(e.get("id"))
        d = _date(e.get("date"))
        if eid is not None and eid not in ev_by_id and d is not None and d <= as_of:
            ev_by_id[eid] = e

    def ev_tc_total(e):
        return _S([x["amt"] for x in tc_items if x["event"] is e and x["amt"] is not None])

    def ev_has_tc(e):
        return any(x["event"] is e for x in tc_items)

    def key(r, depth=0):
        s = src(r)
        ty = s.get("type")
        if ty == "milestone":
            return ("milestone", _str(s.get("milestone")))
        if ty == "timecard":
            return ("timecard", _str(s.get("billing_event")))
        if ty == "reversal" and depth == 0:
            tgt = idmap.get(_str(s.get("reverses")))
            if tgt is not None and tgt is not r:
                return key(tgt, 1)
            return ("bad",)
        return ("other", ty)

    c_rm, c_rt, c_rv = [], [], []
    for r in new_rec:
        s = src(r)
        ty = s.get("type")
        amt = _int(r.get("amount"))
        if ty == "milestone":
            m = _str(s.get("milestone"))
            if m not in MILESTONES or m not in approved or amt is None:
                c_rm.append(False)
            else:
                c_rm.append(z3.IntVal(amt) == z3.IntVal(MILESTONES[m]))
        elif ty == "timecard":
            e = ev_by_id.get(_str(s.get("billing_event")))
            if e is None or not ev_has_tc(e) or amt is None:
                c_rt.append(False)
            else:
                c_rt.append(z3.IntVal(amt) == ev_tc_total(e))
        elif ty == "reversal":
            tgt = idmap.get(_str(s.get("reverses")))
            reason = s.get("reason")
            if (tgt is None or tgt is r or src(tgt).get("type") == "reversal"
                    or amt is None or _int(tgt.get("amount")) is None
                    or not (isinstance(reason, str) and reason.strip())):
                c_rv.append(False)
            else:
                c_rv.append(z3.IntVal(amt) == -z3.IntVal(_int(tgt.get("amount"))))
    inv.append(("milestone revenue only for accepted milestones at contract amount", _and(c_rm)))
    inv.append(("hourly revenue equals the time invoiced on its billing event", _and(c_rt)))
    inv.append(("reversals explicit, supported and exactly undo an existing line", _and(c_rv)))

    rev_count = {}
    for r, _ in all_rec:
        if src(r).get("type") == "reversal":
            tid = _str(src(r).get("reverses"))
            rev_count[tid] = rev_count.get(tid, 0) + 1
    inv.append(("no line reversed more than once", z3.BoolVal(all(v <= 1 for v in rev_count.values()))))

    net = {}
    for r, _ in all_rec:
        amt = _int(r.get("amount"))
        if amt is None:
            continue
        net.setdefault(key(r), []).append(amt)

    c_net_m = []
    for m, v in MILESTONES.items():
        exp = v if m in approved else 0
        c_net_m.append(_S(net.get(("milestone", m), [])) == z3.IntVal(exp))
    inv.append(("milestone revenue recognised exactly once, on acceptance", _and(c_net_m)))

    c_net_t = []
    for eid, e in ev_by_id.items():
        if ev_has_tc(e):
            c_net_t.append(_S(net.get(("timecard", eid), [])) == ev_tc_total(e))
    for k, v in net.items():
        if k[0] == "timecard" and (k[1] not in ev_by_id or not ev_has_tc(ev_by_id[k[1]])):
            c_net_t.append(_S(v) == z3.IntVal(0))
    inv.append(("hourly revenue recognised exactly once for every invoice of time", _and(c_net_t)))

    all_amts = [_int(r.get("amount")) for r, _ in all_rec if _int(r.get("amount")) is not None]
    ms_amts = []
    for m in MILESTONES:
        ms_amts += net.get(("milestone", m), [])
    inv.append(("cumulative milestone revenue within the fixed fee", _S(ms_amts) <= z3.IntVal(FIXED_FEE)))
    inv.append(("cumulative revenue within the transaction price",
                _S(all_amts) <= z3.IntVal(FIXED_FEE + NTE_HOURLY)))
    return inv


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        inv = _check(history, ledger, action)
    except Exception:
        inv = [("posting could be evaluated against the contract", z3.BoolVal(False))]
    return {"invariants": inv, "unknown": []}
