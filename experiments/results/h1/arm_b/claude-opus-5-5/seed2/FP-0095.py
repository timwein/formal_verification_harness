import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee) for the Professional Services
# Automation Rollout.
# Provider: Brightwater Advisory Partners, Inc.
# Client:   Granite Basin Water District
# Agreement date: 2025-11-11. Term: 2025-11-24 to 2026-08-04.
# All money is in integer cents.
# ---------------------------------------------------------------------------
AGREEMENT_DATE = "2025-11-11"
TERM_START = "2025-11-24"
TERM_END = "2026-08-04"

BASE_FIXED_FEE = 31600000          # $316,000
BASE_HOLDBACK = 4740000            # $47,400 (15% of fixed fee)
BASE_MILESTONES = {
    "M1": 5350000,   # Discovery and Requirements Sign-off, target 2026-01-13
    "M2": 3200000,   # Solution Design Approval, target 2026-02-27
    "M3": 4300000,   # Configuration Complete, target 2026-03-27
    "M4": 4300000,   # Data Migration Dry Run Complete, target 2026-05-06
    "M5": 3200000,   # System Integration Testing Complete, target 2026-06-11
    "M6": 6510000,   # Production Go-Live, target 2026-07-14
}

# M6 may also be treated as accepted once it is substantially complete, as
# reasonably determined by the Client. A Provider claim is not acceptance.
SUBSTANTIAL_COMPLETION_MILESTONE = "M6"

# Change Order No. 1: signed 2026-04-16, effective 2026-04-27.
CO1_SIGNED = "2026-04-16"
CO1_EFFECTIVE = "2026-04-27"
CO1_NEW_MILESTONES = {"M7": 6205000}   # Additional Integration: Payment Gateway, target 2026-06-29
CO1_FEE_INCREASE = 7300000             # +$73,000
CO1_HOLDBACK_INCREASE = 1095000        # +$10,950
CO1_FIXED_FEE = BASE_FIXED_FEE + CO1_FEE_INCREASE        # $389,000
CO1_HOLDBACK = BASE_HOLDBACK + CO1_HOLDBACK_INCREASE     # $58,350

ALL_MILESTONES = dict(BASE_MILESTONES)
ALL_MILESTONES.update(CO1_NEW_MILESTONES)


def _date(s):
    if not isinstance(s, str) or len(s) != 10:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _str(x):
    return x if isinstance(x, str) else None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)

    as_of = _date(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("action has a valid as_of date", z3.BoolVal(False))],
                "unknown": []}
    month = as_of.isoformat()[:7]
    co1_eff = _date(CO1_EFFECTIVE)
    co1_active = as_of >= co1_eff

    milestones = dict(BASE_MILESTONES)
    if co1_active:
        milestones.update(CO1_NEW_MILESTONES)
    fixed_fee = CO1_FIXED_FEE if co1_active else BASE_FIXED_FEE

    # ------------------------------------------------------------------
    # Acceptance dates (facts dated on or before as_of only)
    # ------------------------------------------------------------------
    acc = {}

    def _accept(m, d):
        if m not in ALL_MILESTONES or d is None or d > as_of:
            return
        if m in CO1_NEW_MILESTONES:
            if as_of < co1_eff:
                return
            if d < co1_eff:
                d = co1_eff
        if m not in acc or d < acc[m]:
            acc[m] = d

    for a in _list(history.get("approvals")):
        a = _dict(a)
        _accept(_str(a.get("milestone")), _date(a.get("actual_date")))

    # Substantial completion of M6: claims link judgment ids to M6;
    # only a recorded, granted determination counts.
    m6_judgments = set()
    for c in _list(history.get("claims")):
        c = _dict(c)
        cd = _date(c.get("claimed_date"))
        j = c.get("judgment")
        if (_str(c.get("milestone")) == SUBSTANTIAL_COMPLETION_MILESTONE and cd is not None
                and cd <= as_of and isinstance(j, str)):
            m6_judgments.add(j)
    determined = set()
    for d in _list(history.get("determinations")):
        d = _dict(d)
        dd = _date(d.get("date"))
        j = d.get("judgment")
        if not isinstance(j, str) or dd is None or dd > as_of:
            continue
        if j in m6_judgments:
            determined.add(j)
            if d.get("granted") is True:
                _accept(SUBSTANTIAL_COMPLETION_MILESTONE, dd)
    if SUBSTANTIAL_COMPLETION_MILESTONE not in acc:
        pending = [j for j in sorted(m6_judgments) if j not in determined]
        if pending:
            unknown.append("M6 substantial-completion claim (%s) has no recorded Client "
                           "determination; whether M6 and the holdback are earned is undecided"
                           % ", ".join(pending))

    # Holdback earned as of as_of (Final Acceptance = every milestone accepted)
    base_final = None
    if all(m in acc for m in BASE_MILESTONES):
        base_final = max(acc[m] for m in BASE_MILESTONES)
    if not co1_active:
        hb_earned = BASE_HOLDBACK if base_final is not None else 0
    else:
        if all(m in acc for m in ALL_MILESTONES):
            hb_earned = CO1_HOLDBACK
        elif base_final is not None and base_final < co1_eff:
            hb_earned = BASE_HOLDBACK
        else:
            hb_earned = 0

    # ------------------------------------------------------------------
    # Gather ledger + post
    # ------------------------------------------------------------------
    post = _dict(action.get("post"))
    all_be = [(_dict(b), False) for b in _list(ledger.get("billing_events"))] + \
             [(_dict(b), True) for b in _list(post.get("billing_events"))]
    all_rt = [(_dict(r), False) for r in _list(ledger.get("recognition"))] + \
             [(_dict(r), True) for r in _list(post.get("recognition"))]

    well_formed = True

    # Unique ids
    be_ids = [b.get("id") for b, _ in all_be]
    rt_ids = [r.get("id") for r, _ in all_rt]
    ids_ok = True
    for ids in (be_ids, rt_ids):
        seen = set()
        for i in ids:
            if not isinstance(i, str) or i in seen:
                ids_ok = False
            else:
                seen.add(i)
    invariants.append(("unique billing event and recognition ids (no duplicates)",
                       z3.BoolVal(ids_ok)))

    # ------------------------------------------------------------------
    # Billing
    # ------------------------------------------------------------------
    billed = {}
    dated_ok = True
    category_ok = True
    ms_amount_terms = []
    hb_positive_terms = []
    for be, is_post in all_be:
        if is_post:
            bd = _date(be.get("date"))
            if bd is None or bd > as_of or bd.isoformat()[:7] != month:
                dated_ok = False
        items = be.get("items")
        if not isinstance(items, list) or (is_post and not items):
            if is_post:
                category_ok = False
            items = _list(items)
        for it in items:
            it = _dict(it)
            amt = _int(it.get("amount"))
            if amt is None:
                well_formed = False
                amt = 0
            cat = it.get("category")
            if cat == "Milestone":
                m = _str(it.get("milestone"))
                key = ("milestone", m)
                if is_post:
                    if m not in milestones:
                        category_ok = False
                    else:
                        ms_amount_terms.append(z3.IntVal(amt) == z3.IntVal(milestones[m]))
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                key = ("holdback",)
                if is_post:
                    hb_positive_terms.append(z3.IntVal(amt) > 0)
            else:
                key = ("other",)
                if is_post:
                    category_ok = False
            billed.setdefault(key, []).append(amt)

    # ------------------------------------------------------------------
    # Recognition
    # ------------------------------------------------------------------
    by_id = {}
    for r, _ in all_rt:
        i = r.get("id")
        if isinstance(i, str) and i not in by_id:
            by_id[i] = r

    def rkey(line):
        src = _dict(line.get("source"))
        t = src.get("type")
        if t == "milestone":
            return ("milestone", _str(src.get("milestone")))
        if t == "holdback":
            return ("holdback",)
        if t == "reversal":
            tid = src.get("reverses")
            target = by_id.get(tid) if isinstance(tid, str) else None
            if target is None or target is line:
                return ("bad",)
            if _dict(target.get("source")).get("type") == "reversal":
                return ("bad",)
            return rkey(target)
        return ("other",)

    recognized = {}
    rev_counts = {}
    rec_positive_terms = []
    reversal_terms = []
    for r, is_post in all_rt:
        amt = _int(r.get("amount"))
        if amt is None:
            well_formed = False
            amt = 0
        src = _dict(r.get("source"))
        t = src.get("type")
        key = rkey(r)
        recognized.setdefault(key, []).append(amt)
        if t == "reversal":
            tid = src.get("reverses")
            if isinstance(tid, str):
                rev_counts[tid] = rev_counts.get(tid, 0) + 1
        if not is_post:
            continue
        if r.get("period") != month:
            dated_ok = False
        if t == "milestone":
            if _str(src.get("milestone")) not in milestones:
                category_ok = False
            rec_positive_terms.append(z3.IntVal(amt) > 0)
        elif t == "holdback":
            rec_positive_terms.append(z3.IntVal(amt) > 0)
        elif t == "reversal":
            tid = src.get("reverses")
            target = by_id.get(tid) if isinstance(tid, str) else None
            reason = src.get("reason")
            if (key == ("bad",) or target is None or not isinstance(reason, str)
                    or not reason.strip()):
                reversal_terms.append(z3.BoolVal(False))
            else:
                tamt = _int(target.get("amount"))
                if tamt is None:
                    reversal_terms.append(z3.BoolVal(False))
                else:
                    reversal_terms.append(z3.IntVal(amt) == z3.IntVal(-tamt))
        else:
            category_ok = False

    for tid, n in rev_counts.items():
        if n > 1:
            reversal_terms.append(z3.BoolVal(False))

    invariants.append(("amounts are integer cents", z3.BoolVal(well_formed)))
    invariants.append(("postings dated in the as_of month (billing on/before as_of; recognition period = as_of month)",
                       z3.BoolVal(dated_ok)))
    invariants.append(("only contract billing/revenue types (milestones in effect, holdback, reversals)",
                       z3.BoolVal(category_ok)))
    invariants.append(("milestone invoice items equal the contract milestone amount",
                       z3.And(ms_amount_terms) if ms_amount_terms else z3.BoolVal(True)))
    invariants.append(("non-reversal amounts are positive",
                       z3.And(rec_positive_terms + hb_positive_terms)
                       if (rec_positive_terms or hb_positive_terms) else z3.BoolVal(True)))
    invariants.append(("reversals are explicit, supported, exact and not repeated",
                       z3.And(reversal_terms) if reversal_terms else z3.BoolVal(True)))

    # ------------------------------------------------------------------
    # Net position per milestone and holdback: earned on acceptance
    # (no earlier, nothing missing, no duplicates)
    # ------------------------------------------------------------------
    for m in sorted(ALL_MILESTONES):
        expected = ALL_MILESTONES[m] if (m in milestones and m in acc) else 0
        key = ("milestone", m)
        invariants.append(("%s billed = %s on written acceptance only" % (m, ALL_MILESTONES[m]),
                           _sum(billed.get(key, [])) == z3.IntVal(expected)))
        invariants.append(("%s revenue = %s on written acceptance only" % (m, ALL_MILESTONES[m]),
                           _sum(recognized.get(key, [])) == z3.IntVal(expected)))

    invariants.append(("holdback billed only on Final Acceptance, in the amount in effect",
                       _sum(billed.get(("holdback",), [])) == z3.IntVal(hb_earned)))
    invariants.append(("holdback revenue only on Final Acceptance, in the amount in effect",
                       _sum(recognized.get(("holdback",), [])) == z3.IntVal(hb_earned)))

    invariants.append(("no billing or revenue outside contract items",
                       z3.And(_sum(billed.get(("other",), [])) == z3.IntVal(0),
                              _sum(recognized.get(("other",), [])) == z3.IntVal(0),
                              _sum(recognized.get(("bad",), [])) == z3.IntVal(0))))

    total_billed = _sum([a for v in billed.values() for a in v])
    total_rec = _sum([a for v in recognized.values() for a in v])
    invariants.append(("cumulative revenue within fixed fee",
                       z3.And(total_rec >= z3.IntVal(0), total_rec <= z3.IntVal(fixed_fee))))
    invariants.append(("cumulative billing within fixed fee",
                       z3.And(total_billed >= z3.IntVal(0), total_billed <= z3.IntVal(fixed_fee))))

    return {"invariants": invariants, "unknown": unknown}
