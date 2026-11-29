import z3
import datetime
import calendar

# ---- Contract figures (integer cents / quarter-hours) ----
FIXED_FEE_C = 17000000                      # $170,000
MILESTONE_C = {"M1": 7300000, "M2": 6050000, "M3": 3650000}
RATE_C = {"Solution Architect": 29000, "Project Coordinator": 11500}   # cents per hour
SUPPORT_START = datetime.date(2026, 7, 6)
CO1_EFFECTIVE = datetime.date(2026, 9, 9)
TERM_END_BASE = datetime.date(2027, 1, 11)  # original Term end
TERM_END_CO1 = datetime.date(2027, 3, 5)    # Change Order No. 1 Term end
NTE_BASE_C = 37700000                       # $377,000 original not-to-exceed
NTE_CO1_C = 51300000                        # $513,000 from Change Order No. 1
ALLOWED_SOURCES = {"milestone", "timecard", "reversal"}
ALLOWED_CATEGORIES = {"Timecard", "Milestone"}


# ---- helpers ----
def _dict(x):
    return x if isinstance(x, dict) else {}


def _lst(x):
    return x if isinstance(x, list) else []


def _s(x):
    return x if isinstance(x, str) else None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _date(x):
    if not isinstance(x, str):
        return None
    try:
        return datetime.date.fromisoformat(x)
    except Exception:
        return None


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _valid_period(p):
    if not isinstance(p, str):
        return False
    d = _date(p + "-01")
    return d is not None and _month(d) == p


def _zsum(vals):
    t = z3.IntVal(0)
    for v in vals:
        t = t + z3.IntVal(v)
    return t


def _b(x):
    return z3.BoolVal(bool(x))


def _all(lst):
    return z3.And([_b(x) for x in lst]) if lst else z3.BoolVal(True)


def _tc_total(e):
    has = False
    total = 0
    for it in _lst(e.get("items")):
        if isinstance(it, dict) and it.get("category") == "Timecard":
            has = True
            x = _int(it.get("amount"))
            if x is None:
                return has, None
            total += x
    return has, total


def _tc_item_ok(it, bd, tcs, asg, asof, tend):
    if not isinstance(it, dict) or bd is None:
        return False
    tc = tcs.get(repr(it.get("timecard")))
    if tc is None:
        return False
    if tc.get("status") != "Approved" or tc.get("billable") is not True:
        return False
    a = asg.get(repr(tc.get("assignment")))
    if a is None:
        return False
    rate = RATE_C.get(_s(a.get("role")))
    if rate is None or _int(it.get("rate")) != rate:
        return False
    wf = _date(it.get("work_from"))
    wt = _date(it.get("work_to"))
    ws = _date(tc.get("week_start"))
    if wf is None or wt is None or ws is None:
        return False
    if wf > wt or wt > bd or bd > asof:
        return False
    hrs = tc.get("hours_q")
    if not isinstance(hrs, list) or len(hrs) != 7:
        return False
    hv = [_int(h) for h in hrs]
    if any(h is None for h in hv):
        return False
    masked = []
    for i in range(7):
        day = ws + datetime.timedelta(days=i)
        inc = (wf <= day <= wt) and (SUPPORT_START <= day <= tend)
        masked.append(hv[i] if inc else 0)
    ih = it.get("hours_q")
    if not isinstance(ih, list) or len(ih) != 7:
        return False
    if [_int(h) for h in ih] != masked:
        return False
    amt = _int(it.get("amount"))
    if amt is None:
        return False
    return 4 * amt == sum(masked) * rate


def _ms_item_ok(it, bd, appr):
    if not isinstance(it, dict) or bd is None:
        return False
    m = _s(it.get("milestone"))
    if m is None or m not in MILESTONE_C:
        return False
    if _int(it.get("amount")) != MILESTONE_C[m]:
        return False
    ad = appr.get(m)
    return ad is not None and ad <= bd


def check(history, ledger, action):
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    unknown = []

    asof = _date(action.get("as_of"))
    if asof is None:
        return {"invariants": [("as_of is a valid date", _b(False))], "unknown": []}

    tend = TERM_END_CO1 if asof >= CO1_EFFECTIVE else TERM_END_BASE
    nte = NTE_CO1_C if asof >= CO1_EFFECTIVE else NTE_BASE_C
    month_asof = _month(asof)

    # ---- history indexes (only facts on or before as_of) ----
    tcs = {}
    for tc in _lst(history.get("timecards")):
        if isinstance(tc, dict):
            tcs.setdefault(repr(tc.get("id")), tc)
    asg = {}
    for a in _lst(history.get("assignments")):
        if isinstance(a, dict):
            asg.setdefault(repr(a.get("id")), a)
    appr = {}
    for a in _lst(history.get("approvals")):
        if not isinstance(a, dict):
            continue
        m = _s(a.get("milestone"))
        d = _date(a.get("actual_date"))
        if m is None or d is None or d > asof:
            continue
        if m not in appr or d < appr[m]:
            appr[m] = d

    # ---- combined ledger (old + proposed) ----
    all_be = [(e, False) for e in _lst(ledger.get("billing_events"))] + \
             [(e, True) for e in _lst(post.get("billing_events"))]
    all_rec = [(r, False) for r in _lst(ledger.get("recognition"))] + \
              [(r, True) for r in _lst(post.get("recognition"))]

    # ---- billing events ----
    be_index = {}
    be_struct = []
    be_keys = []
    tc_items = []     # (item, bd, new)
    ms_items = []     # (item, bd, new)
    bad_items = []
    for e, new in all_be:
        if not isinstance(e, dict):
            be_struct.append(False)
            be_keys.append(repr(None))
            bad_items.append(None)
            continue
        bd = _date(e.get("date"))
        key = repr(e.get("id"))
        be_keys.append(key)
        be_index.setdefault(key, (e, bd))
        be_struct.append(bd is not None and bd <= asof and _month_end(bd)
                         and (not new or bd == asof))
        for it in _lst(e.get("items")):
            if not isinstance(it, dict):
                bad_items.append(None)
                continue
            cat = it.get("category")
            if cat == "Timecard":
                tc_items.append((it, bd, new))
            elif cat == "Milestone":
                ms_items.append((it, bd, new))
            else:
                # Miscellaneous Adjustment components (retainer, true-up,
                # minimum top-up, holdback, deposit, descope) do not exist
                # in this SOW, and unknown categories are not allowed.
                bad_items.append(it)

    be_unique = len(set(be_keys)) == len(be_keys)

    tc_ok = [_tc_item_ok(it, bd, tcs, asg, asof, tend) for it, bd, _n in tc_items]

    # timecard day overlap (each day billed at most once)
    spans = {}
    span_ok = True
    for it, _bd, _n in tc_items:
        wf = _date(it.get("work_from"))
        wt = _date(it.get("work_to"))
        if wf is None or wt is None:
            span_ok = False
            continue
        spans.setdefault(repr(it.get("timecard")), []).append((wf, wt))
    for lst in spans.values():
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a, b = lst[i], lst[j]
                if not (a[1] < b[0] or b[1] < a[0]):
                    span_ok = False

    ms_ok = [_ms_item_ok(it, bd, appr) for it, bd, _n in ms_items]
    ms_bill_cnt = {}
    for it, _bd, _n in ms_items:
        k = _s(it.get("milestone"))
        if k is not None:
            ms_bill_cnt[k] = ms_bill_cnt.get(k, 0) + 1
    ms_bill_once = all(v <= 1 for v in ms_bill_cnt.values())

    hourly_billed = []
    for it, _bd, _n in tc_items:
        x = _int(it.get("amount"))
        hourly_billed.append(x if x is not None else 0)

    # ---- recognition lines ----
    rec_index = {}
    for r, _n in all_rec:
        if isinstance(r, dict):
            rec_index.setdefault(repr(r.get("id")), r)
    rec_keys = [repr(r.get("id")) if isinstance(r, dict) else repr(None) for r, _n in all_rec]
    rec_unique = len(set(rec_keys)) == len(rec_keys)

    kind_ok = []
    period_ok = []
    ms_line_ok = []
    tc_line_ok = []
    rev_line_ok = []
    ms_rec_cnt = {}
    tc_rec_cnt = {}
    rev_cnt = {}
    amounts_all = []
    amounts_ms = []
    amounts_tc = []
    m2_new = False

    for r, new in all_rec:
        if not isinstance(r, dict):
            kind_ok.append(False)
            period_ok.append(False)
            amounts_all.append(0)
            continue
        amt = _int(r.get("amount"))
        a = amt if amt is not None else 0
        per = r.get("period")
        src = _dict(r.get("source"))
        typ = _s(src.get("type"))
        period_ok.append(amt is not None and _valid_period(per) and per <= month_asof)
        kind_ok.append(typ in ALLOWED_SOURCES)
        amounts_all.append(a)

        if typ == "milestone":
            m = _s(src.get("milestone"))
            if new and m == "M2":
                m2_new = True
            ad = appr.get(m)
            ok = (m is not None and m in MILESTONE_C and amt is not None
                  and a == MILESTONE_C[m] and ad is not None and per == _month(ad))
            ms_line_ok.append(ok)
            amounts_ms.append(a)
            if m is not None:
                ms_rec_cnt[m] = ms_rec_cnt.get(m, 0) + 1
        elif typ == "timecard":
            key = repr(src.get("billing_event"))
            ev = be_index.get(key)
            ok = False
            if ev is not None:
                has, tot = _tc_total(ev[0])
                ev_date = ev[1]
                ok = (has and tot is not None and amt is not None and a == tot
                      and ev_date is not None and per == _month(ev_date))
            tc_line_ok.append(ok)
            amounts_tc.append(a)
            tc_rec_cnt[key] = tc_rec_cnt.get(key, 0) + 1
        elif typ == "reversal":
            rkey = repr(src.get("reverses"))
            ref = rec_index.get(rkey)
            reason = src.get("reason")
            ok = False
            if ref is not None and ref is not r:
                rs = _dict(ref.get("source"))
                ra = _int(ref.get("amount"))
                ok = (_s(rs.get("type")) != "reversal" and ra is not None
                      and amt is not None and a == -ra
                      and isinstance(reason, str) and reason.strip() != "")
            rev_line_ok.append(ok)
            rev_cnt[rkey] = rev_cnt.get(rkey, 0) + 1
        else:
            pass  # disallowed source: caught by kind_ok

    ms_rec_once = all(v <= 1 for v in ms_rec_cnt.values())
    tc_rec_once = all(v <= 1 for v in tc_rec_cnt.values())
    rev_once = all(v <= 1 for v in rev_cnt.values())

    # ---- unknown: substantial completion of M2 is a Client judgment ----
    m2_billed_new = any(n and isinstance(it, dict) and it.get("milestone") == "M2"
                        for it, _bd, n in ms_items)
    if (m2_new or m2_billed_new) and "M2" not in appr:
        unknown.append("M2 may be accepted by Client's substantial-completion determination, "
                       "which is not recorded and no written acceptance is on file")

    # ---- invariants ----
    invariants = [
        ("as_of is a month end", _b(_month_end(asof))),
        ("billing events: unique ids, dated on invoice date at month end",
         z3.And(_b(be_unique), _all(be_struct))),
        ("billing items: only Timecard and Milestone kinds exist in this SOW",
         _b(len(bad_items) == 0)),
        ("timecard items: approved, billable, role rate, support window, exact hours and amount",
         _all(tc_ok)),
        ("timecard days billed at most once", _b(span_ok and True) if span_ok else _b(False)),
        ("milestone billing: exact amount, once, after written acceptance",
         z3.And(_all(ms_ok), _b(ms_bill_once))),
        ("hourly billing within not-to-exceed amount",
         _zsum(hourly_billed) <= z3.IntVal(nte)),
        ("recognition lines: SOW sources only", _all(kind_ok)),
        ("recognition: unique ids, valid periods not after as_of, integer amounts",
         z3.And(_b(rec_unique), _all(period_ok))),
        ("milestone recognition: exact amount, once, in acceptance month",
         z3.And(_all(ms_line_ok), _b(ms_rec_once))),
        ("timecard recognition: equals invoiced time, once, in invoice month",
         z3.And(_all(tc_line_ok), _b(tc_rec_once))),
        ("reversal: exact negation of an existing line, once, with reason",
         z3.And(_all(rev_line_ok), _b(rev_once))),
        ("recognised milestone revenue within fixed fee",
         _zsum(amounts_ms) <= z3.IntVal(FIXED_FEE_C)),
        ("recognised hourly revenue within not-to-exceed amount",
         _zsum(amounts_tc) <= z3.IntVal(nte)),
        ("net recognised revenue within transaction price",
         _zsum(amounts_all) <= z3.IntVal(FIXED_FEE_C + nte)),
    ]

    return {"invariants": invariants, "unknown": unknown}
