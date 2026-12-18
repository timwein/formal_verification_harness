import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---- Contract constants (Statement of Work, T&M, Quorum Peak / City of Easton Falls) ----
TERM_START = datetime.date(2026, 3, 30)
TERM_END = datetime.date(2026, 12, 4)
NTE_CENTS = 89900000  # $899,000; no signed Change Order raising it is recorded
RATES_CENTS = {
    "Senior Consultant": 24000,
    "Developer": 14500,
    "QA Analyst": 13500,
    "Project Coordinator": 10500,
}
ALLOWED_CATEGORIES = {"Timecard"}
ALLOWED_RECOG_TYPES = {"timecard", "reversal"}


def _date(s):
    try:
        if isinstance(s, datetime.date):
            return s
        return datetime.date.fromisoformat(s)
    except Exception:
        return None


def _int(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    return None


def _list(x):
    return x if isinstance(x, list) else []


def _dict(x):
    return x if isinstance(x, dict) else {}


def _month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _period(d):
    return "%04d-%02d" % (d.year, d.month)


def check(history: dict, ledger: dict, action: dict) -> dict:
    history = _dict(history)
    ledger = _dict(ledger)
    action = _dict(action)
    post = _dict(action.get("post"))
    as_of = _date(action.get("as_of"))

    TRUE = z3.BoolVal(True)
    invs = []
    unknown = []

    def add(name, flags):
        conj = [TRUE]
        for f in flags:
            if isinstance(f, z3.BoolRef):
                conj.append(f)
            else:
                conj.append(z3.BoolVal(bool(f)))
        invs.append((name, z3.And(conj)))

    # ---- history indexes ----
    assignments = {}
    for a in _list(history.get("assignments")):
        a = _dict(a)
        assignments[a.get("id")] = a
    timecards = {}
    for t in _list(history.get("timecards")):
        t = _dict(t)
        timecards[t.get("id")] = t

    def role_rate(tc):
        a = assignments.get(tc.get("assignment"))
        if a is None:
            return None
        return RATES_CENTS.get(a.get("role"))

    def tc_days(tc):
        ws = _date(tc.get("week_start"))
        hq = _list(tc.get("hours_q"))
        if ws is None or len(hq) != 7:
            return None
        out = []
        for i, h in enumerate(hq):
            hv = _int(h)
            if hv is None:
                return None
            out.append((ws + datetime.timedelta(days=i), hv))
        return out

    def span(item):
        wf = _date(item.get("work_from"))
        wt = _date(item.get("work_to"))
        if wf is None or wt is None or wf > wt:
            return None
        return wf, wt

    def in_span(days, wf, wt):
        return [(d, h) for d, h in days if wf <= d <= wt]

    ledger_events = [_dict(e) for e in _list(ledger.get("billing_events"))]
    ledger_recs = [_dict(r) for r in _list(ledger.get("recognition"))]
    new_events = [_dict(e) for e in _list(post.get("billing_events"))]
    new_recs = [_dict(r) for r in _list(post.get("recognition"))]

    # ---- prior billing state ----
    prior_cov = collections.Counter()
    prior_billed = 0
    for ev in ledger_events:
        for it in _list(ev.get("items")):
            it = _dict(it)
            if it.get("category") != "Timecard":
                continue
            prior_billed += _int(it.get("amount")) or 0
            tcid = it.get("timecard")
            tc = timecards.get(tcid)
            sp = span(it)
            days = tc_days(tc) if tc is not None else None
            if sp is not None and days is not None:
                for d, h in in_span(days, *sp):
                    if h > 0:
                        prior_cov[(tcid, d)] += 1

    # ---- eligible unbilled-to-date value through as_of ----
    eligible_q = 0
    for tc in timecards.values():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        rate = role_rate(tc)
        days = tc_days(tc)
        if rate is None or days is None or as_of is None:
            continue
        for d, h in days:
            if TERM_START <= d <= TERM_END and d <= as_of:
                eligible_q += h * rate
    eligible_cents = eligible_q // 4
    cap_target = min(NTE_CENTS, eligible_cents)

    # ---- new billing events ----
    ledger_ev_ids = set(e.get("id") for e in ledger_events)
    new_id_counter = collections.Counter(e.get("id") for e in new_events)

    add("as_of_is_month_end", [as_of is not None and _month_end(as_of)])

    ev_date_flags = []
    ev_id_flags = []
    cat_flags = []
    item_flags = []
    overlap_flags = []
    new_cov = set()
    new_billed_amounts = []
    tc_event_total = {}
    tc_event_has = {}

    for ev in new_events:
        ev_date = _date(ev.get("date"))
        ev_date_flags.append(as_of is not None and ev_date == as_of)
        eid = ev.get("id")
        ev_id_flags.append(eid is not None and eid not in ledger_ev_ids and new_id_counter[eid] == 1)
        ev_total = 0
        ev_has = False
        for it in _list(ev.get("items")):
            it = _dict(it)
            cat = it.get("category")
            if cat not in ALLOWED_CATEGORIES:
                cat_flags.append(False)
                continue
            cat_flags.append(True)
            ev_has = True
            tcid = it.get("timecard")
            tc = timecards.get(tcid)
            amt = _int(it.get("amount"))
            rate = _int(it.get("rate"))
            sp = span(it)
            days = tc_days(tc) if tc is not None else None
            hq = _list(it.get("hours_q"))
            hv = [_int(x) for x in hq]
            ok_hq = len(hq) == 7 and all(x is not None and x >= 0 for x in hv)

            flags = []
            flags.append(tc is not None)
            if tc is not None:
                flags.append(tc.get("status") == "Approved")
                flags.append(tc.get("billable") is True)
            rr = role_rate(tc) if tc is not None else None
            flags.append(rr is not None and rate is not None and rate == rr)
            flags.append(sp is not None)
            if sp is not None:
                wf, wt = sp
                flags.append(TERM_START <= wf and wt <= TERM_END)
                flags.append(as_of is not None and wt <= as_of)
                flags.append(ev_date is not None and wt <= ev_date)
            flags.append(ok_hq)
            if ok_hq and days is not None and sp is not None:
                expected = sum(h for d, h in in_span(days, *sp))
                flags.append(sum(hv) == expected)
                if amt is not None and rate is not None:
                    flags.append(z3.IntVal(amt * 4) == z3.IntVal(sum(hv) * rate))
                else:
                    flags.append(False)
                keys = set((tcid, d) for d, h in in_span(days, *sp) if h > 0)
                for k in keys:
                    if prior_cov[k] > 0 or k in new_cov:
                        overlap_flags.append(False)
                new_cov |= keys
            else:
                flags.append(False)
            item_flags.extend(flags)

            a_val = amt if amt is not None else 0
            new_billed_amounts.append(a_val)
            ev_total += a_val
        tc_event_total[eid] = ev_total
        tc_event_has[eid] = ev_has

    cum_billed = z3.IntVal(prior_billed)
    for a_val in new_billed_amounts:
        cum_billed = cum_billed + z3.IntVal(a_val)

    add("billing_event_dated_as_of", ev_date_flags)
    add("billing_event_ids_unique", ev_id_flags)
    add("billing_categories_allowed", cat_flags + [len(new_events) >= 0])
    add("timecard_items_valid", item_flags)
    add("no_double_billing", overlap_flags)
    add("not_to_exceed", [cum_billed <= z3.IntVal(NTE_CENTS)])
    add("all_eligible_hours_billed", [cum_billed >= z3.IntVal(cap_target)])

    # ---- recognition ----
    ledger_rec_ids = set(r.get("id") for r in ledger_recs)
    ledger_rec_by_id = {}
    ledger_recognized_events = set()
    reversed_ledger = collections.Counter()
    prior_rec_total = 0
    for r in ledger_recs:
        ledger_rec_by_id[r.get("id")] = r
        prior_rec_total += _int(r.get("amount")) or 0
        src = _dict(r.get("source"))
        if src.get("type") == "timecard":
            ledger_recognized_events.add(src.get("billing_event"))
        if src.get("type") == "reversal":
            reversed_ledger[src.get("reverses")] += 1

    new_rec_id_counter = collections.Counter(r.get("id") for r in new_recs)
    new_event_map = {e.get("id"): e for e in new_events}
    events_recognized = collections.Counter()
    new_rev_targets = collections.Counter()

    type_flags = []
    id_flags = []
    amt_flags = []
    period_flags = []
    tc_rec_flags = []
    rev_flags = []
    rec_total = z3.IntVal(prior_rec_total)

    for r in new_recs:
        src = _dict(r.get("source"))
        typ = src.get("type")
        rid = r.get("id")
        amt = _int(r.get("amount"))
        type_flags.append(typ in ALLOWED_RECOG_TYPES)
        id_flags.append(rid is not None and rid not in ledger_rec_ids and new_rec_id_counter[rid] == 1)
        amt_flags.append(amt is not None)
        period_flags.append(as_of is not None and r.get("period") == _period(as_of))
        a_val = amt if amt is not None else 0
        rec_total = rec_total + z3.IntVal(a_val)

        if typ == "timecard":
            beid = src.get("billing_event")
            ev = new_event_map.get(beid)
            flags = [
                ev is not None,
                beid not in ledger_recognized_events,
                ev is not None and tc_event_has.get(beid, False),
                amt is not None and amt == tc_event_total.get(beid, None),
                amt is not None and amt > 0,
            ]
            tc_rec_flags.extend(flags)
            events_recognized[beid] += 1
        elif typ == "reversal":
            tgt = src.get("reverses")
            t = ledger_rec_by_id.get(tgt)
            tamt = _int(t.get("amount")) if t is not None else None
            reason = src.get("reason")
            new_rev_targets[tgt] += 1
            rev_flags.extend([
                t is not None,
                reversed_ledger[tgt] == 0,
                new_rev_targets[tgt] == 1,
                amt is not None and tamt is not None and amt == -tamt,
                amt is not None and amt < 0,
                isinstance(reason, str) and len(reason.strip()) > 0,
            ])
        else:
            rev_flags.append(False)

    rec_count_flags = []
    for ev in new_events:
        eid = ev.get("id")
        if tc_event_has.get(eid, False):
            rec_count_flags.append(events_recognized[eid] == 1)

    add("recognition_types_allowed", type_flags)
    add("recognition_ids_unique", id_flags)
    add("recognition_amounts_integer", amt_flags)
    add("recognition_period_is_as_of_month", period_flags)
    add("timecard_recognition_matches_billing", tc_rec_flags)
    add("every_billed_event_recognized_once", rec_count_flags)
    add("reversals_valid", rev_flags)
    add("recognition_not_exceed_billed", [rec_total <= cum_billed])

    return {"invariants": invs, "unknown": unknown}
