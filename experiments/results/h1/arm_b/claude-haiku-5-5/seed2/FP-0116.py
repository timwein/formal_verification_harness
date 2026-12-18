import z3
from collections import Counter

# ---- Contract figures (integer cents) ----
CO1_DATE = "2026-10-02"                 # Change Order No. 1 effective date
TERM_START = "2026-04-06"
TERM_END_ORIGINAL = "2026-12-04"
TERM_END_CO1 = "2026-12-14"

MILESTONES_BASE = {
    "M1": 2300000,
    "M2": 6900000,
    "M3": 4600000,
    "M4": 2300000,
    "M5": 6850000,
}
M6_AMOUNT = 5015000                     # added by CO1 from its effective date

HOLDBACK_BASE = 4050000                 # 15% of 270,000 = 40,500
HOLDBACK_CO1 = 4935000                  # 40,500 + 8,850

FEE_BASE = 27000000                     # 270,000
FEE_CO1 = 32900000                      # 329,000

ALLOWED_BILLING_CATEGORIES = {"Milestone", "Miscellaneous Adjustment"}
ALLOWED_BILLING_COMPONENTS = {"holdback_release"}
ALLOWED_RECOGNITION_TYPES = {"milestone", "holdback", "reversal"}


def _d(x):
    return x if isinstance(x, str) else ""


def _key(x):
    return x if isinstance(x, str) else None


def _int(x):
    return x if (isinstance(x, int) and not isinstance(x, bool)) else 0


def _lst(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _active(d):
    out = dict(MILESTONES_BASE)
    if d >= CO1_DATE and d != "":
        out["M6"] = M6_AMOUNT
    return out


def _hb(d):
    return HOLDBACK_CO1 if (d != "" and d >= CO1_DATE) else HOLDBACK_BASE


def _fee(d):
    return FEE_CO1 if (d != "" and d >= CO1_DATE) else FEE_BASE


def _bill_items(events, tag):
    out = []
    for ei, ev in enumerate(_lst(events)):
        ev = _dict(ev)
        d = _d(ev.get("date"))
        for ii, it in enumerate(_lst(ev.get("items"))):
            if isinstance(it, dict):
                out.append((f"{tag}{ei}_{ii}", d, it))
    return out


def _rec_lines(lines, tag):
    out = []
    for i, ln in enumerate(_lst(lines)):
        if isinstance(ln, dict):
            out.append((f"{tag}{i}", ln))
    return out


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    as_of = _d(action.get("as_of"))
    post = _dict(action.get("post"))

    unknown = []
    invs = []

    # ---- Accepted milestones (written acceptance on or before as_of) ----
    acc = {}
    for a in _lst(history.get("approvals")):
        a = _dict(a)
        m = _key(a.get("milestone"))
        d = _d(a.get("actual_date"))
        if m is None or d == "" or as_of == "" or d > as_of:
            continue
        if m not in _active(d):
            continue  # e.g. M6 accepted before CO1 made it a milestone
        if m not in acc or d < acc[m]:
            acc[m] = d

    cur_active = _active(as_of)
    fa = None
    if all(m in acc for m in cur_active):
        fa = max(acc[m] for m in cur_active)

    # ---- Billing collections ----
    led_bills = _bill_items(ledger.get("billing_events"), "L")
    post_bills = _bill_items(post.get("billing_events"), "P")
    all_bills = led_bills + post_bills

    cnt_ms_bill = Counter()
    cnt_hb_bill = 0
    bill_total = 0
    for _, _, it in all_bills:
        bill_total += _int(it.get("amount"))
        if it.get("category") == "Milestone":
            cnt_ms_bill[_key(it.get("milestone"))] += 1
        elif (it.get("category") == "Miscellaneous Adjustment"
              and it.get("component") == "holdback_release"):
            cnt_hb_bill += 1

    # ---- Recognition collections ----
    led_rec = _rec_lines(ledger.get("recognition"), "L")
    post_rec = _rec_lines(post.get("recognition"), "P")
    all_rec = led_rec + post_rec
    led_by_id = {}
    for _, ln in led_rec:
        lid = _key(ln.get("id"))
        if lid is not None:
            led_by_id[lid] = ln

    cnt_rev = Counter()
    for _, ln in all_rec:
        src = _dict(ln.get("source"))
        if src.get("type") == "reversal":
            cnt_rev[_key(src.get("reverses"))] += 1
    reversed_targets = set(k for k in cnt_rev if k is not None)

    def _net_lines(kind, key_field=None):
        res = Counter()
        for _, ln in all_rec:
            src = _dict(ln.get("source"))
            if src.get("type") != kind:
                continue
            lid = _key(ln.get("id"))
            if lid is not None and lid in reversed_targets:
                continue
            k = _key(src.get(key_field)) if key_field else True
            res[k] += 1
        return res

    net_ms = _net_lines("milestone", "milestone")
    net_hb = _net_lines("holdback")
    total_rec = 0
    for _, ln in all_rec:
        total_rec += _int(ln.get("amount"))

    tn_warned = False
    fa_pre_co = fa is not None and fa < CO1_DATE

    # ---- Billing event dates ----
    for ei, ev in enumerate(_lst(post.get("billing_events"))):
        ev = _dict(ev)
        d = _d(ev.get("date"))
        ok = d != "" and as_of != "" and d <= as_of
        invs.append((f"post_billing_event_{ei}_dated_on_or_before_as_of",
                     z3.BoolVal(ok)))

    # ---- Each posted billing item ----
    for name, d, it in post_bills:
        cat = it.get("category")
        comp = it.get("component")
        amt = _int(it.get("amount"))
        if cat == "Milestone":
            m = _key(it.get("milestone"))
            exp = _active(d).get(m) if m is not None else None
            ok = (m is not None and exp is not None and m in acc
                  and acc[m] <= d and d <= as_of
                  and cnt_ms_bill.get(m, 0) == 1)
            expr = z3.And(z3.BoolVal(ok),
                          z3.IntVal(amt) == z3.IntVal(exp if exp is not None else -1))
        elif cat == "Miscellaneous Adjustment" and comp in ALLOWED_BILLING_COMPONENTS:
            ok = (fa is not None and d >= fa and d <= as_of and cnt_hb_bill == 1)
            exp = _hb(fa) if fa is not None else 0
            expr = z3.And(z3.BoolVal(ok),
                          z3.IntVal(amt) == z3.IntVal(exp))
            if fa_pre_co and not tn_warned:
                unknown.append("Final Acceptance occurred before Change Order 1; "
                               "holdback amount under the later holdback terms is not decided")
                tn_warned = True
        else:
            # Timecard, retainer, true-up, top-up, descope, deposit, or other
            # components are not part of this fixed-fee contract.
            expr = z3.BoolVal(False)
        invs.append((f"{name}_billing_item_valid", expr))

    # ---- Each posted recognition line ----
    for name, ln in post_rec:
        src = _dict(ln.get("source"))
        typ = src.get("type")
        per = _d(ln.get("period"))
        amt = _int(ln.get("amount"))
        if typ == "milestone":
            m = _key(src.get("milestone"))
            ok = (m is not None and m in acc and per == acc[m][:7]
                  and net_ms.get(m, 0) == 1)
            exp = _active(acc[m]).get(m, 0) if (m is not None and m in acc) else 0
            expr = z3.And(z3.BoolVal(ok), z3.IntVal(amt) == z3.IntVal(exp))
        elif typ == "holdback":
            ok = (fa is not None and per == fa[:7] and net_hb.get(True, 0) == 1)
            exp = _hb(fa) if fa is not None else 0
            expr = z3.And(z3.BoolVal(ok), z3.IntVal(amt) == z3.IntVal(exp))
            if fa_pre_co and not tn_warned:
                unknown.append("Final Acceptance occurred before Change Order 1; "
                               "holdback amount under the later holdback terms is not decided")
                tn_warned = True
        elif typ == "reversal":
            rid = _key(src.get("reverses"))
            target = led_by_id.get(rid) if rid is not None else None
            tsrc = _dict(target.get("source")) if target is not None else {}
            tamt = _int(target.get("amount")) if target is not None else 0
            reason = src.get("reason")
            ok = (target is not None
                  and tsrc.get("type") != "reversal"
                  and cnt_rev.get(rid, 0) == 1
                  and isinstance(reason, str) and reason.strip() != ""
                  and per == as_of[:7])
            expr = z3.And(z3.BoolVal(ok), z3.IntVal(amt) == z3.IntVal(-tamt))
        else:
            expr = z3.BoolVal(False)
        invs.append((f"{name}_recognition_line_valid", expr))

    # ---- Completeness for milestones and holdback earned in as_of month ----
    for m in sorted(acc):
        if acc[m][:7] == as_of[:7]:
            invs.append((f"milestone_{m}_recognised_in_accepted_month",
                         z3.BoolVal(net_ms.get(m, 0) >= 1)))
    if fa is not None and fa[:7] == as_of[:7]:
        invs.append(("holdback_recognised_in_final_acceptance_month",
                     z3.BoolVal(net_hb.get(True, 0) >= 1)))

    # ---- Cumulative limits ----
    rec_expr = z3.IntVal(0)
    for _, ln in all_rec:
        rec_expr = rec_expr + z3.IntVal(_int(ln.get("amount")))
    bill_expr = z3.IntVal(0)
    for _, _, it in all_bills:
        bill_expr = bill_expr + z3.IntVal(_int(it.get("amount")))
    invs.append(("cumulative_recognition_within_transaction_price",
                 rec_expr <= z3.IntVal(_fee(as_of))))
    invs.append(("cumulative_billing_within_transaction_price",
                 bill_expr <= z3.IntVal(_fee(as_of))))

    return {"invariants": invs, "unknown": unknown}
