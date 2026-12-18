import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: SOW (Fixed Fee), Brightwater Advisory Partners, Inc. /
# Granite Basin Water District, "Professional Services Automation Rollout"
# ---------------------------------------------------------------------------
PROVIDER = "Brightwater Advisory Partners, Inc."
CLIENT = "Granite Basin Water District"
AGREEMENT_DATE = datetime.date(2025, 11, 11)
TERM_START = datetime.date(2025, 11, 24)
TERM_END = datetime.date(2026, 8, 4)

# Base milestones (cents)
BASE_MILESTONES = {
    "M1": 5350000,   # Discovery and Requirements Sign-off
    "M2": 3200000,   # Solution Design Approval
    "M3": 4300000,   # Configuration Complete
    "M4": 4300000,   # Data Migration Dry Run Complete
    "M5": 3200000,   # System Integration Testing Complete
    "M6": 6510000,   # Production Go-Live
}
BASE_FEE = 31600000          # $316,000
BASE_HOLDBACK = 4740000      # $47,400 (15%)

# Substantial completion judgment clause applies to M6 only
SUBST_MILESTONE = "M6"

# Change Order No. 1
CO1_SIGNED = datetime.date(2026, 4, 16)
CO1_EFFECTIVE = datetime.date(2026, 4, 27)
CO1_MILESTONE = "M7"         # Additional Integration: Payment Gateway
CO1_MILESTONE_AMT = 6205000  # $62,050
CO1_FEE_INCREASE = 7300000   # $73,000
CO1_HOLDBACK_INCREASE = 1095000  # $10,950
CO1_FEE = BASE_FEE + CO1_FEE_INCREASE            # $389,000
CO1_HOLDBACK = BASE_HOLDBACK + CO1_HOLDBACK_INCREASE  # $58,350

HB_KEY = "__HOLDBACK__"


def _pd(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.datetime.strptime(s.strip(), "%Y-%m-%d").date()
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _sum(vals):
    vals = [z3.IntVal(v) for v in vals]
    if not vals:
        return z3.IntVal(0)
    return z3.Sum(*vals)


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []
    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of = _pd(action.get("as_of"))
    invariants.append(("action as_of is a valid date", z3.BoolVal(as_of is not None)))
    if as_of is None:
        as_of = datetime.date(1900, 1, 1)
    period = "%04d-%02d" % (as_of.year, as_of.month)
    month_start = as_of.replace(day=1)

    co1_in_force = as_of >= CO1_EFFECTIVE
    milestones = dict(BASE_MILESTONES)
    if co1_in_force:
        milestones[CO1_MILESTONE] = CO1_MILESTONE_AMT
    price = CO1_FEE if co1_in_force else BASE_FEE

    # ------------------------------------------------------------------
    # Acceptance dates as of as_of
    # ------------------------------------------------------------------
    acc = {}
    for a in _lst(history.get("approvals")):
        a = _dct(a)
        m = a.get("milestone")
        d = _pd(a.get("actual_date"))
        if d is None or d > as_of or m not in milestones:
            continue
        if m == CO1_MILESTONE:
            d = max(d, CO1_EFFECTIVE)
            if d > as_of:
                continue
        if m not in acc or d < acc[m]:
            acc[m] = d

    # Substantial completion of M6 (judgment by Client)
    m6_claims = []
    judgments = set()
    for c in _lst(history.get("claims")):
        c = _dct(c)
        if c.get("milestone") != SUBST_MILESTONE:
            continue
        cd = _pd(c.get("claimed_date"))
        if cd is None or cd > as_of:
            continue
        m6_claims.append(cd)
        if c.get("judgment") is not None:
            judgments.add(c.get("judgment"))
    dets = []
    for dt in _lst(history.get("determinations")):
        dt = _dct(dt)
        dd = _pd(dt.get("date"))
        if dd is None or dd > as_of:
            continue
        if dt.get("judgment") in judgments or dt.get("milestone") == SUBST_MILESTONE:
            dets.append((dd, dt.get("granted") is True))
    granted_dates = [dd for dd, g in dets if g]
    if granted_dates:
        gd = min(granted_dates)
        if SUBST_MILESTONE not in acc or gd < acc[SUBST_MILESTONE]:
            acc[SUBST_MILESTONE] = gd
    if SUBST_MILESTONE not in acc and m6_claims:
        latest_claim = max(m6_claims)
        decided = any(dd >= latest_claim for dd, _ in dets)
        if not decided:
            unknown.append("M6 substantial completion claimed but no Client determination "
                           "recorded; M6 and holdback recognition depend on it")

    # ------------------------------------------------------------------
    # Holdback earned as of as_of
    # ------------------------------------------------------------------
    hb_earned = 0
    hb_date = None
    base_ms = list(BASE_MILESTONES.keys())
    if all(m in acc for m in base_ms):
        d6 = max(acc[m] for m in base_ms)
        if d6 < CO1_EFFECTIVE:
            hb_earned = BASE_HOLDBACK
            hb_date = d6
            if CO1_MILESTONE in acc:
                hb_earned += CO1_HOLDBACK_INCREASE
        else:
            if CO1_MILESTONE in acc:
                hb_earned = CO1_HOLDBACK
                hb_date = max(d6, acc[CO1_MILESTONE])

    # ------------------------------------------------------------------
    # Gather ledger + posting
    # ------------------------------------------------------------------
    post = _dct(action.get("post"))
    old_be = [_dct(e) for e in _lst(ledger.get("billing_events"))]
    new_be = [_dct(e) for e in _lst(post.get("billing_events"))]
    old_rt = [_dct(r) for r in _lst(ledger.get("recognition"))]
    new_rt = [_dct(r) for r in _lst(post.get("recognition"))]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # Unique ids
    be_ids = [e.get("id") for e in all_be]
    rt_ids = [r.get("id") for r in all_rt]
    invariants.append(("billing event ids present and unique",
                       z3.BoolVal(all(i is not None for i in be_ids) and len(set(map(str, be_ids))) == len(be_ids))))
    invariants.append(("recognition line ids present and unique",
                       z3.BoolVal(all(i is not None for i in rt_ids) and len(set(map(str, rt_ids))) == len(rt_ids))))

    # Billing aggregation
    billed = {}
    bad_items = []
    new_dates_ok = True
    new_bill_timing_ok = True
    for idx, e in enumerate(all_be):
        is_new = idx >= len(old_be)
        ed = _pd(e.get("date"))
        if is_new and (ed is None or ed > as_of or ed < month_start):
            new_dates_ok = False
        items = e.get("items")
        if not isinstance(items, list):
            bad_items.append("items not a list")
            continue
        for it in items:
            it = _dct(it)
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None or amt <= 0:
                bad_items.append("bad amount")
                continue
            key = None
            if cat == "Milestone":
                m = it.get("milestone")
                if m in milestones:
                    key = m
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "holdback_release":
                key = HB_KEY
            if key is None:
                bad_items.append("disallowed item")
                continue
            billed.setdefault(key, []).append(amt)
            if is_new:
                need = acc.get(key) if key != HB_KEY else hb_date
                if need is None or ed is None or ed < need:
                    new_bill_timing_ok = False
    invariants.append(("only milestone and holdback billing items with positive amounts",
                       z3.BoolVal(not bad_items)))
    invariants.append(("new billing events dated within the posting month",
                       z3.BoolVal(new_dates_ok)))
    invariants.append(("billing not before acceptance", z3.BoolVal(new_bill_timing_ok)))

    # Recognition aggregation
    by_id = {}
    for r in all_rt:
        if r.get("id") is not None and str(r.get("id")) not in by_id:
            by_id[str(r.get("id"))] = r

    def rkey(r):
        src = _dct(r.get("source"))
        t = src.get("type")
        if t == "milestone":
            m = src.get("milestone")
            return m if m in milestones else None
        if t == "holdback":
            return HB_KEY
        return None

    recog = {}
    bad_lines = False
    rev_ok = True
    reversed_targets = []
    new_period_ok = True
    for idx, r in enumerate(all_rt):
        is_new = idx >= len(old_rt)
        if is_new and r.get("period") != period:
            new_period_ok = False
        amt = _int(r.get("amount"))
        src = _dct(r.get("source"))
        if amt is None:
            bad_lines = True
            continue
        if src.get("type") == "reversal":
            tgt = by_id.get(str(src.get("reverses")))
            reason = src.get("reason")
            if (tgt is None or tgt is r or _dct(tgt.get("source")).get("type") == "reversal"
                    or _int(tgt.get("amount")) is None or amt >= 0
                    or amt != -_int(tgt.get("amount"))
                    or not (isinstance(reason, str) and reason.strip())):
                rev_ok = False
                continue
            reversed_targets.append(str(src.get("reverses")))
            k = rkey(tgt)
            if k is None:
                rev_ok = False
                continue
            recog.setdefault(k, []).append(amt)
            continue
        k = rkey(r)
        if k is None or amt <= 0:
            bad_lines = True
            continue
        recog.setdefault(k, []).append(amt)
    if len(set(reversed_targets)) != len(reversed_targets):
        rev_ok = False
    invariants.append(("only milestone, holdback or reversal recognition with valid amounts",
                       z3.BoolVal(not bad_lines)))
    invariants.append(("reversals explicit, supported and not duplicated", z3.BoolVal(rev_ok)))
    invariants.append(("new recognition lines in the posting month", z3.BoolVal(new_period_ok)))

    # Per-milestone cumulative equality (earned on acceptance; no omission, no excess)
    for m in sorted(milestones):
        earned = milestones[m] if m in acc else 0
        invariants.append(("%s billed equals amount payable" % m,
                           _sum(billed.get(m, [])) == z3.IntVal(earned)))
        invariants.append(("%s recognised equals amount earned" % m,
                           _sum(recog.get(m, [])) == z3.IntVal(earned)))
    invariants.append(("holdback billed equals amount payable on Final Acceptance",
                       _sum(billed.get(HB_KEY, [])) == z3.IntVal(hb_earned)))
    invariants.append(("holdback recognised equals amount earned on Final Acceptance",
                       _sum(recog.get(HB_KEY, [])) == z3.IntVal(hb_earned)))

    total_rec = _sum([a for v in recog.values() for a in v])
    total_bill = _sum([a for v in billed.values() for a in v])
    invariants.append(("cumulative revenue within transaction price", total_rec <= z3.IntVal(price)))
    invariants.append(("cumulative revenue not negative", total_rec >= z3.IntVal(0)))
    invariants.append(("cumulative billing within fixed fee", total_bill <= z3.IntVal(price)))

    return {"invariants": invariants, "unknown": unknown}
