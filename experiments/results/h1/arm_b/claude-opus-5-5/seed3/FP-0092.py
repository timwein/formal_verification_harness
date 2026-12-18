import z3
import datetime

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Fixed Fee)
# Meridian Ridge Solutions, LLC  ->  Granite Basin Water District
# Professional Services Automation Rollout
# ---------------------------------------------------------------------------
PROVIDER = "Meridian Ridge Solutions, LLC"
CLIENT = "Granite Basin Water District"
AGREEMENT_DATE = "2026-02-26"
TERM_START = "2026-03-09"
TERM_END = "2026-08-07"

BASE_FIXED_FEE = 50400000          # $504,000
DEPOSIT_AMOUNT = 12600000          # $126,000, invoiced on the Agreement Date
DEPOSIT_INVOICE_MONTH = "2026-02"

CO1_EFFECTIVE = "2026-04-10"       # adds M5 (+$60,000)
CO2_EFFECTIVE = "2026-05-06"       # retimes M2/M3/M5/M4, adds M6 (+$99,000)

# milestone -> (amount in cents, date from which the milestone exists)
MILESTONES = {
    "M1": (11200000, AGREEMENT_DATE),
    "M2": (16800000, AGREEMENT_DATE),
    "M3": (14000000, AGREEMENT_DATE),
    "M4": (8400000, AGREEMENT_DATE),
    "M5": (6000000, CO1_EFFECTIVE),
    "M6": (9900000, CO2_EFFECTIVE),
}

# Target dates (informational; no amounts depend on them)
TARGET_DATES = {
    "M1": [(AGREEMENT_DATE, "2026-03-31")],
    "M2": [(AGREEMENT_DATE, "2026-05-15"), (CO2_EFFECTIVE, "2026-06-01")],
    "M3": [(AGREEMENT_DATE, "2026-06-05"), (CO2_EFFECTIVE, "2026-06-22")],
    "M4": [(AGREEMENT_DATE, "2026-07-09"), (CO2_EFFECTIVE, "2026-07-27")],
    "M5": [(CO1_EFFECTIVE, "2026-06-09"), (CO2_EFFECTIVE, "2026-06-26")],
    "M6": [(CO2_EFFECTIVE, "2026-06-19")],
}

# Fixed-fee steps: (effective date, increment)
FEE_STEPS = [
    (AGREEMENT_DATE, BASE_FIXED_FEE),
    (CO1_EFFECTIVE, 6000000),
    (CO2_EFFECTIVE, 9900000),
]


def _date(s):
    try:
        if not isinstance(s, str):
            return None
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _month_ok(p):
    try:
        if not isinstance(p, str) or len(p) != 7:
            return False
        datetime.date(int(p[0:4]), int(p[5:7]), 1)
        return p[4] == "-"
    except Exception:
        return False


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def _check(history, ledger, action):
    T = z3.BoolVal(True)
    F = z3.BoolVal(False)
    I = z3.IntVal
    invs = []

    history = _dct(history)
    ledger = _dct(ledger)
    action = _dct(action)

    as_of_s = action.get("as_of")
    as_of = _date(as_of_s)
    if as_of is None:
        return {"invariants": [("valid as_of date", F)], "unknown": []}
    as_of_month = as_of_s[:7]

    post = _dct(action.get("post"))
    old_be = [e for e in _lst(ledger.get("billing_events"))]
    new_be = [e for e in _lst(post.get("billing_events"))]
    old_rt = [r for r in _lst(ledger.get("recognition"))]
    new_rt = [r for r in _lst(post.get("recognition"))]

    invs.append(("well-formed records",
                 z3.BoolVal(all(isinstance(e, dict) for e in old_be + new_be + old_rt + new_rt))))
    old_be = [e for e in old_be if isinstance(e, dict)]
    new_be = [e for e in new_be if isinstance(e, dict)]
    old_rt = [r for r in old_rt if isinstance(r, dict)]
    new_rt = [r for r in new_rt if isinstance(r, dict)]
    all_be = old_be + new_be
    all_rt = old_rt + new_rt

    # fee in effect at as_of
    fee = 0
    for d, inc in FEE_STEPS:
        if _date(d) <= as_of:
            fee += inc

    # ---------------- approvals (customer written acceptance) -------------
    approved = {}  # m -> (date, index)
    for idx, a in enumerate(_lst(history.get("approvals"))):
        if not isinstance(a, dict):
            continue
        m = a.get("milestone")
        d = _date(a.get("actual_date"))
        if m not in MILESTONES or d is None:
            continue
        if d > as_of or d < _date(MILESTONES[m][1]):
            continue
        if m not in approved or (d, idx) < approved[m]:
            approved[m] = (d, idx)

    # deposit credit in order of acceptance
    credit = {}
    remaining = DEPOSIT_AMOUNT
    for m, _ in sorted(approved.items(), key=lambda kv: kv[1]):
        c = min(MILESTONES[m][0], remaining)
        credit[m] = c
        remaining -= c

    # ---------------- unique ids -----------------------------------------
    ids = [e.get("id") for e in all_be] + [r.get("id") for r in all_rt]
    invs.append(("unique posting ids",
                 z3.BoolVal(len(ids) == len(set(map(repr, ids))) and
                            all(isinstance(i, str) and i for i in ids))))

    # ---------------- billing --------------------------------------------
    allowed = []
    date_rules = []
    new_dates = []
    event_credit = []
    item_amounts = []
    bill_counts = {m: [] for m in MILESTONES}
    dep_pos_items = []
    total_billed_terms = []

    for ev_i, e in enumerate(all_be):
        is_new = ev_i >= len(old_be)
        ed = _date(e.get("date"))
        items = e.get("items")
        if not isinstance(items, list):
            allowed.append(F)
            items = []
        if is_new:
            new_dates.append(z3.BoolVal(ed is not None and ed <= as_of and
                                        e.get("date", "")[:7] == as_of_month))
        mil_sum = []
        neg_dep = []
        expected = 0
        has_mil_or_credit = False
        for it in items:
            if not isinstance(it, dict):
                allowed.append(F)
                continue
            cat = it.get("category")
            amt = _int(it.get("amount"))
            if amt is None:
                allowed.append(F)
                continue
            total_billed_terms.append(I(amt))
            if cat == "Milestone" and it.get("milestone") in MILESTONES:
                m = it["milestone"]
                full = MILESTONES[m][0]
                allowed.append(T)
                has_mil_or_credit = True
                mil_sum.append(I(amt))
                bill_counts[m].append(1)
                if m in approved:
                    c = credit[m]
                    expected += full - c
                    item_amounts.append(z3.Or(I(amt) == I(full), I(amt) == I(full) - I(c)))
                    date_rules.append(z3.BoolVal(ed is not None and ed >= approved[m][0]))
                else:
                    # billed before written acceptance
                    date_rules.append(F)
            elif cat == "Miscellaneous Adjustment" and it.get("component") == "deposit":
                allowed.append(T)
                if amt > 0:
                    dep_pos_items.append(amt)
                    date_rules.append(z3.BoolVal(
                        ed is not None and ed >= _date(AGREEMENT_DATE) and
                        e.get("date", "")[:7] == DEPOSIT_INVOICE_MONTH))
                else:
                    has_mil_or_credit = True
                    neg_dep.append(I(amt))
            else:
                allowed.append(F)
        if has_mil_or_credit:
            lhs = z3.Sum(mil_sum + neg_dep + [I(0)])
            event_credit.append(lhs == I(expected))

    invs.append(("only milestone and deposit billing items allowed", z3.And(allowed + [T])))
    invs.append(("new billing events dated in the posting month", z3.And(new_dates + [T])))
    invs.append(("billing timing (milestone after acceptance, deposit on agreement date)",
                 z3.And(date_rules + [T])))
    invs.append(("milestone item amount is fee or fee net of deposit credit",
                 z3.And(item_amounts + [T])))
    invs.append(("deposit credited against milestone invoices in acceptance order",
                 z3.And(event_credit + [T])))

    dep_required = as_of >= datetime.date(2026, 2, 28)
    n_dep = I(len(dep_pos_items))
    invs.append(("deposit invoiced exactly once",
                 (n_dep == I(1)) if dep_required else (n_dep <= I(1))))
    invs.append(("deposit amount",
                 z3.And([I(a) == I(DEPOSIT_AMOUNT) for a in dep_pos_items] + [T])))

    bc = []
    for m in MILESTONES:
        cnt = z3.Sum([I(x) for x in bill_counts[m]] + [I(0)])
        bc.append(cnt == I(1 if m in approved else 0))
    invs.append(("each accepted milestone billed exactly once, none before acceptance",
                 z3.And(bc)))
    invs.append(("cumulative billing within fixed fee",
                 z3.Sum(total_billed_terms + [I(0)]) <= I(fee)))

    # ---------------- recognition ----------------------------------------
    by_id = {}
    rt_rules = []
    new_period = []
    type_ok = []
    rev_rules = []
    reversed_count = {}
    amt_of = {}
    line_ok_amt = []

    for i, r in enumerate(all_rt):
        rid = r.get("id")
        amt = _int(r.get("amount"))
        per = r.get("period")
        src = _dct(r.get("source"))
        st = src.get("type")
        if amt is None or not _month_ok(per):
            line_ok_amt.append(F)
            amt = 0 if amt is None else amt
            per = per if isinstance(per, str) else ""
        if i >= len(old_rt):
            new_period.append(z3.BoolVal(per == as_of_month))
        amt_of[i] = amt
        if st == "milestone" and src.get("milestone") in MILESTONES:
            m = src["milestone"]
            type_ok.append(T)
            rt_rules.append(I(amt) == I(MILESTONES[m][0]))
            if m in approved:
                rt_rules.append(z3.BoolVal(per >= approved[m][0].isoformat()[:7]))
            else:
                rt_rules.append(F)
        elif st == "reversal":
            type_ok.append(T)
            tgt = src.get("reverses")
            reason = src.get("reason")
            j = by_id.get(repr(tgt))
            if j is None:
                rev_rules.append(F)
            else:
                tr = all_rt[j]
                tsrc = _dct(tr.get("source"))
                tper = tr.get("period") if isinstance(tr.get("period"), str) else ""
                reversed_count[j] = reversed_count.get(j, 0) + 1
                rev_rules.append(z3.And(
                    I(amt) == -I(amt_of[j]),
                    z3.BoolVal(tsrc.get("type") != "reversal"),
                    z3.BoolVal(per >= tper),
                    z3.BoolVal(isinstance(reason, str) and reason.strip() != "")))
        else:
            type_ok.append(F)
        if repr(rid) not in by_id:
            by_id[repr(rid)] = i

    invs.append(("recognition amounts and periods well-formed", z3.And(line_ok_amt + [T])))
    invs.append(("new recognition in the posting month", z3.And(new_period + [T])))
    invs.append(("only milestone revenue or reversals (deposit not earned)",
                 z3.And(type_ok + [T])))
    invs.append(("milestone revenue at full amount, on or after acceptance",
                 z3.And(rt_rules + [T])))
    invs.append(("reversals match an earlier line",
                 z3.And(rev_rules + [z3.BoolVal(all(c <= 1 for c in reversed_count.values()))])))

    net_rules = []
    for m, (full, _) in MILESTONES.items():
        terms = []
        for i, r in enumerate(all_rt):
            src = _dct(r.get("source"))
            if src.get("type") == "milestone" and src.get("milestone") == m:
                terms.append(I(amt_of[i]))
                for k, r2 in enumerate(all_rt):
                    s2 = _dct(r2.get("source"))
                    if s2.get("type") == "reversal" and by_id.get(repr(s2.get("reverses"))) == i:
                        terms.append(I(amt_of[k]))
        net = z3.Sum(terms + [I(0)])
        net_rules.append(net == I(full if m in approved else 0))
    invs.append(("net revenue per milestone equals accepted amount (no omission/duplicate)",
                 z3.And(net_rules)))

    total_rev = z3.Sum([I(amt_of[i]) for i in range(len(all_rt))] + [I(0)])
    invs.append(("cumulative revenue within fixed fee",
                 z3.And(total_rev <= I(fee), total_rev >= I(0))))

    return {"invariants": invs, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well-formed input", z3.BoolVal(False))], "unknown": []}
