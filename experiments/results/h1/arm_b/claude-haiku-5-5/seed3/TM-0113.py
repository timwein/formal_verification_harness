import z3
import datetime
import calendar
import math
import itertools
import collections
import functools

# ---------------------------------------------------------------------------
# Contract constants: Statement of Work (Time and Materials), with
# Change Order No. 1 (effective 2026-03-13) and Change Order No. 2 (effective 2026-05-20).
# ---------------------------------------------------------------------------
TERM_START = datetime.date(2026, 2, 9)
TERM_END = datetime.date(2026, 6, 4)
NTE_CENTS = 35600000                      # $356,000 not-to-exceed, hourly fees
VOL_THRESHOLD_HOURS = 1370
VOL_THRESHOLD_Q = VOL_THRESHOLD_HOURS * 4  # quarter-hours
VOL_DISCOUNT_PCT = 5
CO1_EFFECTIVE = datetime.date(2026, 3, 13)
CO2_EFFECTIVE = datetime.date(2026, 5, 20)
CENTS_PER_QUARTER_HOUR_PER_RATE_DOLLAR = 25  # hours_q * rate_dollars * 100 / 4

ALLOWED_ITEM_CATEGORIES = {"Timecard"}
ALLOWED_RECOGNITION_TYPES = {"timecard", "reversal"}


def rate_for(role, d):
    """Contract hourly rate (whole dollars) for a role on a work date.

    CO1 says its Senior Consultant rate prevails over any later Change Order
    unless that Change Order expressly overrides it; CO2 does not, so the
    Senior Consultant rate stays at $225 after CO2.
    """
    if role == "Engagement Manager":
        return 315
    if role == "Senior Consultant":
        return 225 if d >= CO1_EFFECTIVE else 210
    if role == "Consultant":
        return 185 if d >= CO1_EFFECTIVE else 180
    if role == "Business Analyst":
        if d >= CO2_EFFECTIVE:
            return 145
        if d >= CO1_EFFECTIVE:
            return 135
        return 130
    if role == "Project Coordinator":
        return 120
    return None


def disc_rate(rate):
    """Rate less 5%, rounded down to a whole dollar."""
    return (rate * (100 - VOL_DISCOUNT_PCT)) // 100


def _d(s):
    if isinstance(s, str):
        try:
            return datetime.date.fromisoformat(s)
        except ValueError:
            return None
    return None


def _i(x):
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    return None


def _h7(x):
    if isinstance(x, (list, tuple)) and len(x) == 7 and all(_i(v) is not None for v in x):
        return [int(v) for v in x]
    return None


def _dl(x):
    if isinstance(x, list):
        return [e for e in x if isinstance(e, dict)]
    return []


def _nondict_count(x):
    if isinstance(x, list):
        return sum(1 for e in x if not isinstance(e, dict))
    return 0


def _allb(lst):
    return z3.And(lst) if lst else z3.BoolVal(True)


def _sumz(vals):
    return z3.Sum([z3.IntVal(v) for v in vals]) if vals else z3.IntVal(0)


def _check(history, ledger, action):
    history = history if isinstance(history, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    action = action if isinstance(action, dict) else {}

    as_of = _d(action.get("as_of"))
    if as_of is None:
        return {"invariants": [("as_of_is_valid_date", z3.BoolVal(False))], "unknown": []}

    month_end_ok = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    as_of_month = "%04d-%02d" % (as_of.year, as_of.month)

    post = action.get("post") if isinstance(action.get("post"), dict) else {}
    p_be_raw = post.get("billing_events")
    p_rec_raw = post.get("recognition")
    l_be_raw = ledger.get("billing_events")
    l_rec_raw = ledger.get("recognition")

    structure_bad = (_nondict_count(p_be_raw) + _nondict_count(p_rec_raw)
                     + _nondict_count(l_be_raw) + _nondict_count(l_rec_raw)) > 0
    p_be = _dl(p_be_raw)
    p_rec = _dl(p_rec_raw)
    l_be = _dl(l_be_raw)
    l_rec = _dl(l_rec_raw)

    # --- history lookups -------------------------------------------------
    roles = {}
    for a in _dl(history.get("assignments")):
        roles[a.get("id")] = a.get("role")
    tcs = {}
    for t in _dl(history.get("timecards")):
        tcs[t.get("id")] = t

    # --- ledger: what is already invoiced ---------------------------------
    invoiced = collections.defaultdict(int)
    ledger_billed = []
    for be in l_be:
        for it in _dl(be.get("items")):
            amt = _i(it.get("amount"))
            if amt is not None:
                ledger_billed.append(amt)
            if it.get("category") == "Timecard":
                hq = _h7(it.get("hours_q"))
                tcid = it.get("timecard")
                if hq is not None:
                    for i in range(7):
                        invoiced[(tcid, i)] += hq[i]

    # --- expected invoice for this month end -------------------------------
    units = []
    for tcid, tc in tcs.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        role = roles.get(tc.get("assignment"))
        ws = _d(tc.get("week_start"))
        hq = _h7(tc.get("hours_q"))
        if role is None or ws is None or hq is None:
            continue
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > TERM_END or d > as_of:
                continue
            rem = hq[i] - invoiced.get((tcid, i), 0)
            if rem > 0:
                units.append((d, str(tcid), i, tcid, rem, role))
    units.sort(key=lambda u: (u[0], u[1], u[2]))

    cum_q = sum(v for k, v in invoiced.items()) if False else 0
    # total hours invoiced so far (quarter-hours) from ledger timecard items
    cum_q = 0
    for be in l_be:
        for it in _dl(be.get("items")):
            if it.get("category") == "Timecard":
                hq = _h7(it.get("hours_q"))
                if hq is not None:
                    cum_q += sum(hq)

    fees_cum = sum(ledger_billed)
    exp_q = collections.defaultdict(int)
    exp_amt = 0
    stop = False
    for (d, _s, i, tcid, rem, role) in units:
        r = rate_for(role, d)
        if r is None:
            continue
        for _ in range(rem):
            eff = disc_rate(r) if cum_q >= VOL_THRESHOLD_Q else r
            cost = eff * CENTS_PER_QUARTER_HOUR_PER_RATE_DOLLAR
            if fees_cum + cost > NTE_CENTS:
                stop = True
                break
            fees_cum += cost
            exp_amt += cost
            cum_q += 1
            exp_q[(tcid, i)] += 1
        if stop:
            break

    # --- posted billing events ---------------------------------------------
    bad_kind = False
    item_ok, amt_ok, rate_ok = [], [], []
    posted_q = collections.defaultdict(int)
    posted_tc = []
    posted_all = []
    date_ok = []
    new_be_ids = []
    for be in p_be:
        new_be_ids.append(be.get("id"))
        date_ok.append(_d(be.get("date")) == as_of and month_end_ok)
        for it in _dl(be.get("items")):
            amt = _i(it.get("amount"))
            if amt is not None:
                posted_all.append(amt)
            cat = it.get("category")
            if cat not in ALLOWED_ITEM_CATEGORIES:
                bad_kind = True
                continue
            tcid = it.get("timecard")
            tc = tcs.get(tcid)
            hq = _h7(it.get("hours_q"))
            rate = _i(it.get("rate"))
            wf = _d(it.get("work_from"))
            wt = _d(it.get("work_to"))
            if hq is not None:
                for i in range(7):
                    if hq[i] != 0:
                        posted_q[(tcid, i)] += hq[i]
            if amt is not None:
                posted_tc.append(amt)

            ok = (tc is not None and tc.get("status") == "Approved"
                  and tc.get("billable") is True and hq is not None
                  and rate is not None and amt is not None
                  and wf is not None and wt is not None and wf <= wt)
            role = roles.get(tc.get("assignment")) if tc else None
            ws = _d(tc.get("week_start")) if tc else None
            tchq = _h7(tc.get("hours_q")) if tc else None
            if ok and (role is None or ws is None or tchq is None):
                ok = False
            rok = True
            aok = True
            if ok:
                total_h = 0
                for i in range(7):
                    d = ws + datetime.timedelta(days=i)
                    inr = wf <= d <= wt
                    if not inr and hq[i] != 0:
                        ok = False
                    if hq[i] < 0 or hq[i] > tchq[i]:
                        ok = False
                    if hq[i] > 0:
                        total_h += hq[i]
                        std = rate_for(role, d)
                        if std is None or rate not in (std, disc_rate(std)):
                            rok = False
                if amt != total_h * rate * CENTS_PER_QUARTER_HOUR_PER_RATE_DOLLAR:
                    aok = False
            else:
                rok = False
                aok = False
            item_ok.append(ok)
            rate_ok.append(rok)
            amt_ok.append(aok)

    # --- recognition -------------------------------------------------------
    ev_total = {}
    ev_month = {}
    for be in l_be + p_be:
        total = 0
        for it in _dl(be.get("items")):
            if it.get("category") == "Timecard":
                a = _i(it.get("amount"))
                if a is not None:
                    total += a
        bid = be.get("id")
        ev_total[bid] = total
        bd = _d(be.get("date"))
        ev_month[bid] = ("%04d-%02d" % (bd.year, bd.month)) if bd else None

    rec_amt = {}
    rec_type = {}
    tc_rec_count = collections.Counter()
    reversed_set = set()
    rec_vals = []
    for r in l_rec:
        rid = r.get("id")
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        a = _i(r.get("amount"))
        rec_amt[rid] = a
        rec_type[rid] = t
        if a is not None:
            rec_vals.append(a)
        if t == "timecard":
            tc_rec_count[src.get("billing_event")] += 1
        if t == "reversal":
            rev = src.get("reverses") or r.get("reverses")
            reversed_set.add(rev)

    seen_ids = set(rec_amt.keys())
    rec_ok = []
    new_tc_count = collections.Counter()
    for r in p_rec:
        rid = r.get("id")
        src = r.get("source") if isinstance(r.get("source"), dict) else {}
        t = src.get("type")
        a = _i(r.get("amount"))
        per = r.get("period")
        ok = a is not None and rid is not None and rid not in seen_ids
        if t == "timecard":
            be = src.get("billing_event")
            ok = (ok and be in ev_total and a == ev_total[be]
                  and ev_month.get(be) is not None and per == ev_month[be]
                  and tc_rec_count[be] == 0 and new_tc_count[be] == 0)
            if ok:
                new_tc_count[be] += 1
        elif t == "reversal":
            rev = src.get("reverses") or r.get("reverses")
            orig = rec_amt.get(rev)
            reason = src.get("reason")
            ok = (ok and orig is not None and rec_type.get(rev) != "reversal"
                  and rev not in reversed_set and a == -orig and a < 0
                  and per == as_of_month and isinstance(reason, str)
                  and reason.strip() != "")
            if ok:
                reversed_set.add(rev)
        else:
            ok = False
        rec_ok.append(ok)
        if a is not None:
            rec_vals.append(a)
        seen_ids.add(rid)
        rec_amt[rid] = a
        rec_type[rid] = t

    each_new_once = all(new_tc_count[b] == 1 for b in new_be_ids)
    ledger_ids = set(e.get("id") for e in l_be)
    new_ids_unique = (len(set(new_be_ids)) == len(new_be_ids)
                      and not any(b in ledger_ids for b in new_be_ids))

    billed_all = ledger_billed + posted_all
    billed_terms = [z3.IntVal(v) for v in billed_all]
    billed_sum = z3.Sum(billed_terms) if billed_terms else z3.IntVal(0)
    rec_sum = _sumz(rec_vals)

    keys = sorted(set(posted_q.keys()) | set(exp_q.keys()), key=lambda k: (str(k[0]), k[1]))
    hours_eq = [z3.IntVal(posted_q.get(k, 0)) == z3.IntVal(exp_q.get(k, 0)) for k in keys]

    inv = [
        ("well_formed_entries", z3.BoolVal(not structure_bad)),
        ("billing_items_are_timecards_only", z3.BoolVal(not bad_kind)),
        ("timecard_items_reference_approved_billable_work_in_term",
         _allb([z3.BoolVal(x) for x in item_ok])),
        ("timecard_item_amount_is_hours_times_rate",
         _allb([z3.BoolVal(x) for x in amt_ok])),
        ("timecard_item_rate_is_contract_rate_for_work_date",
         _allb([z3.BoolVal(x) for x in rate_ok])),
        ("billed_hours_equal_eligible_unbilled_hours", _allb(hours_eq)),
        ("billed_fees_equal_contract_fees_for_eligible_hours",
         _sumz(posted_tc) == z3.IntVal(exp_amt)),
        ("total_billing_within_not_to_exceed",
         billed_sum <= z3.IntVal(NTE_CENTS)),
        ("invoice_dated_on_action_month_end",
         _allb([z3.BoolVal(x) for x in date_ok])),
        ("invoice_ids_new_and_unique", z3.BoolVal(new_ids_unique)),
        ("recognition_lines_valid", _allb([z3.BoolVal(x) for x in rec_ok])),
        ("each_new_invoice_recognized_once_in_full", z3.BoolVal(each_new_once)),
        ("recognized_revenue_not_above_billed", rec_sum <= billed_sum),
    ]
    return {"invariants": inv, "unknown": []}


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        return _check(history, ledger, action)
    except Exception:
        return {"invariants": [("well_formed_input", z3.BoolVal(False))], "unknown": []}
