import datetime
import calendar
import z3

# ---- Contract figures (integer cents) ----
CO1_EFFECTIVE = "2026-04-27"
TERM_START = "2025-11-24"
TERM_END = "2026-08-04"
BASE_FEE = 31600000            # $316,000 original fixed fee
CO1_FEE_INCREASE = 7300000     # $73,000 added by Change Order No. 1
HOLDBACK_PERCENT = 15          # holdback = 15% of total fixed fee
SC_MILESTONE = "M6"            # milestone subject to substantial-completion clause

MILESTONE_AMOUNT = {
    "M1": 5350000,
    "M2": 3200000,
    "M3": 4300000,
    "M4": 4300000,
    "M5": 3200000,
    "M6": 6510000,
    "M7": 6205000,             # added by Change Order No. 1
}
MILESTONE_AVAILABLE_FROM = {
    "M1": "0000-01-01",
    "M2": "0000-01-01",
    "M3": "0000-01-01",
    "M4": "0000-01-01",
    "M5": "0000-01-01",
    "M6": "0000-01-01",
    "M7": CO1_EFFECTIVE,
}

ALLOWED_BILLING_CATEGORIES = {"Milestone", "Miscellaneous Adjustment"}
ALLOWED_ADJUSTMENT_COMPONENTS = {"holdback_release"}
ALLOWED_RECOG_SOURCES = {"milestone", "holdback", "reversal"}


def fee_at(d):
    return BASE_FEE + (CO1_FEE_INCREASE if d >= CO1_EFFECTIVE else 0)


def holdback_at(d):
    return fee_at(d) * HOLDBACK_PERCENT // 100


# ---- helpers ----
def _dict(x):
    return x if isinstance(x, dict) else {}


def _lst(x):
    if x is None:
        return [], True
    if isinstance(x, list) and all(isinstance(e, dict) for e in x):
        return x, True
    if isinstance(x, list):
        return [e for e in x if isinstance(e, dict)], False
    return [], False


def _str(x):
    return x if isinstance(x, str) else ""


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _int(x):
    return x if _is_int(x) else 0


def _valid_date(s):
    if not isinstance(s, str) or len(s) != 10 or s[4] != "-" or s[7] != "-":
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _period_bounds(p):
    if not isinstance(p, str) or len(p) != 7 or p[4] != "-":
        return None
    if not (p[:4].isdigit() and p[5:].isdigit()):
        return None
    y = int(p[:4])
    m = int(p[5:])
    if y < 1 or not 1 <= m <= 12:
        return None
    last = calendar.monthrange(y, m)[1]
    return "%04d-%02d-01" % (y, m), "%04d-%02d-%02d" % (y, m, last)


def _B(x):
    return z3.BoolVal(bool(x)) if isinstance(x, bool) else x


def _AND(xs):
    xs = [_B(x) for x in xs]
    return z3.And(xs) if xs else z3.BoolVal(True)


def _zsum(exprs):
    total = z3.IntVal(0)
    for e in exprs:
        total = total + e
    return total


def _src(line):
    return _dict(line.get("source"))


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))

    raw_as_of = action.get("as_of")
    as_of_ok = _valid_date(raw_as_of)
    as_of = raw_as_of if as_of_ok else "0000-01-01"
    as_of_month = as_of[:7]

    approvals, ok_a = _lst(history.get("approvals"))
    claims, ok_c = _lst(history.get("claims"))
    determinations, ok_d = _lst(history.get("determinations"))
    lb, ok_lb = _lst(ledger.get("billing_events"))
    pb, ok_pb = _lst(post.get("billing_events"))
    lr, ok_lr = _lst(ledger.get("recognition"))
    pr, ok_pr = _lst(post.get("recognition"))
    structural_ok = (as_of_ok and ok_a and ok_c and ok_d and ok_lb and ok_pb
                     and ok_lr and ok_pr and isinstance(action.get("post", {}), (dict, type(None))))

    bev = lb + pb
    rec = lr + pr
    post_bill_items = []
    for ev in pb:
        items, ok = _lst(ev.get("items"))
        structural_ok = structural_ok and ok
        post_bill_items.extend((ev, it) for it in items)
    bill_items = []
    for ev in bev:
        items, ok = _lst(ev.get("items"))
        structural_ok = structural_ok and ok
        bill_items.extend((ev, it) for it in items)

    # ---- acceptance logic ----
    def accept_date(m, cutoff):
        if not isinstance(m, str) or m not in MILESTONE_AVAILABLE_FROM:
            return None
        if not _valid_date(cutoff):
            return None
        avail = MILESTONE_AVAILABLE_FROM[m]
        cands = []
        for a in approvals:
            d = a.get("actual_date")
            if a.get("milestone") == m and _valid_date(d) and avail <= d <= cutoff:
                cands.append(d)
        if m == SC_MILESTONE:
            for c in claims:
                if c.get("milestone") != m or not _valid_date(c.get("claimed_date")):
                    continue
                j = c.get("judgment")
                for dt in determinations:
                    dd = dt.get("date")
                    if (dt.get("judgment") == j and dt.get("granted") is True
                            and _valid_date(dd) and c["claimed_date"] <= dd <= cutoff
                            and dd >= avail):
                        cands.append(dd)
        return min(cands) if cands else None

    def final_ok(d):
        if not _valid_date(d):
            return False
        return all(accept_date(m, d) is not None
                   for m in MILESTONE_AMOUNT
                   if MILESTONE_AVAILABLE_FROM[m] <= d)

    def pending_m6(cutoff):
        for c in claims:
            if c.get("milestone") != SC_MILESTONE or not _valid_date(c.get("claimed_date")):
                continue
            if c["claimed_date"] > cutoff:
                continue
            j = c.get("judgment")
            decided = any(dt.get("judgment") == j and _valid_date(dt.get("date"))
                          and dt["date"] <= cutoff for dt in determinations)
            if not decided:
                return True
        return False

    inv = []

    # ---- well-formedness ----
    dates_ok = all(_valid_date(ev.get("date")) and ev["date"] <= as_of for ev in bev)
    ids_bev = [ev.get("id") for ev in bev]
    ids_rec = [ln.get("id") for ln in rec]
    ids_unique = (all(isinstance(i, str) for i in ids_bev + ids_rec)
                  and len(set(ids_bev)) == len(ids_bev)
                  and len(set(ids_rec)) == len(ids_rec))
    inv.append(("well_formed_records",
                _B(structural_ok and ids_unique and dates_ok)))

    # ---- billing ----
    cat_ok = []
    ms_checks = []
    hb_items = []
    for ev, it in bill_items:
        cat = it.get("category")
        if cat == "Milestone":
            cat_ok.append(True)
            m = it.get("milestone")
            amt = it.get("amount")
            d = _str(ev.get("date"))
            if (isinstance(m, str) and m in MILESTONE_AMOUNT and _is_int(amt)
                    and accept_date(m, d) is not None):
                ms_checks.append(z3.IntVal(amt) == z3.IntVal(MILESTONE_AMOUNT[m]))
            else:
                ms_checks.append(False)
        elif cat == "Miscellaneous Adjustment" and it.get("component") in ALLOWED_ADJUSTMENT_COMPONENTS:
            cat_ok.append(True)
            hb_items.append((ev, it))
        else:
            cat_ok.append(False)
    inv.append(("billing_categories_permitted", _AND(cat_ok)))
    inv.append(("milestone_billing_matches_contract_and_acceptance", _AND(ms_checks)))

    # milestone billing not repeated beyond its amount
    for m, amt_m in MILESTONE_AMOUNT.items():
        items_m = [it for _, it in bill_items
                   if it.get("category") == "Milestone" and it.get("milestone") == m]
        total_m = _zsum([z3.IntVal(_int(it.get("amount"))) for it in items_m])
        inv.append(("milestone_billed_not_beyond_amount_%s" % m,
                    total_m <= z3.IntVal(amt_m)))

    # holdback billing: once, at final acceptance, at holdback amount
    hb_checks = []
    for ev, it in hb_items:
        d = _str(ev.get("date"))
        amt = it.get("amount")
        if _is_int(amt) and _valid_date(d) and final_ok(d):
            hb_checks.append(z3.IntVal(amt) == z3.IntVal(holdback_at(d)))
        else:
            hb_checks.append(False)
    hb_total = _zsum([z3.IntVal(_int(it.get("amount"))) for _, it in hb_items])
    inv.append(("holdback_billed_once_at_final_acceptance",
                _AND([len(hb_items) <= 1, _AND(hb_checks),
                      hb_total <= z3.IntVal(holdback_at(as_of))])))

    all_bill_amounts = [z3.IntVal(_int(it.get("amount"))) for _, it in bill_items]
    inv.append(("billing_amounts_positive",
                _AND([z3.IntVal(_int(it.get("amount"))) > 0 for _, it in bill_items])))
    inv.append(("billing_within_fee_in_effect",
                _zsum(all_bill_amounts) <= z3.IntVal(fee_at(as_of))))
    inv.append(("billing_dates_not_after_as_of", _B(dates_ok)))

    # ---- recognition ----
    id_map = {}
    for ln in rec:
        if isinstance(ln.get("id"), str) and ln["id"] not in id_map:
            id_map[ln["id"]] = ln

    def target_of(ln):
        rid = _src(ln).get("reverses")
        return id_map.get(rid) if isinstance(rid, str) else None

    src_ok = []
    period_ok = []
    for ln in rec:
        st = _src(ln).get("type")
        src_ok.append(st in ALLOWED_RECOG_SOURCES)
        b = _period_bounds(ln.get("period"))
        period_ok.append(b is not None and ln.get("period") <= as_of_month
                         and _is_int(ln.get("amount")))
    inv.append(("recognition_sources_permitted", _AND(src_ok)))
    inv.append(("recognition_periods_valid_and_not_future", _AND(period_ok)))

    # milestone recognition lines
    ms_rec_checks = []
    for ln in rec:
        src = _src(ln)
        if src.get("type") != "milestone":
            continue
        m = src.get("milestone")
        pb_ = _period_bounds(ln.get("period"))
        amt = ln.get("amount")
        if (isinstance(m, str) and m in MILESTONE_AMOUNT and pb_ is not None
                and _is_int(amt)):
            cutoff = min(pb_[1], as_of)
            ok = accept_date(m, cutoff) is not None
            ms_rec_checks.append(_AND([z3.IntVal(amt) == z3.IntVal(MILESTONE_AMOUNT[m]), ok]))
        else:
            ms_rec_checks.append(False)
    inv.append(("milestone_recognition_exact_and_after_acceptance", _AND(ms_rec_checks)))

    for m, amt_m in MILESTONE_AMOUNT.items():
        pos = [ln for ln in rec if _src(ln).get("type") == "milestone"
               and _src(ln).get("milestone") == m]
        rev = [ln for ln in rec if _src(ln).get("type") == "reversal"
               and target_of(ln) is not None
               and _src(target_of(ln)).get("type") == "milestone"
               and _src(target_of(ln)).get("milestone") == m]
        net = _zsum([z3.IntVal(_int(ln.get("amount"))) for ln in pos + rev])
        inv.append(("milestone_recognized_net_not_beyond_amount_%s" % m,
                    _AND([net <= z3.IntVal(amt_m), net >= 0])))

    # holdback recognition
    hb_rec_checks = []
    for ln in rec:
        if _src(ln).get("type") != "holdback":
            continue
        pb_ = _period_bounds(ln.get("period"))
        amt = ln.get("amount")
        if pb_ is not None and _is_int(amt):
            cutoff = min(pb_[1], as_of)
            hb_rec_checks.append(_AND([
                z3.IntVal(amt) == z3.IntVal(holdback_at(cutoff)),
                _B(final_ok(cutoff))]))
        else:
            hb_rec_checks.append(False)
    hb_rev = [ln for ln in rec if _src(ln).get("type") == "reversal"
              and target_of(ln) is not None
              and _src(target_of(ln)).get("type") == "holdback"]
    hb_net = _zsum([z3.IntVal(_int(ln.get("amount")))
                    for ln in rec if _src(ln).get("type") == "holdback"] +
                   [z3.IntVal(_int(ln.get("amount"))) for ln in hb_rev])
    inv.append(("holdback_recognized_at_final_acceptance_once",
                _AND([_AND(hb_rec_checks),
                      _AND([hb_net <= z3.IntVal(holdback_at(as_of)), hb_net >= 0])])))

    # reversals
    rev_checks = []
    rev_counts = {}
    for ln in rec:
        if _src(ln).get("type") == "reversal":
            rid = _src(ln).get("reverses")
            if isinstance(rid, str):
                rev_counts[rid] = rev_counts.get(rid, 0) + 1
    for ln in rec:
        if _src(ln).get("type") != "reversal":
            continue
        tgt = target_of(ln)
        reason = _src(ln).get("reason")
        amt = ln.get("amount")
        if (tgt is None or _src(tgt).get("type") == "reversal" or not _is_int(amt)
                or not _is_int(tgt.get("amount"))
                or not (isinstance(reason, str) and reason.strip())
                or rev_counts.get(tgt.get("id"), 0) > 1):
            rev_checks.append(False)
        else:
            rev_checks.append(z3.IntVal(amt) == z3.IntVal(-tgt["amount"]))
    inv.append(("reversals_exact_explicit_and_single", _AND(rev_checks)))

    nonrev_ok = []
    for ln in rec:
        amt = _int(ln.get("amount"))
        if _src(ln).get("type") == "reversal":
            nonrev_ok.append(z3.IntVal(amt) < 0)
        else:
            nonrev_ok.append(z3.IntVal(amt) > 0)
    inv.append(("recognition_amount_signs", _AND(nonrev_ok)))

    rec_total = _zsum([z3.IntVal(_int(ln.get("amount"))) for ln in rec])
    inv.append(("recognition_within_transaction_price",
                _AND([rec_total <= z3.IntVal(fee_at(as_of)), rec_total >= 0])))

    # ---- unknowns: judgments not recorded ----
    unknown = []
    touches_m6 = (any(it.get("milestone") == SC_MILESTONE for _, it in post_bill_items)
                  or any(_src(ln).get("milestone") == SC_MILESTONE for ln in pr)
                  or any(_src(ln).get("type") == "holdback" for ln in pr)
                  or any(it.get("component") == "holdback_release" for _, it in post_bill_items))
    if touches_m6 and accept_date(SC_MILESTONE, as_of) is None and pending_m6(as_of):
        unknown.append("Milestone M6 substantial completion claimed but not yet determined by Client")

    ledger_has_hb = (any(it.get("component") == "holdback_release" for _, it in bill_items
                         if it.get("category") == "Miscellaneous Adjustment" and
                         (_str(_dict(_ev_of(bill_items, it)).get("date")) < CO1_EFFECTIVE)) or
                     any(_src(ln).get("type") == "holdback" for ln in lr))
    post_has_hb = (any(it.get("component") == "holdback_release" for _, it in post_bill_items)
                   or any(_src(ln).get("type") == "holdback" for ln in pr))
    if ledger_has_hb and post_has_hb and as_of >= CO1_EFFECTIVE:
        unknown.append("Holdback already posted before Change Order No. 1 raised it; "
                       "treatment of the top-up is not recorded")

    return {"invariants": inv, "unknown": unknown}


def _ev_of(bill_items, it):
    for ev, x in bill_items:
        if x is it:
            return ev
    return {}
