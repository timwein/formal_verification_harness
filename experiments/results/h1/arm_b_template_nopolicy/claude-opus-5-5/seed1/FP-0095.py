import z3
import datetime
import calendar

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Brightwater Advisory Partners, Inc. /
# Granite Basin Water District, "Professional Services Automation Rollout",
# Agreement Date 2025-11-11.  Change Order No. 1 is effective 2026-04-27.
# Money is in integer cents.
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2025, 11, 24)
TERM_END = datetime.date(2026, 8, 4)

FEE_ORIGINAL = 31600000            # $316,000
FEE_AFTER_CO1 = 38900000           # $316,000 + $73,000

MILESTONES_ORIGINAL = {
    "M1": 5350000,   # Discovery and Requirements Sign-off
    "M2": 3200000,   # Solution Design Approval
    "M3": 4300000,   # Configuration Complete
    "M4": 4300000,   # Data Migration Dry Run Complete
    "M5": 3200000,   # System Integration Testing Complete
    "M6": 6510000,   # Production Go-Live
}
CO1_EFFECTIVE = datetime.date(2026, 4, 27)
CO1_MILESTONE = "M7"               # Additional Integration: Payment Gateway
CO1_MILESTONE_AMOUNT = 6205000     # $62,050

HOLDBACK_ORIGINAL = 4740000        # 15% of $316,000
HOLDBACK_CO1_ADD = 1095000         # increase under CO1

# Milestone that may be treated as accepted on the Client's determination
# that it is substantially complete.
SUBSTANTIAL_COMPLETION_MILESTONE = "M6"

ALL_MILESTONES = dict(MILESTONES_ORIGINAL)
ALL_MILESTONES[CO1_MILESTONE] = CO1_MILESTONE_AMOUNT

HB_KEY = "__HOLDBACK__"

# Billing item kinds this contract allows: Milestone items and the
# holdback release.  Recognition source types it allows: milestone,
# holdback and reversal.
ALLOWED_REC_TYPES = ("milestone", "holdback", "reversal")


# ---------------------------------------------------------------------------
# Input helpers: tolerant parsing, so malformed data never raises.
# ---------------------------------------------------------------------------
def _d(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s.strip())
    except Exception:
        return None


def _period(s):
    """Parse 'YYYY-MM' into (year, month), or None."""
    if not isinstance(s, str):
        return None
    try:
        parts = s.strip().split("-")
        if len(parts) != 2:
            return None
        y, m = int(parts[0]), int(parts[1])
        if not (1 <= m <= 12) or y < 1:
            return None
        return (y, m)
    except Exception:
        return None


def _period_end(p):
    y, m = p
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


# ---------------------------------------------------------------------------
# Z3 helpers
# ---------------------------------------------------------------------------
def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(vals)


def _conj(lst):
    if not lst:
        return z3.BoolVal(True)
    return z3.And(lst)


# ---------------------------------------------------------------------------
# Contract terms as of a given date
# ---------------------------------------------------------------------------
def _active_milestones(d):
    """Milestones that exist under the contract as of date d."""
    ms = dict(MILESTONES_ORIGINAL)
    if d >= CO1_EFFECTIVE:
        ms[CO1_MILESTONE] = CO1_MILESTONE_AMOUNT
    return ms


def _fee(d):
    return FEE_AFTER_CO1 if d >= CO1_EFFECTIVE else FEE_ORIGINAL


def _holdback_earned(acc, d):
    """Holdback payable/earned as of date d.

    Final Acceptance occurs when every Milestone has been accepted.  If all
    original Milestones were accepted before CO1 took effect, the original
    holdback was earned then, and the CO1 increase is earned once M7 is
    accepted.  Otherwise the full amended holdback is earned on acceptance
    of all seven Milestones.
    """
    orig = [acc.get(m) for m in MILESTONES_ORIGINAL]
    if all(x is not None for x in orig):
        ofa = max(orig)
        if ofa < CO1_EFFECTIVE:
            h = 0
            if ofa <= d:
                h += HOLDBACK_ORIGINAL
            if CO1_MILESTONE in acc and max(ofa, acc[CO1_MILESTONE]) <= d:
                h += HOLDBACK_CO1_ADD
            return h
        if CO1_MILESTONE in acc:
            fa = max(orig + [acc[CO1_MILESTONE]])
            if fa <= d:
                return HOLDBACK_ORIGINAL + HOLDBACK_CO1_ADD
    return 0


def _earned(key, acc, d):
    if key == HB_KEY:
        return _holdback_earned(acc, d)
    if key in ALL_MILESTONES and key in acc and acc[key] <= d:
        if key == CO1_MILESTONE and d < CO1_EFFECTIVE:
            return 0
        return ALL_MILESTONES[key]
    return 0


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))],
                "unknown": []}


def _check(history, ledger, action):
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)
    inv = []
    unknown = []

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid as_of date", z3.BoolVal(False))],
                "unknown": []}
    as_of_month = (as_of.year, as_of.month)
    active = _active_milestones(as_of)

    # ---------------- Milestone acceptance (facts dated on or before as_of)
    acc = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        d = _d(a.get("actual_date"))
        if d is None or d > as_of:
            continue
        if m in MILESTONES_ORIGINAL:
            acc[m] = min(acc.get(m, d), d)
        elif m == CO1_MILESTONE and as_of >= CO1_EFFECTIVE:
            # M7 exists only from CO1's effective date.
            dd = max(d, CO1_EFFECTIVE)
            acc[m] = min(acc.get(m, dd), dd)

    # Substantial completion of M6: a Provider claim is not acceptance.
    # Only a recorded Client determination granting it counts.
    dets = []
    for x in _lst(history.get("determinations")):
        x = _dct(x)
        dd = _d(x.get("date"))
        if dd is not None and dd <= as_of:
            dets.append((x, dd))
    pending = False
    for c in _lst(history.get("claims")):
        c = _dct(c)
        if c.get("milestone") != SUBSTANTIAL_COMPLETION_MILESTONE:
            continue
        cd = _d(c.get("claimed_date"))
        if cd is None or cd > as_of:
            continue
        j = c.get("judgment")
        ds = [(x, dd) for (x, dd) in dets if x.get("judgment") == j]
        granted = [dd for (x, dd) in ds if x.get("granted") is True]
        if granted:
            g = min(granted)
            m = SUBSTANTIAL_COMPLETION_MILESTONE
            acc[m] = min(acc.get(m, g), g)
        elif not ds:
            pending = True
    if pending and SUBSTANTIAL_COMPLETION_MILESTONE not in acc:
        unknown.append(
            "M6 substantial completion has been claimed by Provider but the "
            "Client has not recorded a determination; acceptance of M6 is undecided")

    post = _dct(action.get("post"))
    led_bes = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    post_bes = [_dct(e) for e in _lst(post.get("billing_events"))]
    led_rec = [_dct(r) for r in _lst(ledger.get("recognition"))]
    post_rec = [_dct(r) for r in _lst(post.get("recognition"))]

    keys = list(ALL_MILESTONES.keys()) + [HB_KEY]

    # ======================= BILLING =======================
    led_be_ids = set(e.get("id") for e in led_bes)
    seen = set()
    id_ok = []
    date_ok = []
    for e in post_bes:
        eid = e.get("id")
        good = isinstance(eid, str) and eid != "" and eid not in led_be_ids \
            and eid not in seen
        seen.add(eid)
        id_ok.append(z3.BoolVal(bool(good)))
        d = _d(e.get("date"))
        good_d = d is not None and d <= as_of and (d.year, d.month) == as_of_month
        date_ok.append(z3.BoolVal(bool(good_d)))
    inv.append(("billing event ids are new and unique", _conj(id_ok)))
    inv.append(("billing events dated within the posting month, not after as_of",
                 _conj(date_ok)))

    # Billing items: (key, amount, date, is_post)
    bitems = []
    allowed_items = []
    amount_ok = []
    for is_post, evs in ((False, led_bes), (True, post_bes)):
        for e in evs:
            ed = _d(e.get("date"))
            if ed is None:
                ed = as_of
            for it in _lst(e.get("items")):
                it = _dct(it)
                cat = it.get("category")
                amt = _int(it.get("amount"))
                key = None
                if cat == "Milestone":
                    m = it.get("milestone")
                    if m in _active_milestones(min(ed, as_of)) and m in active:
                        key = m
                elif cat == "Miscellaneous Adjustment" and \
                        it.get("component") == "holdback_release":
                    key = HB_KEY
                if is_post:
                    allowed_items.append(z3.BoolVal(key is not None and amt is not None))
                    if key is not None and amt is not None:
                        if key == HB_KEY:
                            amount_ok.append(z3.IntVal(amt) > z3.IntVal(0))
                        else:
                            amount_ok.append(z3.IntVal(amt) ==
                                             z3.IntVal(ALL_MILESTONES[key]))
                if key is not None and amt is not None:
                    bitems.append((key, amt, ed, is_post))
    inv.append(("billing items are Milestone or holdback release only "
                "(no time, retainer, true-up, deposit, top-up or descope items)",
                _conj(allowed_items)))
    inv.append(("billed milestone amounts match the contract; holdback positive",
                _conj(amount_ok)))

    timing = []
    for (key, amt, d, is_post) in bitems:
        if not is_post:
            continue
        cum = [a for (k, a, dd, p) in bitems if k == key and dd <= d]
        timing.append(_sum(cum) <= z3.IntVal(_earned(key, acc, d)))
    inv.append(("nothing billed before the milestone is accepted / Final Acceptance, "
                "and nothing billed twice", _conj(timing)))

    complete_b = []
    for key in keys:
        tot = [a for (k, a, dd, p) in bitems if k == key]
        complete_b.append(_sum(tot) == z3.IntVal(_earned(key, acc, as_of)))
    inv.append(("every accepted milestone and earned holdback is billed exactly once",
                _conj(complete_b)))

    inv.append(("cumulative billing within the fixed fee",
                _sum([a for (_, a, _, _) in bitems]) <= z3.IntVal(_fee(as_of))))

    # ======================= RECOGNITION =======================
    all_rec = led_rec + post_rec
    by_id = {}
    for r in all_rec:
        rid = r.get("id")
        if isinstance(rid, str) and rid not in by_id:
            by_id[rid] = r

    def src(r):
        return _dct(r.get("source"))

    def key_of(r, depth=0):
        s = src(r)
        t = s.get("type")
        if t == "milestone":
            m = s.get("milestone")
            return m if m in ALL_MILESTONES else None
        if t == "holdback":
            return HB_KEY
        if t == "reversal" and depth < 1:
            tgt = by_id.get(s.get("reverses"))
            if tgt is not None and tgt is not r and src(tgt).get("type") != "reversal":
                return key_of(tgt, depth + 1)
        return None

    led_rec_ids = set(r.get("id") for r in led_rec)
    seen = set()
    rid_ok = []
    per_ok = []
    type_ok = []
    ramt_ok = []
    rev_ok = []
    rev_counts = {}
    for r in all_rec:
        s = src(r)
        if s.get("type") == "reversal":
            t = s.get("reverses")
            rev_counts[t] = rev_counts.get(t, 0) + 1

    for r in post_rec:
        rid = r.get("id")
        good = isinstance(rid, str) and rid != "" and rid not in led_rec_ids \
            and rid not in seen
        seen.add(rid)
        rid_ok.append(z3.BoolVal(bool(good)))
        p = _period(r.get("period"))
        per_ok.append(z3.BoolVal(p is not None and p == as_of_month))
        s = src(r)
        t = s.get("type")
        amt = _int(r.get("amount"))
        k = key_of(r)
        valid_type = t in ALLOWED_REC_TYPES and amt is not None and k is not None
        if valid_type and k in ALL_MILESTONES and k not in active:
            valid_type = False
        type_ok.append(z3.BoolVal(bool(valid_type)))
        if not valid_type:
            continue
        if t == "milestone":
            ramt_ok.append(z3.IntVal(amt) == z3.IntVal(ALL_MILESTONES[k]))
        elif t == "holdback":
            ramt_ok.append(z3.IntVal(amt) > z3.IntVal(0))
        elif t == "reversal":
            tgt = by_id.get(s.get("reverses"))
            tamt = _int(tgt.get("amount")) if tgt is not None else None
            reason = s.get("reason")
            ok = (tgt is not None and tamt is not None
                  and isinstance(reason, str) and reason.strip() != ""
                  and rev_counts.get(s.get("reverses"), 0) == 1)
            if ok:
                rev_ok.append(z3.And(z3.IntVal(amt) == -z3.IntVal(tamt),
                                     z3.IntVal(amt) < z3.IntVal(0)))
            else:
                rev_ok.append(z3.BoolVal(False))

    inv.append(("recognition line ids are new and unique", _conj(rid_ok)))
    inv.append(("recognition lines are for the posting month", _conj(per_ok)))
    inv.append(("recognition sources are milestone, holdback or reversal only",
                _conj(type_ok)))
    inv.append(("recognised milestone amounts match the contract; holdback positive",
                _conj(ramt_ok)))
    inv.append(("reversals are explicit, supported, exact and not duplicated",
                _conj(rev_ok)))

    # Recognition entries: (key, amount, period end bound, is_post)
    rentries = []
    for is_post, lines in ((False, led_rec), (True, post_rec)):
        for r in lines:
            k = key_of(r)
            amt = _int(r.get("amount"))
            p = _period(r.get("period"))
            if k is None or amt is None:
                continue
            if p is None:
                p = as_of_month
            rentries.append((k, amt, p, is_post))

    rtiming = []
    for (k, amt, p, is_post) in rentries:
        if not is_post:
            continue
        bound = min(_period_end(p), as_of)
        cum = [a for (kk, a, pp, _) in rentries if kk == k and pp <= p]
        rtiming.append(_sum(cum) <= z3.IntVal(_earned(k, acc, bound)))
    inv.append(("no revenue before acceptance / Final Acceptance and none recognised twice",
                _conj(rtiming)))

    complete_r = []
    for k in keys:
        tot = [a for (kk, a, _, _) in rentries if kk == k]
        complete_r.append(_sum(tot) == z3.IntVal(_earned(k, acc, as_of)))
    inv.append(("revenue recognised for every accepted milestone and earned holdback",
                _conj(complete_r)))

    inv.append(("cumulative revenue within the transaction price",
                _sum([a for (_, a, _, _) in rentries]) <= z3.IntVal(_fee(as_of))))

    return {"invariants": inv, "unknown": unknown}
