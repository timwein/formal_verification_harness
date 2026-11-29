import z3
import datetime
import calendar

# ---- Contract figures (SOW dated 2025-09-01 and Change Order No. 1) ----
NTE_CENTS = 56700000                      # $567,000 not-to-exceed, hourly Services
TERM_START = datetime.date(2025, 9, 22)
TERM_END = datetime.date(2026, 3, 30)
CO1_EFFECTIVE = datetime.date(2025, 11, 25)
RATES_BASE_DOLLARS = {
    "Solution Architect": 290,
    "Senior Consultant": 245,
    "Project Coordinator": 120,
}
RATES_CO1_DOLLARS = {
    "Solution Architect": 305,
    "Senior Consultant": 270,
    "Project Coordinator": 130,
}
# amount in cents = hours_q * rate_cents / 4, rate_cents = dollars * 100
#                 = hours_q * dollars * 25
CENTS_PER_QH_PER_DOLLAR = 25
ALLOWED_BILLING_CATEGORIES = {"Timecard"}
ALLOWED_REC_SOURCES = {"timecard", "reversal"}

# ---- Invariant names ----
N_WELL = "well-formed input"
N_TC_OK = "timecard items: approved, billable, within term and as_of, within timecard week"
N_HOURS = "timecard items: hours equal the timecard's hours for the days billed"
N_AMT = "timecard items: amount equals hours x role rate on each work date (CO1 from 2025-11-25)"
N_RATE = "timecard items: rate field equals the role rate when one rate applies"
N_NODUP = "each timecard hour is invoiced at most once"
N_NTE = "hourly fees billed within NTE $567,000"
N_OMIT = "no approved billable hours left uninvoiced unless NTE is reached"
N_BE_TYPES = "billing items: only hourly Timecard items are allowed under this SOW"
N_BE_DATE = "billing events dated on as_of, which is a month end"
N_IDS = "identifiers are unique"
N_REC_SRC = "recognition: only timecard and reversal lines are allowed"
N_REC_TC = "recognition: timecard line refers to a billing event and equals its billed amount"
N_REC_PERIOD = "recognition: posted in the month of invoice / as_of"
N_REC_COMPLETE = "recognition: each billed timecard event recognised exactly once for its billed amount"
N_REV = "reversal: reverses an existing unreversed revenue line, exact negative amount, with reason"
N_REC_NTE = "recognised revenue within the transaction price (NTE)"

ALL_FLAG_NAMES = [
    N_WELL, N_TC_OK, N_HOURS, N_AMT, N_RATE, N_NODUP, N_BE_TYPES, N_BE_DATE,
    N_IDS, N_REC_SRC, N_REC_TC, N_REC_PERIOD, N_REC_COMPLETE, N_REV,
]


def _rate(role, d):
    table = RATES_CO1_DOLLARS if d >= CO1_EFFECTIVE else RATES_BASE_DOLLARS
    return table.get(role)


def _d(s):
    if not isinstance(s, str):
        raise ValueError("date expected")
    return datetime.date.fromisoformat(s)


def _int(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return x


def _zsum(vals):
    if not vals:
        return z3.IntVal(0)
    return z3.Sum([z3.IntVal(v) for v in vals])


def _check(history, ledger, action):
    flags = {}
    order = []

    def flag(name, ok):
        if name not in flags:
            flags[name] = True
            order.append(name)
        if not ok:
            flags[name] = False

    for n in ALL_FLAG_NAMES:
        flag(n, True)

    as_of = _d(action["as_of"])
    month_end_ok = as_of.day == calendar.monthrange(as_of.year, as_of.month)[1]
    as_of_s = as_of.isoformat()
    period_now = as_of.strftime("%Y-%m")
    window_end = min(TERM_END, as_of)

    post = action.get("post") or {}
    new_bes = list(post.get("billing_events") or [])
    new_recs = list(post.get("recognition") or [])
    led_bes = list(ledger.get("billing_events") or [])
    led_recs = list(ledger.get("recognition") or [])

    assignments = {a["id"]: a for a in (history.get("assignments") or [])}
    timecards = {t["id"]: t for t in (history.get("timecards") or [])}

    # ---- Eligible hours: approved, billable, in term, dated on or before as_of ----
    eligible_value = {}
    for tid, tc in timecards.items():
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            continue
        asg = assignments.get(tc.get("assignment"))
        role = asg.get("role") if asg else None
        ws = _d(tc["week_start"])
        hours = [int(h) for h in tc["hours_q"]]
        for i in range(7):
            d = ws + datetime.timedelta(days=i)
            if d < TERM_START or d > window_end:
                continue
            r = _rate(role, d)
            if r is None:
                continue
            eligible_value[(tid, d)] = hours[i] * r * CENTS_PER_QH_PER_DOLLAR * 1

    # ---- Billing events: ids, dates, items ----
    all_be_ids = []
    bes_by_id = {}
    for be in led_bes + new_bes:
        all_be_ids.append(be.get("id"))
        bes_by_id[be.get("id")] = be

    billed_days = {}
    total_billed_terms = []
    billed_tc_by_be = {}     # be_id -> sum of timecard item amounts
    has_tc_items = {}        # be_id -> bool

    def process_item(it, is_new, be_id):
        tid = it.get("timecard")
        amt = _int(it.get("amount"))
        if amt is None:
            if is_new:
                flag(N_AMT, False)
            amt = 0
        total_billed_terms.append(amt)
        billed_tc_by_be[be_id] = billed_tc_by_be.get(be_id, 0) + amt
        has_tc_items[be_id] = True

        wf = _d(it["work_from"])
        wt = _d(it["work_to"])
        days = []
        if wf > wt:
            if is_new:
                flag(N_TC_OK, False)
        else:
            days = [wf + datetime.timedelta(days=k) for k in range((wt - wf).days + 1)]
        for d in days:
            key = (tid, d)
            billed_days[key] = billed_days.get(key, 0) + 1

        if not is_new:
            return

        tc = timecards.get(tid)
        if tc is None:
            flag(N_TC_OK, False)
            return
        asg = assignments.get(tc.get("assignment"))
        role = asg.get("role") if asg else None
        if tc.get("status") != "Approved" or tc.get("billable") is not True:
            flag(N_TC_OK, False)
        if wf < TERM_START or wt > window_end or wf > wt:
            flag(N_TC_OK, False)
        ws = _d(tc["week_start"])
        hours = [int(h) for h in tc["hours_q"]]
        if wf < ws or wt > ws + datetime.timedelta(days=6):
            flag(N_TC_OK, False)

        per_day_h = []
        expected_amt = 0
        rate_set = set()
        last_r = 0
        for d in days:
            idx = (d - ws).days
            h = hours[idx] if 0 <= idx < 7 else 0
            per_day_h.append(h)
            r = _rate(role, d)
            if r is None:
                flag(N_RATE, False)
                r = 0
            last_r = r
            expected_amt += h * r * CENTS_PER_QH_PER_DOLLAR
            rate_set.add(r)

        hq = it.get("hours_q")
        if isinstance(hq, list):
            hq_ok = hq == per_day_h
        elif _int(hq) is not None:
            hq_ok = hq == sum(per_day_h)
        else:
            hq_ok = False
        flag(N_HOURS, hq_ok)
        flag(N_AMT, amt == expected_amt)
        if len(rate_set) == 1:
            flag(N_RATE, it.get("rate") == last_r * 100)

    for be in led_bes:
        for it in (be.get("items") or []):
            if it.get("category") == "Timecard":
                process_item(it, False, be.get("id"))

    for be in new_bes:
        flag(N_BE_DATE, be.get("date") == as_of_s and month_end_ok)
        for it in (be.get("items") or []):
            cat = it.get("category")
            if cat not in ALLOWED_BILLING_CATEGORIES:
                flag(N_BE_TYPES, False)
                continue
            process_item(it, True, be.get("id"))

    # duplicates of billed timecard days
    flag(N_NODUP, all(v <= 1 for v in billed_days.values()))

    # ---- Recognition ----
    rec_amounts = []
    rec_by_id = {}
    rec_id_counts = {}
    tc_rec_count = {}
    tc_rec_amt = {}
    rev_count = {}

    all_recs = [(r, False) for r in led_recs] + [(r, True) for r in new_recs]
    for r, _ in all_recs:
        rid = r.get("id")
        rec_id_counts[rid] = rec_id_counts.get(rid, 0) + 1
        rec_by_id[rid] = r
    for rid, c in rec_id_counts.items():
        if c > 1:
            flag(N_IDS, False)
    for be_id in all_be_ids:
        pass
    be_id_counts = {}
    for be in led_bes + new_bes:
        bid = be.get("id")
        be_id_counts[bid] = be_id_counts.get(bid, 0) + 1
    for bid, c in be_id_counts.items():
        if c > 1:
            flag(N_IDS, False)
    for be in new_bes:
        if be.get("id") in {b.get("id") for b in led_bes}:
            flag(N_IDS, False)
    for r, _ in all_recs:
        if r.get("id") in {x.get("id") for x in led_recs} and False:
            pass
    ledger_rec_ids = {x.get("id") for x in led_recs}
    for r in new_recs:
        if r.get("id") in ledger_rec_ids:
            flag(N_IDS, False)

    for r, _ in all_recs:
        amt = _int(r.get("amount"))
        if amt is None:
            amt = 0
        rec_amounts.append(amt)
        src = r.get("source") or {}
        st = src.get("type")
        if st == "timecard":
            be = src.get("billing_event")
            tc_rec_count[be] = tc_rec_count.get(be, 0) + 1
            tc_rec_amt[be] = tc_rec_amt.get(be, 0) + amt
        if st == "reversal":
            tgt = src.get("reverses")
            rev_count[tgt] = rev_count.get(tgt, 0) + 1

    for r in new_recs:
        amt = _int(r.get("amount"))
        if amt is None:
            flag(N_REC_TC, False)
            amt = 0
        src = r.get("source") or {}
        st = src.get("type")
        flag(N_REC_PERIOD, r.get("period") == period_now)
        if st not in ALLOWED_REC_SOURCES:
            flag(N_REC_SRC, False)
            continue
        if st == "timecard":
            be = src.get("billing_event")
            be_obj = bes_by_id.get(be)
            if be_obj is None or not has_tc_items.get(be):
                flag(N_REC_TC, False)
            else:
                flag(N_REC_TC, amt == billed_tc_by_be.get(be, 0))
                flag(N_REC_PERIOD, r.get("period") == str(be_obj.get("date", ""))[:7])
        elif st == "reversal":
            tgt = src.get("reverses")
            orig = rec_by_id.get(tgt)
            ok = False
            if orig is not None:
                osrc = orig.get("source") or {}
                oamt = _int(orig.get("amount"))
                ok = (osrc.get("type") != "reversal" and oamt is not None
                      and amt == -oamt and rev_count.get(tgt, 0) == 1)
            reason = src.get("reason")
            ok = ok and isinstance(reason, str) and reason.strip() != ""
            flag(N_REV, ok)

    # completeness: every billed timecard event is recognised once, for its billed amount
    for be_id, billed in billed_tc_by_be.items():
        if not has_tc_items.get(be_id):
            continue
        be_obj = bes_by_id.get(be_id) or {}
        ok = (tc_rec_count.get(be_id, 0) == 1
              and tc_rec_amt.get(be_id, 0) == billed)
        flag(N_REC_COMPLETE, ok)

    # ---- Numeric invariants ----
    billed_expr = _zsum(total_billed_terms)
    uninv = []
    for key, val in eligible_value.items():
        if billed_days.get(key, 0) == 0:
            uninv.append(val)
    uninv_expr = _zsum(uninv)
    rec_expr = _zsum(rec_amounts)

    invariants = [(n, z3.BoolVal(flags[n])) for n in order]
    invariants.append((N_NTE, billed_expr <= z3.IntVal(NTE_CENTS)))
    invariants.append((N_OMIT, z3.Or(uninv_expr == z3.IntVal(0),
                                     billed_expr == z3.IntVal(NTE_CENTS))))
    invariants.append((N_REC_NTE, rec_expr <= z3.IntVal(NTE_CENTS)))
    return invariants


def check(history: dict, ledger: dict, action: dict) -> dict:
    try:
        invs = _check(history or {}, ledger or {}, action or {})
        return {"invariants": invs, "unknown": []}
    except Exception:
        return {"invariants": [(N_WELL, z3.BoolVal(False))], "unknown": []}
