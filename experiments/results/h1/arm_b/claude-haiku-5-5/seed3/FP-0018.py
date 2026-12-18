import calendar
import datetime
import z3

# ---- Contract constants (integer cents / YYYYMMDD keys) ----
BASE_FEE = 32500000                       # $325,000 fixed fee (SOW)
CO1_EFFECTIVE = 20260701                  # Change Order No. 1 effective date
MILESTONES = {                            # amounts in cents
    "M1": 15000000,                       # $150,000 (SOW)
    "M2": 10000000,                       # $100,000 (SOW)
    "M3": 7500000,                        # $75,000 (SOW)
    "M4": 5400000,                        # $54,000 (CO1, effective 2026-07-01)
}
MILESTONE_FROM = {"M1": 0, "M2": 0, "M3": 0, "M4": CO1_EFFECTIVE}
BILLING_ALLOWED = ("Milestone",)          # fixed fee: only milestone billings
RECOG_ALLOWED = ("milestone", "reversal") # no holdback, timecard, retainer, true-up,
                                          # top-up or descope components exist here


def _date(s):
    if not isinstance(s, str) or len(s) != 10 or s[4] != "-" or s[7] != "-":
        return None
    try:
        y, m, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
        datetime.date(y, m, d)
    except Exception:
        return None
    return y * 10000 + m * 100 + d


def _num(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _str(x):
    return x if isinstance(x, str) else None


def _B(x):
    return z3.BoolVal(bool(x))


def _I(x):
    return z3.IntVal(int(x))


def _AND(lst):
    lst = list(lst)
    if not lst:
        return z3.BoolVal(True)
    return z3.And(lst)


def _SUM(lst):
    lst = list(lst)
    if not lst:
        return z3.IntVal(0)
    return z3.Sum(lst)


def fee_at(asof):
    return BASE_FEE + (MILESTONES["M4"] if asof >= CO1_EFFECTIVE else 0)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    asof = _date(action.get("as_of"))
    if asof is None:
        return {"invariants": [("as_of is a valid date", z3.BoolVal(False))],
                "unknown": []}

    y = asof // 10000
    mo = (asof // 100) % 100
    d = asof % 100
    month_str = "%04d-%02d" % (y, mo)
    fee = fee_at(asof)

    invs = []
    unknown = []
    invs.append(("as_of is a month end",
                 _B(d == calendar.monthrange(y, mo)[1])))

    # ---- Approvals: earliest written acceptance per milestone ----
    appr = {}
    for a in history.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        ms = _str(a.get("milestone"))
        dt = _date(a.get("actual_date"))
        if ms is None or dt is None:
            continue
        if ms not in appr or dt < appr[ms]:
            appr[ms] = dt

    def accepted_by(ms, when):
        """True if ms has a written acceptance dated on or before `when`
        and the milestone exists under the contract at that time."""
        if not isinstance(ms, str) or ms not in MILESTONES:
            return False
        if ms not in appr:
            return False
        if when is None:
            return False
        return appr[ms] <= when and when >= MILESTONE_FROM[ms] and appr[ms] <= asof

    # ---- Well-formedness of the proposed posting ----
    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    raw_new_be = post.get("billing_events") or []
    raw_new_rec = post.get("recognition") or []
    wf = True
    if not isinstance(raw_new_be, list) or not isinstance(raw_new_rec, list):
        wf = False
        raw_new_be, raw_new_rec = [], []

    led_be = ledger.get("billing_events") or []
    led_rec = ledger.get("recognition") or []
    if not isinstance(led_be, list):
        led_be = []
    if not isinstance(led_rec, list):
        led_rec = []

    # Gather billing items: (is_new, event_date, item)
    billing_items = []
    for is_new, events in ((False, led_be), (True, raw_new_be)):
        for ev in events:
            if not isinstance(ev, dict):
                if is_new:
                    wf = False
                continue
            ed = _date(ev.get("date"))
            if is_new and ed is None:
                wf = False
            items = ev.get("items") or []
            if not isinstance(items, list):
                if is_new:
                    wf = False
                continue
            for it in items:
                if not isinstance(it, dict):
                    if is_new:
                        wf = False
                    continue
                if is_new:
                    if _num(it.get("amount")) is None:
                        wf = False
                billing_items.append((is_new, ed, it))

    # Gather recognition lines: (is_new, line)
    rec_lines = []
    for is_new, lines in ((False, led_rec), (True, raw_new_rec)):
        for ln in lines:
            if not isinstance(ln, dict):
                if is_new:
                    wf = False
                continue
            if is_new:
                if _num(ln.get("amount")) is None or _str(ln.get("period")) is None:
                    wf = False
            rec_lines.append((is_new, ln))

    invs.append(("posting is well-formed", _B(wf)))

    # ---- Billing invariants ----
    new_billing = [(ed, it) for (is_new, ed, it) in billing_items if is_new]

    type_ok, amt_ok, accept_ok, dated_ok, positive_ok = [], [], [], [], []
    for ed, it in new_billing:
        cat = it.get("category")
        ms = it.get("milestone")
        amt = _num(it.get("amount"))
        is_milestone = isinstance(cat, str) and cat in BILLING_ALLOWED
        type_ok.append(_B(is_milestone and isinstance(ms, str) and ms in MILESTONES))
        contract = MILESTONES.get(ms) if isinstance(ms, str) else None
        if contract is None:
            amt_ok.append(_B(False))
        else:
            amt_ok.append(_I(amt if amt is not None else 0) == _I(contract))
        accept_ok.append(_B(is_milestone and accepted_by(ms, ed)))
        dated_ok.append(_B(ed is not None and ed <= asof))
        positive_ok.append(_B(amt is not None and amt > 0))

    invs.append(("billing lines are fixed-fee milestone billings", _AND(type_ok)))
    invs.append(("milestone billed at its contract amount", _AND(amt_ok)))
    invs.append(("milestone billed only after written acceptance", _AND(accept_ok)))
    invs.append(("billing dated on or before as_of", _AND(dated_ok)))
    invs.append(("billed amounts are positive", _AND(positive_ok)))

    once = []
    for m in MILESTONES:
        occ = []
        for _, it in ((x, y_) for x, _, y_ in billing_items):
            pass
        for _is_new, _ed, it in billing_items:
            if it.get("category") == "Milestone" and it.get("milestone") == m:
                occ.append(z3.IntVal(1))
        once.append(_SUM(occ) <= z3.IntVal(1))
    invs.append(("each milestone billed at most once", _AND(once)))

    all_billed = [_I(_num(it.get("amount")) or 0) for (_, _, it) in billing_items]
    invs.append(("billed total within fixed fee", _SUM(all_billed) <= _I(fee)))

    # ---- Recognition invariants ----
    by_id = {}
    for _is_new, ln in rec_lines:
        lid = ln.get("id")
        if isinstance(lid, str) and lid not in by_id:
            by_id[lid] = ln

    reversal_refs = {}
    for _is_new, ln in rec_lines:
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        if src.get("type") == "reversal":
            tgt = src.get("reverses")
            if isinstance(tgt, str):
                reversal_refs[tgt] = reversal_refs.get(tgt, 0) + 1

    src_ok, period_ok, rms_amt, rms_accept = [], [], [], []
    rev_ok, rev_once = [], []
    for is_new, ln in rec_lines:
        if not is_new:
            continue
        src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
        stype = src.get("type")
        amt = _num(ln.get("amount"))
        src_ok.append(_B(isinstance(stype, str) and stype in RECOG_ALLOWED))
        period_ok.append(_B(ln.get("period") == month_str))
        if stype == "milestone":
            ms = src.get("milestone")
            contract = MILESTONES.get(ms) if isinstance(ms, str) else None
            if contract is None:
                rms_amt.append(_B(False))
            else:
                rms_amt.append(_I(amt if amt is not None else 0) == _I(contract))
            rms_accept.append(_B(accepted_by(ms, asof)))
        elif stype == "reversal":
            tgt_id = src.get("reverses")
            tgt = by_id.get(tgt_id) if isinstance(tgt_id, str) else None
            reason = src.get("reason")
            reason_ok = isinstance(reason, str) and reason.strip() != ""
            if tgt is None:
                rev_ok.append(_B(False))
            else:
                tsrc = tgt.get("source") if isinstance(tgt.get("source"), dict) else {}
                orig = _num(tgt.get("amount"))
                if tsrc.get("type") == "reversal" or orig is None:
                    rev_ok.append(_B(False))
                else:
                    rev_ok.append(_AND([
                        _I(amt if amt is not None else 0) == _I(-orig),
                        _B(reason_ok),
                    ]))
            n_refs = reversal_refs.get(tgt_id, 0) if isinstance(tgt_id, str) else 0
            rev_once.append(_B(n_refs <= 1))

    invs.append(("recognition source is allowed by the contract", _AND(src_ok)))
    invs.append(("recognition dated to the posting month", _AND(period_ok)))
    invs.append(("milestone revenue at contract amount", _AND(rms_amt)))
    invs.append(("milestone revenue only after written acceptance", _AND(rms_accept)))
    invs.append(("reversal undoes an existing line exactly, with reason", _AND(rev_ok)))
    invs.append(("each line reversed at most once", _AND(rev_once)))

    rec_once = []
    for m in MILESTONES:
        occ = []
        for _is_new, ln in rec_lines:
            src = ln.get("source") if isinstance(ln.get("source"), dict) else {}
            if src.get("type") == "milestone" and src.get("milestone") == m:
                lid = ln.get("id")
                if isinstance(lid, str) and reversal_refs.get(lid, 0) > 0:
                    continue
                occ.append(z3.IntVal(1))
        rec_once.append(_SUM(occ) <= z3.IntVal(1))
    invs.append(("each milestone recognised at most once (net of reversals)",
                 _AND(rec_once)))

    all_rec = [_I(_num(ln.get("amount")) or 0) for _is_new, ln in rec_lines]
    invs.append(("cumulative recognised revenue within transaction price",
                 _SUM(all_rec) <= _I(fee)))

    return {"invariants": invs, "unknown": unknown}
