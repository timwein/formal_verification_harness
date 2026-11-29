import datetime
import z3

# ---- Contract figures (SOW: Legacy Data Remediation) ----
TERM_START = datetime.date(2025, 10, 20)
TERM_END = datetime.date(2026, 4, 28)
RATE_CENTS = {"Engagement Manager": 31500, "Consultant": 19000}
NTE_CENTS = 266000 * 100
BILLABLE_STATUS = "Approved"
ITEM_CATEGORIES_ALLOWED = {"Timecard"}
RECOG_SOURCES_ALLOWED = {"timecard", "reversal"}


def _d(s):
    try:
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _i(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _lst(x):
    return x if isinstance(x, list) else []


def _dicts(x):
    return [e for e in _lst(x) if isinstance(e, dict)]


def _month(d):
    return "%04d-%02d" % (d.year, d.month)


def _is_last_day(d):
    return (d + datetime.timedelta(days=1)).month != d.month


def _zsum(vals):
    s = z3.IntVal(0)
    for v in vals:
        s = s + z3.IntVal(v)
    return s


def _b(x):
    if isinstance(x, bool):
        return z3.BoolVal(x)
    return x


def _check(history, ledger, action):
    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("valid_as_of_date", z3.BoolVal(False))], "unknown": []}

    post = action.get("post") or {}
    new_events = _dicts(post.get("billing_events"))
    new_recog = _dicts(post.get("recognition"))
    old_events = _dicts(ledger.get("billing_events"))
    old_recog = _dicts(ledger.get("recognition"))
    all_events = old_events + new_events
    all_recog = old_recog + new_recog

    timecards = {t.get("id"): t for t in _dicts(history.get("timecards"))}
    assignments = {a.get("id"): a for a in _dicts(history.get("assignments"))}

    checks = {k: [] for k in [
        "billing_event_dated_at_month_end", "billing_event_id_unique",
        "billing_items_allowed", "timecard_exists_and_approved_billable",
        "timecard_rate_is_role_rate", "timecard_work_within_term_and_to_date",
        "timecard_hours_match_timecard", "timecard_amount_exact",
        "no_hours_billed_twice", "fees_within_not_to_exceed",
        "recognition_id_unique", "recognition_period_is_action_month",
        "recognition_source_allowed", "timecard_recognition_matches_invoice",
        "timecard_recognition_once", "every_new_invoice_recognised",
        "reversal_valid", "recognition_not_above_billing",
    ]}
    inv = []

    # ---- Billing events ----
    for ev in new_events:
        checks["billing_event_dated_at_month_end"].append(
            _b(_d(ev.get("date")) == as_of and _is_last_day(as_of)))
        eid = ev.get("id")
        checks["billing_event_id_unique"].append(
            _b(sum(1 for e in all_events if e.get("id") == eid) == 1))

        for it in _dicts(ev.get("items")):
            cat = it.get("category")
            checks["billing_items_allowed"].append(
                _b(cat in ITEM_CATEGORIES_ALLOWED))
            if cat != "Timecard":
                continue
            tid = it.get("timecard")
            t = timecards.get(tid)
            rate_item = _i(it.get("rate"))
            amt = _i(it.get("amount"))
            hrs = [_i(h) for h in _lst(it.get("hours_q"))]
            ok_hrs_shape = len(hrs) == 7 and all(h is not None and h >= 0 for h in hrs)

            if t is None:
                checks["timecard_exists_and_approved_billable"].append(z3.BoolVal(False))
                checks["timecard_rate_is_role_rate"].append(z3.BoolVal(False))
                checks["timecard_work_within_term_and_to_date"].append(z3.BoolVal(False))
                checks["timecard_hours_match_timecard"].append(z3.BoolVal(False))
                checks["timecard_amount_exact"].append(z3.BoolVal(False))
                continue

            a = assignments.get(t.get("assignment"))
            role_rate = RATE_CENTS.get(a.get("role")) if a else None
            checks["timecard_exists_and_approved_billable"].append(
                _b(t.get("status") == BILLABLE_STATUS and t.get("billable") is True))
            checks["timecard_rate_is_role_rate"].append(
                _b(role_rate is not None and rate_item == role_rate))

            week = _d(t.get("week_start"))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            if week is None or wf is None or wt is None:
                checks["timecard_work_within_term_and_to_date"].append(z3.BoolVal(False))
                checks["timecard_hours_match_timecard"].append(z3.BoolVal(False))
                checks["timecard_amount_exact"].append(z3.BoolVal(False))
                continue

            checks["timecard_work_within_term_and_to_date"].append(_b(
                wf <= wt and wf >= week and wt <= week + datetime.timedelta(days=6)
                and wf >= TERM_START and wt <= TERM_END and wt <= as_of))

            thours = [_i(h) or 0 for h in _lst(t.get("hours_q"))]
            while len(thours) < 7:
                thours.append(0)
            expected = []
            for i in range(7):
                d = week + datetime.timedelta(days=i)
                billable_day = (wf <= d <= wt) and (TERM_START <= d <= TERM_END) and d <= as_of
                expected.append(thours[i] if billable_day else 0)
            match = ok_hrs_shape and all(hrs[i] == expected[i] for i in range(7))
            checks["timecard_hours_match_timecard"].append(_b(match))

            if ok_hrs_shape and rate_item is not None and amt is not None:
                total_q = sum(hrs)
                checks["timecard_amount_exact"].append(
                    z3.IntVal(amt) * 4 == z3.IntVal(total_q) * z3.IntVal(rate_item))
            else:
                checks["timecard_amount_exact"].append(z3.BoolVal(False))

    # ---- Hours billed at most once per timecard day, across ledger and posting ----
    day_count = {}
    for ev in all_events:
        for it in _dicts(ev.get("items")):
            if it.get("category") != "Timecard":
                continue
            tid = str(it.get("timecard"))
            for i, h in enumerate(_lst(it.get("hours_q"))):
                hv = _i(h)
                if hv is not None and hv > 0:
                    day_count[(tid, i)] = day_count.get((tid, i), 0) + 1
    checks["no_hours_billed_twice"].append(
        z3.BoolVal(all(v <= 1 for v in day_count.values())))

    # ---- Not-to-exceed (fees for hourly services) ----
    timecard_amounts = []
    for ev in all_events:
        for it in _dicts(ev.get("items")):
            if it.get("category") == "Timecard":
                timecard_amounts.append(_i(it.get("amount")) or 0)
    inv.append(("fees_within_not_to_exceed",
                _zsum(timecard_amounts) <= z3.IntVal(NTE_CENTS)))

    # ---- Recognition lines ----
    period_expected = _month(as_of)
    rec_ids = [r.get("id") for r in all_recog]
    for r in new_recog:
        rid = r.get("id")
        checks["recognition_id_unique"].append(
            _b(rec_ids.count(rid) == 1))
        checks["recognition_period_is_action_month"].append(
            _b(r.get("period") == period_expected))
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        stype = src.get("type")
        checks["recognition_source_allowed"].append(
            _b(stype in RECOG_SOURCES_ALLOWED))
        ramt = _i(r.get("amount"))

        if stype == "timecard":
            be_id = src.get("billing_event")
            be = next((e for e in all_events if e.get("id") == be_id), None)
            if be is None or ramt is None:
                checks["timecard_recognition_matches_invoice"].append(z3.BoolVal(False))
            else:
                be_amt = _zsum([_i(it.get("amount")) or 0
                                for it in _dicts(be.get("items"))
                                if it.get("category") == "Timecard"])
                be_date = _d(be.get("date"))
                month_ok = be_date is not None and _month(be_date) == r.get("period")
                checks["timecard_recognition_matches_invoice"].append(
                    z3.And(z3.BoolVal(month_ok), z3.IntVal(ramt) == be_amt))
            count = sum(1 for x in all_recog
                        if isinstance(x.get("source"), dict)
                        and x["source"].get("type") == "timecard"
                        and x["source"].get("billing_event") == be_id)
            checks["timecard_recognition_once"].append(_b(count == 1))

        elif stype == "reversal":
            target_id = src.get("reverses")
            target = next((x for x in all_recog
                           if x.get("id") == target_id and x is not r), None)
            reason = src.get("reason")
            ok = target is not None and isinstance(reason, str) and reason.strip() != ""
            if ok:
                tsrc = target.get("source") if isinstance(target.get("source"), dict) else {}
                tamt = _i(target.get("amount"))
                ok = tsrc.get("type") != "reversal" and tamt is not None and ramt is not None
                if ok:
                    rev_count = sum(1 for x in all_recog
                                    if isinstance(x.get("source"), dict)
                                    and x["source"].get("type") == "reversal"
                                    and x["source"].get("reverses") == target_id)
                    ok = rev_count == 1
                    amt_ok = z3.IntVal(ramt) == -z3.IntVal(tamt)
                else:
                    amt_ok = z3.BoolVal(False)
            else:
                amt_ok = z3.BoolVal(False)
            checks["reversal_valid"].append(z3.And(_b(ok), amt_ok))

    # Every new invoice must be recognised as revenue in the same posting
    for ev in new_events:
        eid = ev.get("id")
        has = any(isinstance(x.get("source"), dict)
                  and x["source"].get("type") == "timecard"
                  and x["source"].get("billing_event") == eid
                  for x in all_recog)
        checks["every_new_invoice_recognised"].append(_b(has))

    # Recognised revenue cannot exceed billed amounts (fees earned when invoiced)
    rec_amounts = [_i(r.get("amount")) or 0 for r in all_recog]
    bill_amounts = []
    for ev in all_events:
        for it in _dicts(ev.get("items")):
            bill_amounts.append(_i(it.get("amount")) or 0)
    inv.append(("recognition_not_above_billing",
                _zsum(rec_amounts) <= _zsum(bill_amounts)))

    for name, conds in checks.items():
        if name == "recognition_not_above_billing":
            continue
        if conds:
            inv.append((name, z3.And(conds)))
        else:
            inv.append((name, z3.BoolVal(True)))

    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history or {}, ledger or {}, action or {})
    except Exception:
        return {"invariants": [("well_formed_posting", z3.BoolVal(False))],
                "unknown": []}
