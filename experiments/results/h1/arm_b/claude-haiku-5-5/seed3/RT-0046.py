import calendar
import datetime

import z3

# ---- Contract figures (integer cents, quarter-hours) -----------------------
TERM_START = datetime.date(2026, 1, 1)
TERM_END = datetime.date(2027, 12, 31)

# Month indices: 0 = 2026-01 ... 23 = 2027-12
TERM_LAST_IDX = 23

FEE_2026_INITIAL = 2560000          # $25,600.00 per month, Jan-Sep 2026
CO1_IDX = 9                         # 2026-10: Change Order No. 1 effective
FEE_CO1 = 1920000                   # $19,200.00 per month from 2026-10-01
ANNUAL_PCT_NUM = 103                # 3% compounding on each anniversary
ANNUAL_PCT_DEN = 100
ESC_IDX = 12                        # 2027-01: first anniversary (Term start + 1 year)
_DOLLARS_2027 = (19200 * ANNUAL_PCT_NUM + ANNUAL_PCT_DEN // 2) // ANNUAL_PCT_DEN  # 19776
FEE_2027 = _DOLLARS_2027 * 100      # $19,776.00 per month in 2027

INCL_EARLY_Q = 640                  # 160 hours, in quarter-hours
INCL_CO1_Q = 480                    # 120 hours from 2026-10 (Change Order No. 1)
CAP_EARLY_Q = 160                   # 40 hours carry-forward balance cap
CAP_CO2_Q = 240                     # 60 hours from 2027-11 (Change Order No. 2)
CAP_CO2_IDX = 22                    # 2027-11
TRUEUP_RATE = 17500                 # $175.00 per hour, in cents
QUARTER_COUNT = 8

ALLOWED_BILL_COMPONENTS = ("retainer_fee", "true_up")
ALLOWED_REC_SOURCES = ("retainer_fee", "true_up", "reversal")


# ---- Helpers ----------------------------------------------------------------
def _ok_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _parse_date(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _mi_of_date(d):
    return (d.year - 2026) * 12 + (d.month - 1)


def _mi_from_ym(s):
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:])
    except ValueError:
        return None
    if not (1 <= m <= 12):
        return None
    return (y - 2026) * 12 + (m - 1)


def _ym(mi):
    return "%04d-%02d" % (2026 + mi // 12, mi % 12 + 1)


def _month_end(mi):
    y = 2026 + mi // 12
    m = mi % 12 + 1
    return datetime.date(y, m, calendar.monthrange(y, m)[1])


def _qfinal(qi):
    return qi * 3 + 2


def _qend_date(qi):
    return _month_end(_qfinal(qi))


def _fee(mi):
    if mi < CO1_IDX:
        return FEE_2026_INITIAL
    if mi < ESC_IDX:
        return FEE_CO1
    return FEE_2027


def _incl(mi):
    return INCL_EARLY_Q if mi < CO1_IDX else INCL_CO1_Q


def _cap(mi):
    return CAP_EARLY_Q if mi < CAP_CO2_IDX else CAP_CO2_Q


def _eq(a, b):
    return z3.IntVal(int(a)) == z3.IntVal(int(b))


def _b(ok):
    return z3.BoolVal(bool(ok))


def _usage(history, as_date):
    """Approved billable quarter-hours per term month, dated on or before as_date.
    Also returns the set of month indices holding pending billable time."""
    usedq = [0] * 24
    pending = set()
    for tc in (history or {}).get("timecards") or []:
        if not isinstance(tc, dict):
            continue
        ws = _parse_date(tc.get("week_start"))
        hq = tc.get("hours_q") or []
        if ws is None or not isinstance(hq, list):
            continue
        status = tc.get("status")
        billable = tc.get("billable") is True
        if not billable:
            continue
        for i, h in enumerate(hq[:7]):
            if not _ok_int(h) or h <= 0:
                continue
            d = ws + datetime.timedelta(days=i)
            if d > as_date or d < TERM_START or d > TERM_END:
                continue
            mi = _mi_of_date(d)
            if status == "Approved":
                usedq[mi] += h
            elif status in ("Saved", "Submitted"):
                pending.add(mi)
    return usedq, pending


def check(history: dict, ledger: dict, action: dict) -> dict:
    invariants = []
    unknown = []

    def add(name, cond):
        invariants.append((name, cond))

    as_date = _parse_date((action or {}).get("as_of"))
    if as_date is None:
        return {"invariants": [("as_of_is_valid", _b(False))], "unknown": []}

    as_idx = _mi_of_date(as_date)
    last = min(as_idx, TERM_LAST_IDX)
    months = list(range(0, last + 1)) if last >= 0 else []
    qs = [qi for qi in range(QUARTER_COUNT) if _qfinal(qi) <= last]

    ledger = ledger or {}
    post = (action or {}).get("post") or {}

    # ---- Usage and the contract's carry-forward / overage simulation -------
    usedq, pending = _usage(history, as_date)
    over = {}
    carry = 0
    for mi in months:
        if mi % 3 == 0:
            carry = 0  # carried-forward hours expire at each Contract Quarter end
        avail = _incl(mi) + carry
        u = usedq[mi]
        if u > avail:
            over[mi] = u - avail
            carry = 0
        else:
            over[mi] = 0
            carry = min(avail - u, _cap(mi))
    QO = {qi: sum(over.get(qi * 3 + k, 0) for k in range(3)) for qi in qs}

    for mi in pending:
        if _qfinal(mi // 3) <= last:
            unknown.append(
                "pending or submitted billable timecards exist in a quarter being trued up; "
                "overage may change once they are approved or rejected"
            )
            break

    # ---- Billing events -----------------------------------------------------
    bad_kind = False
    bad_struct = False
    bad_bill_date = False
    ret_sum = {}
    tu_amt = {}
    tu_hours = {}

    events = list(ledger.get("billing_events") or []) + list(post.get("billing_events") or [])
    for ev in events:
        if not isinstance(ev, dict):
            bad_struct = True
            continue
        ed = _parse_date(ev.get("date"))
        if ed is None or ed > as_date or ed < TERM_START or ed > TERM_END:
            bad_bill_date = True
        for it in ev.get("items") or []:
            if not isinstance(it, dict):
                bad_struct = True
                continue
            if it.get("category") != "Miscellaneous Adjustment":
                bad_kind = True
                continue
            comp = it.get("component")
            amt = it.get("amount")
            if comp not in ALLOWED_BILL_COMPONENTS:
                bad_kind = True
                continue
            if not _ok_int(amt):
                bad_struct = True
                continue
            if comp == "retainer_fee":
                mi = _mi_from_ym(it.get("month"))
                if mi is None or mi < 0 or mi > last:
                    bad_struct = True
                    continue
                if ed is None or ed != _month_end(mi):
                    bad_bill_date = True
                ret_sum[mi] = ret_sum.get(mi, 0) + amt
            else:  # true_up
                qd = _parse_date(it.get("quarter_end"))
                qi = None
                if qd is not None:
                    for cand in qs:
                        if _qend_date(cand) == qd:
                            qi = cand
                            break
                if qi is None:
                    bad_struct = True
                    continue
                hrs = it.get("hours_q")
                rate = it.get("rate")
                if not (_ok_int(hrs) and _ok_int(rate)):
                    bad_struct = True
                    continue
                if rate != TRUEUP_RATE or amt * 4 != hrs * rate:
                    bad_struct = True
                if ed is None or ed != qd:
                    bad_bill_date = True
                tu_amt[qi] = tu_amt.get(qi, 0) + amt
                tu_hours[qi] = tu_hours.get(qi, 0) + hrs

    add("billing_only_contract_items", _b(not bad_kind))
    add("billing_items_well_formed", _b(not bad_struct))
    add("billing_event_dates_on_contract_dates", _b(not bad_bill_date))
    for mi in months:
        add("retainer_billed_exactly_%s" % _ym(mi), _eq(ret_sum.get(mi, 0), _fee(mi)))
    for qi in qs:
        add(
            "true_up_billed_exactly_%s" % _ym(_qfinal(qi)),
            z3.And(_eq(tu_amt.get(qi, 0), QO[qi] * TRUEUP_RATE // 4),
                   _eq(tu_hours.get(qi, 0), QO[qi])),
        )

    # ---- Recognition lines --------------------------------------------------
    rec_lines = list(ledger.get("recognition") or []) + list(post.get("recognition") or [])
    id_map = {}
    dup_ids = False
    for ln in rec_lines:
        if isinstance(ln, dict) and "id" in ln:
            if ln["id"] in id_map:
                dup_ids = True
            else:
                id_map[ln["id"]] = ln

    bad_rec_kind = False
    bad_rec_struct = dup_ids
    bad_rev = False
    rev_count = {}
    net = {}
    for mi in months:
        net[("R", mi)] = 0
    for qi in qs:
        net[("T", qi)] = 0

    def key_of(line):
        """Recognition key (R, month index) or (T, quarter index), or None if invalid."""
        src = line.get("source") or {}
        t = src.get("type")
        period = line.get("period")
        if t == "retainer_fee":
            mi = _mi_from_ym(src.get("month"))
            if mi is None or mi < 0 or mi > last:
                return None
            if period != _ym(mi):
                return None
            return ("R", mi)
        if t == "true_up":
            qd = _parse_date(src.get("quarter_end"))
            qi = None
            if qd is not None:
                for cand in qs:
                    if _qend_date(cand) == qd:
                        qi = cand
                        break
            if qi is None:
                return None
            if period != _ym(_qfinal(qi)):
                return None
            return ("T", qi)
        return None

    for ln in rec_lines:
        if not isinstance(ln, dict):
            bad_rec_struct = True
            continue
        src = ln.get("source") or {}
        t = src.get("type")
        amt = ln.get("amount")
        if not _ok_int(amt):
            bad_rec_struct = True
            continue
        if t in ("retainer_fee", "true_up"):
            k = key_of(ln)
            if k is None or k not in net:
                bad_rec_struct = True
                continue
            net[k] += amt
        elif t == "reversal":
            ref = src.get("reverses")
            reason = src.get("reason")
            orig = id_map.get(ref) if isinstance(ref, str) else None
            if orig is None or orig is ln:
                bad_rev = True
                continue
            osrc = orig.get("source") or {}
            if osrc.get("type") not in ("retainer_fee", "true_up"):
                bad_rev = True
                continue
            ok_key = key_of(orig)
            if ok_key is None:
                bad_rev = True
                continue
            if not _ok_int(orig.get("amount")) or amt != -orig["amount"]:
                bad_rev = True
            rev_count[ref] = rev_count.get(ref, 0) + 1
            if rev_count[ref] > 1:
                bad_rev = True
            if not isinstance(reason, str) or not reason.strip():
                bad_rev = True
            p = _mi_from_ym(ln.get("period"))
            if p is None or p < 0 or p > last:
                bad_rev = True
            if ok_key in net:
                net[ok_key] += amt
            else:
                bad_rev = True
        else:
            bad_rec_kind = True

    add("recognition_only_contract_sources", _b(not bad_rec_kind))
    add("recognition_lines_well_formed", _b(not bad_rec_struct))
    add("reversals_explicit_and_supported", _b(not bad_rev))
    for mi in months:
        add("retainer_recognized_exactly_%s" % _ym(mi), _eq(net[("R", mi)], _fee(mi)))
    for qi in qs:
        add(
            "true_up_recognized_exactly_%s" % _ym(_qfinal(qi)),
            _eq(net[("T", qi)], QO[qi] * TRUEUP_RATE // 4),
        )

    return {"invariants": invariants, "unknown": unknown}
