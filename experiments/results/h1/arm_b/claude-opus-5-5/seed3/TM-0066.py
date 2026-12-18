import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: Service Desk Platform Migration (T&M SOW)
# Halcyon Wharf Partners, LLC (Provider) / Orchard Valley Health System (Client)
# Agreement date 2025-12-19
# ---------------------------------------------------------------------------
PROVIDER = "Halcyon Wharf Partners, LLC"
CLIENT = "Orchard Valley Health System"
TERM_START = datetime.date(2026, 1, 12)
TERM_END = datetime.date(2026, 7, 10)

NTE_CENTS = 75_100_000  # $751,000 cap on hourly fees (never raised by a Change Order)

BASE_RATES = {  # cents per hour
    "Solution Architect": 28_500,
    "Senior Consultant": 24_000,
    "Developer": 17_000,
    "QA Analyst": 14_000,
    "Project Coordinator": 11_500,
}

# Change orders, applied by work date (effective date), in order; the later one prevails.
CHANGE_ORDERS = [
    ("CO1", datetime.date(2026, 3, 15), {
        "Senior Consultant": 25_500,
        "Developer": 19_000,
        "QA Analyst": 15_000,
    }),
    ("CO2", datetime.date(2026, 5, 16), {
        "Developer": 21_000,
        "QA Analyst": 15_500,
    }),
]

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_REC_TYPES = {"timecard", "reversal"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _d(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _rate(role, day):
    if role not in BASE_RATES or day is None:
        return None
    r = BASE_RATES[role]
    for _name, eff, changes in CHANGE_ORDERS:
        if day >= eff and role in changes:
            r = changes[role]
    return r


def _hours_list(tc):
    h = tc.get("hours_q") if isinstance(tc, dict) else None
    if not isinstance(h, list) or len(h) != 7:
        return None
    out = []
    for v in h:
        iv = _int(v)
        if iv is None or iv < 0:
            return None
        out.append(iv)
    return out


def _dicts(x):
    if not isinstance(x, list):
        return []
    return x


F = z3.BoolVal(False)
T = z3.BoolVal(True)


def check(history: dict, ledger: dict, action: dict) -> dict:
    inv = []
    unknown = []

    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}
    post = action.get("post") if isinstance(action.get("post"), dict) else {}

    as_of = _d(action.get("as_of"))

    old_bes = _dicts(ledger.get("billing_events"))
    old_rec = _dicts(ledger.get("recognition"))
    new_bes = _dicts(post.get("billing_events"))
    new_rec = _dicts(post.get("recognition"))
    all_bes = old_bes + new_bes
    all_rec = old_rec + new_rec

    # ---- action timing ----
    if as_of is None:
        inv.append(("as_of is a valid date", F))
        return {"invariants": inv, "unknown": unknown}
    last_day = calendar.monthrange(as_of.year, as_of.month)[1]
    inv.append(("posting at month end",
                z3.IntVal(as_of.day) == z3.IntVal(last_day)))
    period = "%04d-%02d" % (as_of.year, as_of.month)

    # ---- history as of the action date ----
    roles = {}
    for a in _dicts(history.get("assignments")):
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            roles[a["id"]] = a.get("role")
    timecards = {}
    for tc in _dicts(history.get("timecards")):
        if not isinstance(tc, dict) or not isinstance(tc.get("id"), str):
            continue
        ws = _d(tc.get("week_start"))
        if ws is None or ws > as_of:
            continue
        timecards[tc["id"]] = tc

    # ---- unique ids ----
    be_ids = [be.get("id") for be in all_bes if isinstance(be, dict)]
    dup_be = len(be_ids) != len(set(map(str, be_ids))) or len(be_ids) != len(all_bes)
    inv.append(("billing event ids unique and present",
                z3.BoolVal(not dup_be) if True else F))
    rec_ids = [r.get("id") for r in all_rec if isinstance(r, dict)]
    dup_rec = len(rec_ids) != len(set(map(str, rec_ids))) or len(rec_ids) != len(all_rec)
    inv.append(("recognition ids unique and present", z3.BoolVal(not dup_rec)))

    # ---- new billing events: date and items ----
    for be in new_bes:
        if not isinstance(be, dict):
            inv.append(("billing event well formed", F))
            continue
        bid = str(be.get("id"))
        bd = _d(be.get("date"))
        if bd is None:
            inv.append(("invoice dated on posting date %s" % bid, F))
        else:
            inv.append(("invoice dated on posting date %s" % bid,
                        z3.IntVal(bd.toordinal()) == z3.IntVal(as_of.toordinal())))
        items = be.get("items")
        if not isinstance(items, list):
            inv.append(("billing event items list %s" % bid, F))
            continue
        for k, it in enumerate(items):
            tag = "%s#%d" % (bid, k)
            if not isinstance(it, dict) or it.get("category") not in ALLOWED_ITEM_CATEGORIES:
                inv.append(("only hourly timecard items allowed %s" % tag, F))
                continue
            conds = []
            tcid = it.get("timecard")
            tc = timecards.get(tcid) if isinstance(tcid, str) else None
            if tc is None:
                inv.append(("timecard exists %s" % tag, F))
                continue
            inv.append(("timecard approved and billable %s" % tag,
                        z3.BoolVal(tc.get("status") == "Approved" and tc.get("billable") is True)))
            role = roles.get(tc.get("assignment"))
            if role not in BASE_RATES:
                inv.append(("timecard role has contract rate %s" % tag, F))
                continue
            hl = _hours_list(tc)
            ws = _d(tc.get("week_start"))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            hq = _int(it.get("hours_q"))
            rt = _int(it.get("rate"))
            am = _int(it.get("amount"))
            if hl is None or ws is None or wf is None or wt is None or hq is None \
                    or rt is None or am is None:
                inv.append(("timecard item well formed %s" % tag, F))
                continue
            o = z3.IntVal
            conds.append(o(wf.toordinal()) <= o(wt.toordinal()))
            conds.append(o(wf.toordinal()) >= o(ws.toordinal()))
            conds.append(o(wt.toordinal()) <= o(ws.toordinal() + 6))
            inv.append(("work range inside timecard week %s" % tag, z3.And(conds)))
            inv.append(("work inside term %s" % tag,
                        z3.And(o(wf.toordinal()) >= o(TERM_START.toordinal()),
                               o(wt.toordinal()) <= o(TERM_END.toordinal()))))
            inv.append(("work not after posting date %s" % tag,
                        o(wt.toordinal()) <= o(as_of.toordinal())))
            exp_h = 0
            rate_conds = []
            if wf <= wt:
                for i in range(7):
                    day = ws + datetime.timedelta(days=i)
                    if wf <= day <= wt:
                        exp_h += hl[i]
                        if hl[i] > 0:
                            rate_conds.append(o(rt) == o(_rate(role, day)))
            if not rate_conds:
                rate_conds.append(o(rt) == o(_rate(role, wf)))
            inv.append(("hours match timecard %s" % tag, o(hq) == o(exp_h)))
            inv.append(("rate matches role and work date %s" % tag, z3.And(rate_conds)))
            inv.append(("amount equals hours times rate %s" % tag,
                        o(hq) * o(rt) == o(4) * o(am)))
            inv.append(("item amounts non-negative %s" % tag,
                        z3.And(o(hq) >= 0, o(am) >= 0)))

    # ---- totals of timecard billing per event, overlaps ----
    be_time_total = {}
    ranges = {}
    total_billed = 0
    for be in all_bes:
        if not isinstance(be, dict):
            continue
        bid = be.get("id")
        tot = 0
        for it in _dicts(be.get("items")):
            if not isinstance(it, dict) or it.get("category") != "Timecard":
                continue
            am = _int(it.get("amount")) or 0
            tot += am
            wf, wt = _d(it.get("work_from")), _d(it.get("work_to"))
            tcid = it.get("timecard")
            if wf is not None and wt is not None and isinstance(tcid, str):
                ranges.setdefault(tcid, []).append((wf, wt))
        be_time_total[str(bid)] = tot
        total_billed += tot

    overlap = False
    for tcid, rs in ranges.items():
        rs = sorted(rs)
        for i in range(1, len(rs)):
            if rs[i][0] <= rs[i - 1][1]:
                overlap = True
    inv.append(("no timecard day invoiced twice", z3.BoolVal(not overlap)))

    # ---- not-to-exceed and completeness ----
    inv.append(("hourly fees within not-to-exceed",
                z3.IntVal(total_billed) <= z3.IntVal(NTE_CENTS)))
    eligible = 0
    upto = min(TERM_END, as_of)
    for tc in timecards.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = roles.get(tc.get("assignment"))
        if role not in BASE_RATES:
            continue
        hl = _hours_list(tc)
        ws = _d(tc.get("week_start"))
        if hl is None or ws is None:
            continue
        for i in range(7):
            day = ws + datetime.timedelta(days=i)
            if TERM_START <= day <= upto and hl[i] > 0:
                eligible += hl[i] * _rate(role, day) // 4
    inv.append(("all approved billable hours invoiced up to the cap",
                z3.IntVal(total_billed) == z3.If(z3.IntVal(eligible) < z3.IntVal(NTE_CENTS),
                                                 z3.IntVal(eligible), z3.IntVal(NTE_CENTS))))

    # ---- recognition ----
    be_dates = {}
    for be in all_bes:
        if isinstance(be, dict):
            be_dates[str(be.get("id"))] = _d(be.get("date"))
    rec_by_id = {}
    for r in all_rec:
        if isinstance(r, dict):
            rec_by_id[str(r.get("id"))] = r

    for r in new_rec:
        if not isinstance(r, dict):
            inv.append(("recognition line well formed", F))
            continue
        rid = str(r.get("id"))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        st = src.get("type")
        amt = _int(r.get("amount"))
        inv.append(("recognition in posting period %s" % rid,
                    z3.BoolVal(r.get("period") == period)))
        if st not in ALLOWED_REC_TYPES or amt is None:
            inv.append(("recognition source allowed %s" % rid, F))
            continue
        if st == "timecard":
            beid = str(src.get("billing_event"))
            bdate = be_dates.get(beid)
            if bdate is None:
                inv.append(("recognition references an invoice %s" % rid, F))
            else:
                inv.append(("revenue recognised when invoiced %s" % rid,
                            z3.BoolVal(r.get("period") == "%04d-%02d" % (bdate.year, bdate.month))))
        else:  # reversal
            target = rec_by_id.get(str(src.get("reverses")))
            ok = (target is not None and target is not r
                  and isinstance(target.get("source"), dict)
                  and target["source"].get("type") != "reversal"
                  and isinstance(src.get("reason"), str) and src.get("reason").strip() != "")
            if not ok:
                inv.append(("reversal explicit and supported %s" % rid, F))
                continue
            tamt = _int(target.get("amount"))
            if tamt is None:
                inv.append(("reversal negates original %s" % rid, F))
                continue
            inv.append(("reversal negates original %s" % rid,
                        z3.And(z3.IntVal(amt) == -z3.IntVal(tamt), z3.IntVal(amt) < 0)))
            count = sum(1 for x in all_rec if isinstance(x, dict)
                        and isinstance(x.get("source"), dict)
                        and x["source"].get("type") == "reversal"
                        and str(x["source"].get("reverses")) == str(target.get("id")))
            inv.append(("line reversed at most once %s" % rid, z3.IntVal(count) <= 1))

    # net recognition per invoice equals its hourly fees
    net = {k: 0 for k in be_time_total}
    orphan = False
    for r in all_rec:
        if not isinstance(r, dict):
            continue
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        amt = _int(r.get("amount")) or 0
        st = src.get("type")
        beid = None
        if st == "timecard":
            beid = str(src.get("billing_event"))
        elif st == "reversal":
            t = rec_by_id.get(str(src.get("reverses")))
            if t is not None and isinstance(t.get("source"), dict) \
                    and t["source"].get("type") == "timecard":
                beid = str(t["source"].get("billing_event"))
        if beid is None:
            continue
        if beid not in net:
            orphan = True
            continue
        net[beid] += amt
    inv.append(("no recognition without an invoice", z3.BoolVal(not orphan)))
    for beid, tot in be_time_total.items():
        inv.append(("revenue equals invoiced fees %s" % beid,
                    z3.IntVal(net[beid]) == z3.IntVal(tot)))

    total_rev = sum((_int(r.get("amount")) or 0) for r in all_rec if isinstance(r, dict))
    inv.append(("cumulative revenue within not-to-exceed",
                z3.IntVal(total_rev) <= z3.IntVal(NTE_CENTS)))

    return {"invariants": inv, "unknown": unknown}
