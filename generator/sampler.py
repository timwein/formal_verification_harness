"""Seeded sampler for contract terms (the answer key) and delivery history.

Everything here is deterministic given (seed, index). The sampler never computes
billing or revenue: that is the ledger simulator's job (generator/oracle.py),
written separately from this file and from the invariant library.
"""
from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Tuple

from core import dates as D
from generator import catalog as C

GENERATOR_VERSION = "1"
K = 100000  # $1,000 in cents


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------

def _wd(s: str) -> str:
    """Snap to a weekday: Saturday -> Friday, Sunday -> Monday."""
    w = D.weekday(s)
    if w == 5:
        return D.add_days(s, -1)
    if w == 6:
        return D.add_days(s, 1)
    return s


def _next_monday(s: str) -> str:
    return D.add_days(s, (7 - D.weekday(s)) % 7)


def _round_to(x: float, step: int) -> int:
    return max(step, int(round(x / float(step))) * step)


def _weighted(rng: random.Random, weights: Dict[str, float]) -> str:
    keys = sorted(weights)
    r = rng.random() * sum(weights[k] for k in keys)
    acc = 0.0
    for k in keys:
        acc += weights[k]
        if r <= acc:
            return k
    return keys[-1]


def _slip(rng: random.Random) -> int:
    """Days between a milestone's target date and its approval."""
    r = rng.random()
    if r < 0.25:
        return rng.randint(-3, 0)
    if r < 0.70:
        return rng.randint(1, 10)
    if r < 0.95:
        return rng.randint(11, 35)
    return rng.randint(36, 70)


def _spaced_days(rng: random.Random, lo: str, hi: str, n: int, gap: int) -> List[str]:
    """Up to n weekdays in [lo, hi], at least `gap` days apart, in order."""
    span = D.days_between(lo, hi)
    if span < 0 or n <= 0:
        return []
    n = min(n, span // gap + 1)
    picks: List[int] = []
    for _ in range(200):
        picks = sorted(rng.randint(0, span) for _ in range(n))
        if all(b - a >= gap for a, b in zip(picks, picks[1:])):
            break
    else:
        picks = [i * gap for i in range(n)]
    out: List[str] = []
    for p in picks:
        day = _wd(D.add_days(lo, p))
        if not out or day > out[-1]:
            out.append(day)
    return out


def _planned_q(a: Dict[str, Any]) -> int:
    return sum(a["weekday_hours_q"][D.weekday(day)] for day in D.daterange(a["start_date"], a["end_date"]))


PATTERNS = [[32, 32, 32, 32, 32, 0, 0], [32, 32, 32, 32, 32, 0, 0], [32, 32, 32, 0, 0, 0, 0],
            [16, 16, 16, 16, 16, 0, 0], [24, 24, 24, 24, 24, 0, 0], [0, 32, 32, 32, 0, 0, 0]]


class _Ids:
    def __init__(self) -> None:
        self.assignment = 0
        self.used_resources: List[str] = []

    def next_assignment(self) -> str:
        self.assignment += 1
        return "A%d" % self.assignment

    def resource(self, rng: random.Random) -> str:
        free = [r for r in C.RESOURCES if r not in self.used_resources] or C.RESOURCES
        r = rng.choice(free)
        self.used_resources.append(r)
        return r


def _timecards_from_days(rng: random.Random, day_hours: Dict[Tuple[str, str], int]) -> List[Dict[str, Any]]:
    """Group (assignment, date) -> quarter-hours into weekly timecards."""
    weeks: Dict[Tuple[str, str], List[int]] = {}
    for (aid, day), q in day_hours.items():
        if q <= 0:
            continue
        key = (D.monday_of(day), aid)
        weeks.setdefault(key, [0] * 7)[D.weekday(day)] = q
    out = []
    for n, key in enumerate(sorted(weeks, key=lambda k: (k[0], int(k[1][1:]))), start=1):
        r = rng.random()
        status = "Approved" if r < 0.955 else ("Submitted" if r < 0.98 else "Rejected")
        out.append({"id": "TC-%04d" % n, "assignment": key[1], "week_start": key[0],
                    "hours_q": weeks[key], "status": status, "billable": rng.random() < 0.97})
    return out


def _days_from_assignments(rng: random.Random, assignments: List[Dict[str, Any]]) -> Dict[Tuple[str, str], int]:
    days: Dict[Tuple[str, str], int] = {}
    for a in assignments:
        for day in D.daterange(a["start_date"], a["end_date"]):
            p = a["weekday_hours_q"][D.weekday(day)]
            if p <= 0:
                continue
            r = rng.random()
            if r < 0.03:
                p = 0
            elif r < 0.25:
                p = max(0, min(48, p + rng.choice([-8, -4, -2, 2, 4, 8])))
            days[(a["id"], day)] = p
    return days


# ----------------------------------------------------------------------------
# fixed-price block (also the first phase of the hybrid shape)
# ----------------------------------------------------------------------------

def _fixed_price_block(rng: random.Random, start: str, n_cos: int, flags: Dict[str, Any],
                       n_range: Tuple[int, int], fee_range_k: Tuple[int, int]) -> Dict[str, Any]:
    feats: List[str] = []
    n = rng.randint(*n_range)
    fee = rng.randint(*fee_range_k) * K
    holdback_bp = rng.choice([500, 1000, 1500]) if rng.random() < 0.5 else 0
    holdback = fee * holdback_bp // 10000
    net = fee - holdback
    weights = [rng.randint(2, 6) for _ in range(n)]
    amounts = [_round_to(net * w / float(sum(weights)), 50000) for w in weights[:-1]]
    amounts.append(net - sum(amounts))
    if amounts[-1] <= 0:  # rounding left nothing for the last milestone: split evenly instead
        base = (net // n) // 50000 * 50000
        amounts = [base] * (n - 1) + [net - base * (n - 1)]

    name_idx = sorted(rng.sample(range(len(C.MILESTONE_NAMES)), n))
    order: List[str] = []
    target: Dict[str, str] = {}
    amount: Dict[str, int] = {}
    name: Dict[str, str] = {}
    slip: Dict[str, int] = {}
    cur = start
    for i in range(n):
        mid = "M%d" % (i + 1)
        cur = _wd(D.add_days(cur, rng.randint(21, 56)))
        order.append(mid)
        target[mid], amount[mid], name[mid], slip[mid] = cur, amounts[i], C.MILESTONE_NAMES[name_idx[i]], _slip(rng)
    base_items = [{"id": m, "name": name[m], "amount": amount[m], "target_date": target[m]} for m in order]
    last_base_target = target[order[-1]]
    end_date = _wd(D.add_days(last_base_target, rng.randint(14, 35)))
    base_end = end_date

    # judgment: one milestone approved on "substantial completion"
    judg: Optional[Dict[str, Any]] = None
    if flags.get("judgment"):
        jm = rng.choice(order[n // 2:])
        mode = "formal" if rng.random() < 0.4 else "determined"
        judg = {"milestone": jm, "mode": mode, "delay": rng.randint(3, 15)}
        feats.append("judgment_substantial_completion")

    def approval_of(m: str) -> str:
        claim = _wd(D.add_days(target[m], slip[m]))
        if claim < D.add_days(start, 7):
            claim = _wd(D.add_days(start, 7))
        if judg and judg["milestone"] == m and judg["mode"] == "determined":
            return _wd(D.add_days(claim, judg["delay"]))
        return claim

    def claim_of(m: str) -> str:
        claim = _wd(D.add_days(target[m], slip[m]))
        return claim if claim >= D.add_days(start, 7) else _wd(D.add_days(start, 7))

    clauses: List[Dict[str, Any]] = [{"type": "fixed_fee", "total": fee},
                                     {"type": "milestones", "items": base_items}]
    if holdback_bp:
        clauses.append({"type": "holdback", "percent_bp": holdback_bp, "amount": holdback})
        feats.append("holdback")

    # change orders
    cos: List[Dict[str, Any]] = []
    force_remove = bool(flags.get("held_out") == "co_remove_milestone")
    signed_days = _spaced_days(rng, D.add_days(start, 25), D.add_days(last_base_target, -20), n_cos, 12)
    next_num = n + 1
    for signed in signed_days:
        effective = _wd(D.add_days(signed, rng.choice([0, 0, 2, 5, 7, 10])))
        eligible = [m for m in order if approval_of(m) > D.add_days(effective, 3)]
        kinds: List[str] = []
        if force_remove and len(eligible) >= 2 and len(order) >= 3:
            kinds.append("remove")
            force_remove = False
        else:
            cands = ["add_scope"] * 3 if len(order) < 8 else []
            if eligible:
                cands += ["rebase_dates"] * 3
            if len(eligible) >= 2:
                cands += ["rebase_amounts"] * 2
            if not cands:
                continue
            kinds.append(rng.choice(cands))
            if rng.random() < 0.3:
                extra = rng.choice(cands)
                if extra != kinds[0]:
                    kinds.append(extra)
        ops: List[Dict[str, Any]] = []
        for kind in kinds:
            if kind == "add_scope":
                inc = rng.randint(max(10, fee // K // 12), max(15, fee // K // 4)) * K
                hb_inc = inc * holdback_bp // 10000
                mid = "M%d" % next_num
                next_num += 1
                nm = rng.choice([x for x in C.ADDED_SCOPE_NAMES if x not in name.values()] or C.ADDED_SCOPE_NAMES)
                tgt = _wd(D.add_days(effective, rng.randint(30, 90)))
                order.append(mid)
                target[mid], amount[mid], name[mid], slip[mid] = tgt, inc - hb_inc, nm, _slip(rng)
                ops.append({"op": "add_scope_fixed",
                            "milestone": {"id": mid, "name": nm, "amount": inc - hb_inc, "target_date": tgt},
                            "fee_increase": inc, "holdback_increase": hb_inc})
                feats.append("co_add_scope")
            elif kind == "rebase_dates":
                # a slip cascades: the pivot milestone and every later open one move by the same days
                pivot = rng.choice(eligible)
                shift = rng.randint(14, 60)
                rows = []
                for m in sorted([x for x in eligible if target[x] >= target[pivot]], key=lambda x: target[x]):
                    target[m] = _wd(D.add_days(max(target[m], effective), shift))
                    slip[m] = _slip(rng)
                    rows.append({"id": m, "target_date": target[m]})
                ops.append({"op": "rebaseline", "milestones": rows})
                feats.append("co_rebaseline_dates")
            elif kind == "rebase_amounts":
                a, b = rng.sample(eligible, 2)
                room = min(amount[a], amount[b]) // 2 // 50000
                if room < 1:
                    continue
                delta = rng.randint(1, room) * 50000
                amount[a] -= delta
                amount[b] += delta
                rows = [{"id": m, "amount": amount[m]} for m in sorted([a, b], key=order.index)]
                if rng.random() < 0.5:  # re-split and re-date together
                    for row in rows:
                        m = row["id"]
                        target[m] = _wd(D.add_days(max(target[m], effective), rng.randint(14, 45)))
                        slip[m] = _slip(rng)
                        row["target_date"] = target[m]
                ops.append({"op": "rebaseline", "milestones": rows})
                feats.append("co_rebaseline_amounts")
            elif kind == "remove":
                cands_rm = [m for m in eligible if not (judg and judg["milestone"] == m)]
                if len(cands_rm) < 1:
                    continue
                m = rng.choice(cands_rm)
                wip = _round_to(amount[m] * rng.uniform(0.1, 0.4), 50000)
                ops.append({"op": "remove_milestone", "id": m, "wip_fee": wip})
                order.remove(m)
                feats.append("co_remove_milestone")
        if not ops:
            continue
        latest = max(target[m] for m in order)
        if latest > D.add_days(end_date, -10):
            end_date = _wd(D.add_days(latest, rng.randint(14, 35)))
            ops.append({"op": "extend_term", "end_date": end_date})
            feats.append("co_extend_term")
        cos.append({"signed_date": signed, "effective_date": effective, "ops": ops})

    approvals, claims, determinations = [], [], []
    for m in order:
        if judg and judg["milestone"] == m and judg["mode"] == "determined":
            claims.append({"milestone": m, "claimed_date": claim_of(m), "judgment": "J1"})
            determinations.append({"judgment": "J1", "date": approval_of(m), "granted": True})
        else:
            approvals.append({"milestone": m, "actual_date": approval_of(m)})
    approvals.sort(key=lambda r: (r["actual_date"], r["milestone"]))
    if judg:
        clauses.append({"type": "judgment", "id": "J1", "kind": "substantial_completion",
                        "milestone": judg["milestone"]})
    last_event = max([r["actual_date"] for r in approvals] + [r["date"] for r in determinations])
    return {"clauses": clauses, "cos": cos, "approvals": approvals, "claims": claims,
            "determinations": determinations, "features": feats, "base_end": base_end, "end_date": end_date,
            "last_base_target": last_base_target, "last_event": last_event, "fee": fee}


# ----------------------------------------------------------------------------
# time-and-materials block (also the second phase of the hybrid shape)
# ----------------------------------------------------------------------------

def _tm_block(rng: random.Random, start: str, months: int, n_cos: int, flags: Dict[str, Any],
              ids: _Ids) -> Dict[str, Any]:
    feats: List[str] = []
    end_date = _wd(D.add_days(start, months * 30 + rng.randint(-5, 10)))
    base_end = end_date
    pool = list(C.ROLES)
    rng.shuffle(pool)
    chosen = pool[:rng.randint(2, 5)]
    rate: Dict[str, int] = {r: rng.randrange(lo, hi + 1, 5) * 100 for r, lo, hi in chosen}
    base_rates = [{"role": r, "rate": rate[r]} for r, _, _ in sorted(chosen, key=lambda x: -rate[x[0]])]
    spare_roles = pool[len(chosen):]

    assignments: List[Dict[str, Any]] = []

    def add_assignment(role: str, a_start: str, a_end: str, resource: Optional[str] = None,
                       pattern: Optional[List[int]] = None) -> Dict[str, Any]:
        a = {"id": ids.next_assignment(), "resource": resource or ids.resource(rng), "role": role,
             "start_date": a_start, "end_date": a_end,
             "weekday_hours_q": list(pattern or rng.choice(PATTERNS))}
        assignments.append(a)
        return a

    for role, _, _ in chosen:
        for _ in range(2 if (rng.random() < 0.25 and role not in ("Engagement Manager",)) else 1):
            add_assignment(role, _wd(D.add_days(start, rng.randint(0, 21))),
                           _wd(D.add_days(end_date, -rng.randint(0, 21))))
    planned_value = sum(_planned_q(a) * rate[a["role"]] // 4 for a in assignments)
    cap = _round_to(planned_value * rng.uniform(0.70, 1.12), K)  # timecards run about 10% under plan
    clauses: List[Dict[str, Any]] = [{"type": "rate_card", "rates": base_rates},
                                     {"type": "billing_cap", "amount": cap}]

    cos: List[Dict[str, Any]] = []
    locked_role: Optional[str] = None
    locked_co: Optional[int] = None
    want_lock = bool(flags.get("lock"))
    signed_days = _spaced_days(rng, D.add_days(start, 25), D.add_days(end_date, -25), n_cos, 12)
    for idx, signed in enumerate(signed_days):
        effective = D.add_days(signed, rng.choice([0, 1, 5, 9, 14]))  # may fall mid-week on purpose
        cands = ["rate"] * 4 + ["cap"] * 3 + ["extend"] * 2
        if spare_roles:
            cands += ["new_role"] * 2
        kinds = [rng.choice(cands)]
        if want_lock and idx == 0:
            kinds = ["rate"]
        elif locked_role and idx == 1:
            kinds = ["rate"]
        elif rng.random() < 0.35:
            extra = rng.choice(cands)
            if extra not in kinds:
                kinds.append(extra)
        ops: List[Dict[str, Any]] = []
        for kind in kinds:
            if kind == "rate":
                roles_now = sorted(rate)
                picks = rng.sample(roles_now, rng.randint(1, min(3, len(roles_now))))
                if locked_role and idx == 1 and locked_role not in picks:
                    picks.append(locked_role)
                for i, r in enumerate(sorted(picks, key=lambda x: -rate[x])):
                    new = _round_to(rate[r] * rng.uniform(1.03, 1.12), 500)
                    if new == rate[r]:
                        new += 500
                    op: Dict[str, Any] = {"op": "set_rate", "role": r, "rate": new}
                    if want_lock and idx == 0 and i == 0:
                        op["locked"] = True
                        locked_role, locked_co = r, len(cos)
                        feats.append("co_locked")
                        rate[r] = new
                    elif locked_role == r and locked_co is not None and locked_co != len(cos):
                        if rng.random() < 0.5:
                            op["overrides"] = "@%d" % locked_co  # resolved to a CO id on merge
                            feats.append("co_locked_overridden")
                            rate[r] = new
                            locked_role = None
                        else:
                            feats.append("co_locked_prevails")
                    else:
                        rate[r] = new
                    ops.append(op)
                feats.append("co_rate_change")
            elif kind == "cap":
                cap = cap + _round_to(planned_value * rng.uniform(0.1, 0.4), K)
                ops.append({"op": "set_cap", "amount": cap})
                feats.append("co_cap_change")
            elif kind == "new_role" and spare_roles:
                role, lo, hi = spare_roles.pop()
                rate[role] = rng.randrange(lo, hi + 1, 5) * 100
                ops.append({"op": "set_rate", "role": role, "rate": rate[role]})
                a_start = _wd(D.add_days(effective, rng.randint(0, 7)))
                if a_start < end_date:
                    add_assignment(role, a_start, end_date)
                feats.append("co_new_role")
            elif kind == "extend":
                old_end = end_date
                end_date = _wd(D.add_days(end_date, rng.randint(30, 90)))
                ops.append({"op": "extend_term", "end_date": end_date})
                tail = [a for a in assignments if a["end_date"] >= D.add_days(old_end, -21)]
                for a in rng.sample(tail, min(len(tail), rng.randint(1, 3))):
                    add_assignment(a["role"], D.add_days(a["end_date"], 1),
                                   _wd(D.add_days(end_date, -rng.randint(0, 10))),
                                   resource=a["resource"], pattern=a["weekday_hours_q"])
                feats.append("co_extend_term")
                if not any(o["op"] == "set_cap" for o in ops) and rng.random() < 0.7:
                    cap = cap + _round_to(planned_value * rng.uniform(0.1, 0.35), K)
                    ops.append({"op": "set_cap", "amount": cap})
                    feats.append("co_cap_change")
        if ops:
            cos.append({"signed_date": signed, "effective_date": effective, "ops": ops})

    determinations: List[Dict[str, Any]] = []
    if flags.get("judgment") == "reasonable_overrun":
        clauses.append({"type": "judgment", "id": "J1", "kind": "reasonable_overrun"})
        feats.append("judgment_reasonable_overrun")
        if rng.random() < 0.5:
            when = _wd(D.add_days(start, int(D.days_between(start, end_date) * 0.7)))
            determinations.append({"judgment": "J1", "date": when, "granted": True,
                                   "amount": _round_to(cap * rng.uniform(0.05, 0.10), K)})
    total_q = sum(_planned_q(a) for a in assignments)
    if flags.get("held_out") == "volume_discount":
        clauses.append({"type": "volume_discount",
                        "threshold_hours_q": max(160, int(total_q * rng.uniform(0.4, 0.7)) // 40 * 40),
                        "discount_bp": rng.choice([500, 1000])})
        feats.append("volume_discount")
    if flags.get("held_out") == "monthly_minimum":
        clauses.append({"type": "monthly_minimum",
                        "amount": _round_to(planned_value / float(max(1, months)) * rng.uniform(0.5, 0.9), 50000)})
        feats.append("monthly_minimum")
    return {"clauses": clauses, "cos": cos, "assignments": assignments, "determinations": determinations,
            "features": feats, "base_end": base_end, "end_date": end_date}


# ----------------------------------------------------------------------------
# retainer
# ----------------------------------------------------------------------------

def _retainer_block(rng: random.Random, start_month: str, n_cos: int, flags: Dict[str, Any],
                    ids: _Ids) -> Dict[str, Any]:
    feats: List[str] = []
    escalator = flags.get("held_out") == "annual_escalator"
    term = rng.choice([15, 18, 24]) if escalator else rng.choice([6, 6, 7, 9, 10, 12, 12, 15, 18])
    months = [D.add_months(start_month, i) for i in range(term)]
    hours = rng.choice([20, 30, 40, 60, 80, 120, 160])
    included_q = hours * 4
    blended = rng.randrange(130, 245, 5)
    fee = _round_to(hours * blended * 100, 10000)
    timing = rng.choice(["advance", "arrears"])
    feats.append("billing_" + timing)
    judgment = flags.get("judgment") == "discretionary_rollover"
    limited = judgment or rng.random() < 0.6
    limit_q = rng.choice([included_q // 4, included_q // 2, included_q]) if limited else 0
    expires = limited and rng.random() < 0.4
    feats.append("rollover_limited" if limited else "rollover_none")
    if expires:
        feats.append("rollover_expiry")
    basis = "monthly_sum" if rng.random() < 0.6 else "quarter_net"
    feats.append("true_up_" + basis)
    overage_rate = _round_to(blended * 100 * rng.uniform(1.0, 1.25), 500)
    if term % 3:
        feats.append("partial_final_quarter")

    rollover: Dict[str, Any] = {"type": "rollover", "mode": "limited" if limited else "none",
                                "expires_at_quarter_end": bool(expires)}
    if limited:
        rollover["limit_hours_q"] = limit_q
    clauses: List[Dict[str, Any]] = [
        {"type": "retainer", "monthly_fee": fee, "included_hours_q": included_q, "billing_timing": timing},
        rollover,
        {"type": "true_up", "basis": basis, "overage_rate": overage_rate},
    ]

    included_by_month = {m: included_q for m in months}
    cos: List[Dict[str, Any]] = []
    want_lock = bool(flags.get("lock"))
    locked_co: Optional[int] = None
    eff_idx = sorted(rng.sample(range(2, max(3, term - 1)), min(n_cos, max(1, term - 3)))) if n_cos else []
    for idx, mi in enumerate(eff_idx):
        effective = D.month_start(months[mi])
        signed = _wd(D.add_days(effective, -rng.randint(3, 20)))
        if cos and signed <= cos[-1]["signed_date"]:
            signed = _wd(D.add_days(cos[-1]["signed_date"], 1))
        if signed > effective:
            continue
        cands = ["retainer"] * 4 + ["overage"] * 2 + ["extend"] * 2 + (["limit"] * 2 if limited else [])
        kinds = [rng.choice(cands)]
        if (want_lock and idx == 0) or (locked_co is not None and idx == 1):
            kinds = ["retainer"]
        elif rng.random() < 0.3:
            extra = rng.choice(cands)
            if extra not in kinds:
                kinds.append(extra)
        ops: List[Dict[str, Any]] = []
        for kind in kinds:
            if kind == "retainer":
                op: Dict[str, Any] = {"op": "set_retainer"}
                applies = True
                if want_lock and idx == 0:
                    op["locked"] = True
                    locked_co = len(cos)
                    feats.append("co_locked")
                elif locked_co is not None and idx == 1:
                    if rng.random() < 0.5:
                        op["overrides"] = "@%d" % locked_co
                        feats.append("co_locked_overridden")
                    else:
                        applies = False
                        feats.append("co_locked_prevails")
                if rng.random() < 0.6:
                    new_hours = max(8, int(round(included_q / 4 * rng.choice([0.75, 1.25, 1.5]))))
                    new_fee = _round_to(new_hours * blended * 100, 10000)
                    op["monthly_fee"], op["included_hours_q"] = new_fee, new_hours * 4
                    if applies:
                        fee, included_q = new_fee, new_hours * 4
                else:
                    new_fee = _round_to(fee * rng.uniform(1.03, 1.08), 10000)
                    if new_fee == fee:
                        new_fee += 10000
                    op["monthly_fee"] = new_fee
                    if applies:
                        fee = new_fee
                if applies:
                    for m in months[mi:]:
                        included_by_month[m] = included_q
                ops.append(op)
                feats.append("co_retainer_change")
            elif kind == "overage":
                overage_rate = _round_to(overage_rate * rng.uniform(1.03, 1.1), 500)
                ops.append({"op": "set_overage_rate", "overage_rate": overage_rate})
                feats.append("co_overage_rate")
            elif kind == "limit":
                limit_q = rng.choice([q for q in (included_q // 4, included_q // 2, included_q, included_q * 2)
                                      if q != limit_q])
                ops.append({"op": "set_rollover_limit", "limit_hours_q": limit_q})
                feats.append("co_rollover_limit")
            elif kind == "extend":
                extra_n = rng.choice([3, 6])
                new_months = [D.add_months(months[-1], i + 1) for i in range(extra_n)]
                for m in new_months:
                    included_by_month[m] = included_q
                months += new_months
                ops.append({"op": "extend_term", "end_date": D.month_end(months[-1])})
                feats.append("co_extend_term")
        if ops:
            cos.append({"signed_date": signed, "effective_date": effective, "ops": ops})

    determinations: List[Dict[str, Any]] = []
    if judgment:
        clauses.append({"type": "judgment", "id": "J1", "kind": "discretionary_rollover"})
        feats.append("judgment_discretionary_rollover")
        if rng.random() < 0.6:
            determinations.append({"judgment": "J1", "granted": True,
                                   "date": D.add_days(D.month_start(months[rng.randint(1, max(1, len(months) // 2))]), 9)})
    if escalator:
        clauses.append({"type": "annual_escalator", "percent_bp": rng.choice([300, 400, 500])})
        feats.append("annual_escalator")

    # usage: one or two people, with months deliberately under, near and over the included hours
    people = [{"id": ids.next_assignment(), "resource": ids.resource(rng),
               "role": rng.choice(["Senior Consultant", "Consultant", "Solution Architect", "Business Analyst"]),
               "start_date": D.month_start(months[0]), "end_date": D.month_end(months[-1]),
               "weekday_hours_q": [0] * 7} for _ in range(rng.choice([1, 1, 2]))]
    share = [1.0] if len(people) == 1 else [0.6, 0.4]
    day_hours: Dict[Tuple[str, str], int] = {}
    for m in months:
        r = rng.random()
        factor = rng.uniform(0.45, 0.9) if r < 0.35 else (rng.uniform(0.9, 1.1) if r < 0.6 else rng.uniform(1.1, 1.6))
        target_q = int(round(included_by_month[m] * factor))
        work_days = [x for x in D.daterange(D.month_start(m), D.month_end(m)) if D.weekday(x) < 5]
        for p, s in zip(people, share):
            q = int(round(target_q * s))
            per, rem = divmod(q, len(work_days))
            alloc = [per + (1 if i < rem else 0) for i in range(len(work_days))]
            for _ in range(len(work_days)):  # jitter between days, keeping the month total
                i, j = rng.randrange(len(work_days)), rng.randrange(len(work_days))
                move = min(alloc[i], rng.choice([1, 2, 4]))
                alloc[i] -= move
                alloc[j] += move
            for day, h in zip(work_days, alloc):
                day_hours[(p["id"], day)] = h
    avg_day = max(1, included_q // 21)
    for p, s in zip(people, share):
        p["weekday_hours_q"] = [max(1, int(avg_day * s))] * 5 + [0, 0]
    return {"clauses": clauses, "cos": cos, "assignments": people, "day_hours": day_hours,
            "determinations": determinations, "features": feats,
            "base_end": D.month_end(D.add_months(start_month, term - 1)), "end_date": D.month_end(months[-1])}


# ----------------------------------------------------------------------------
# assembling a contract
# ----------------------------------------------------------------------------

def _merge_cos(blocks: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Merge change orders from several blocks, number them by signing order, and
    resolve '@n' override placeholders (index within the same block) to ids."""
    tagged = []
    for b, cos in enumerate(blocks):
        for i, co in enumerate(cos):
            tagged.append((co["signed_date"], co["effective_date"], b, i, co))
    tagged.sort(key=lambda t: t[:4])
    ids = {(b, i): "CO-%d" % (n + 1) for n, (_, _, b, i, _) in enumerate(tagged)}
    out = []
    for _, _, b, i, co in tagged:
        ops = []
        for op in co["ops"]:
            op = dict(op)
            if isinstance(op.get("overrides"), str) and op["overrides"].startswith("@"):
                op["overrides"] = ids[(b, int(op["overrides"][1:]))]
            ops.append(op)
        out.append({"id": ids[(b, i)], "signed_date": co["signed_date"],
                    "effective_date": co["effective_date"], "ops": ops})
    return out


def sample_contract(seed: int, index: int, row: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
    """Return {"terms", "history", "meta"} for one planned contract."""
    rng = random.Random("contract:%d:%d" % (seed, index))
    shape = row["shape"]
    lo, hi = config["agreement_window"]
    agreement = _wd(D.add_days(lo, rng.randint(0, D.days_between(lo, hi))))
    n_cos = {"simple": 0, "amended": 1, "multi_amendment": rng.choice([2, 2, 3])}[row["difficulty"]]
    flags = {"held_out": row.get("held_out"), "lock": row.get("lock"),
             "judgment": C.JUDGMENT_KIND[shape] if row.get("judgment") else None}
    ids = _Ids()
    feats: List[str] = []
    clauses: List[Dict[str, Any]] = []
    history: Dict[str, Any] = {"schema": "history/1", "approvals": [], "claims": [], "determinations": [],
                               "assignments": [], "timecards": []}

    if shape == "fixed_price":
        start = _next_monday(D.add_days(agreement, rng.randint(3, 21)))
        fp = _fixed_price_block(rng, start, n_cos, flags, (3, 6), (60, 900))
        clauses, cos, end_base = fp["clauses"], _merge_cos([fp["cos"]]), fp["base_end"]
        feats += fp["features"]
        for key in ("approvals", "claims", "determinations"):
            history[key] = fp[key]
        if flags["held_out"] == "upfront_deposit":
            clauses.append({"type": "upfront_deposit",
                            "amount": _round_to(fp["fee"] * rng.choice([0.1, 0.15, 0.2, 0.25]), K)})
            feats.append("upfront_deposit")
        if flags["held_out"] == "late_delivery_credit":
            clauses.append({"type": "late_delivery_credit", "per_week_bp": rng.choice([50, 100, 200]),
                            "cap_bp": rng.choice([500, 1000]), "grace_days": rng.choice([5, 10])})
            feats.append("late_delivery_credit")
        if rng.random() < 0.5:  # cost-tracking timecards, never billable by the hour on a fixed-price project
            people = []
            for _ in range(rng.randint(1, 3)):
                role = rng.choice(C.ROLES)[0]
                people.append({"id": ids.next_assignment(), "resource": ids.resource(rng), "role": role,
                               "start_date": start, "end_date": _wd(fp["last_event"]),
                               "weekday_hours_q": list(rng.choice(PATTERNS))})
            history["assignments"] = people
            history["timecards"] = _timecards_from_days(rng, _days_from_assignments(rng, people))
            feats.append("cost_timecards")

    elif shape == "time_and_materials":
        start = _next_monday(D.add_days(agreement, rng.randint(3, 21)))
        tm = _tm_block(rng, start, rng.randint(4, 10), n_cos, flags, ids)
        clauses, cos, end_base = tm["clauses"], _merge_cos([tm["cos"]]), tm["base_end"]
        feats += tm["features"]
        history["determinations"] = tm["determinations"]
        history["assignments"] = tm["assignments"]
        history["timecards"] = _timecards_from_days(rng, _days_from_assignments(rng, tm["assignments"]))

    elif shape == "retainer":
        start_month = D.add_months(D.month_of(agreement), rng.choice([1, 1, 2]))
        start = D.month_start(start_month)
        rt = _retainer_block(rng, start_month, n_cos, flags, ids)
        clauses, cos, end_base = rt["clauses"], _merge_cos([rt["cos"]]), rt["base_end"]
        feats += rt["features"]
        history["determinations"] = rt["determinations"]
        history["assignments"] = rt["assignments"]
        history["timecards"] = _timecards_from_days(rng, rt["day_hours"])

    elif shape == "hybrid":
        start = _next_monday(D.add_days(agreement, rng.randint(3, 21)))
        n_fp = rng.randint(0, n_cos)
        fp = _fixed_price_block(rng, start, n_fp, dict(flags, held_out=None), (2, 4), (40, 400))
        tm_start = _next_monday(D.add_days(fp["last_base_target"], rng.randint(3, 14)))
        tm = _tm_block(rng, tm_start, rng.randint(3, 6), n_cos - n_fp, {"lock": flags["lock"]}, ids)
        # an extend_term inside the fixed-price phase is redundant once the T&M phase sets the end date
        for co in fp["cos"]:
            co["ops"] = [op for op in co["ops"] if op["op"] != "extend_term"]
        clauses = fp["clauses"] + tm["clauses"] + [{"type": "tm_phase", "start_date": tm_start}]
        cos = _merge_cos([[co for co in fp["cos"] if co["ops"]], tm["cos"]])
        end_base = tm["base_end"]
        feats += ["hybrid"] + fp["features"] + tm["features"]
        for key in ("approvals", "claims", "determinations"):
            history[key] = fp[key]
        history["assignments"] = tm["assignments"]
        history["timecards"] = _timecards_from_days(rng, _days_from_assignments(rng, tm["assignments"]))
    else:
        raise ValueError("unknown shape %r" % shape)

    cid = "%s-%04d" % (C.PREFIX[shape], index)
    terms = {
        "schema": "terms/1", "contract_id": cid, "shape": shape, "currency": "USD",
        "provider": rng.choice(C.PROVIDERS), "client": rng.choice(C.CLIENTS),
        "project_name": rng.choice(C.PROJECTS[shape]),
        "agreement_date": agreement, "start_date": start, "end_date": end_base,
        "clauses": clauses, "change_orders": cos,
    }
    history["contract_id"] = cid
    feats = sorted(set(feats))
    meta = {
        "contract_id": cid, "seed": seed, "index": index, "shape": shape, "features": feats,
        "difficulty": ["simple", "amended", "multi_amendment"][min(2, len(cos))],
        "planned_difficulty": row["difficulty"], "n_change_orders": len(cos),
        "library_status": C.library_status(shape, feats), "partition": row["partition"],
        "has_judgment_clause": any(c["type"] == "judgment" for c in clauses),
        "generator_version": GENERATOR_VERSION,
    }
    return {"terms": terms, "history": history, "meta": meta}


# ----------------------------------------------------------------------------
# the plan: which contract gets which shape, variation, difficulty and split
# ----------------------------------------------------------------------------

def _apportion(n: int, weights: Dict[str, float]) -> List[str]:
    keys = sorted(weights)
    total = float(sum(weights.values()))
    counts = {k: int(n * weights[k] / total) for k in keys}
    order = sorted(keys, key=lambda k: -(n * weights[k] / total - counts[k]))
    for k in order[: n - sum(counts.values())]:
        counts[k] += 1
    out: List[str] = []
    for k in keys:
        out += [k] * counts[k]
    return out


def build_plan(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Stratified, seeded assignment of shape, held-out variation, difficulty,
    judgment clause and dev/test partition to each contract index."""
    seed, n = config["seed"], config["n_contracts"]
    rng = random.Random("plan:%d" % seed)
    shapes = _apportion(n, config["shape_weights"])
    rng.shuffle(shapes)
    rows: List[Dict[str, Any]] = [{"index": i + 1, "shape": s} for i, s in enumerate(shapes)]
    for shape in C.SHAPES:
        mine = [r for r in rows if r["shape"] == shape]
        if not mine:
            continue
        diffs = _apportion(len(mine), config["difficulty_weights"])
        rng.shuffle(diffs)
        variations = C.held_out_for(shape)
        n_held = int(round(len(mine) * config["held_out_variation_rate"])) if variations else 0
        held = [variations[i % len(variations)] for i in range(n_held)] + [None] * (len(mine) - n_held)
        rng.shuffle(held)
        n_j = int(round(len(mine) * config["judgment_rate"]))
        judg = [True] * n_j + [False] * (len(mine) - n_j)
        rng.shuffle(judg)
        for r, d, h, j in zip(mine, diffs, held, judg):
            if h == "co_remove_milestone" and d == "simple":
                d = "amended"
            r.update({"difficulty": d, "held_out": h, "judgment": j,
                      "lock": d != "simple" and shape != "fixed_price" and rng.random() < 0.3})
    # contract-level test split, stratified by shape and library status
    strata: Dict[Tuple[str, bool], List[Dict[str, Any]]] = {}
    for r in rows:
        strata.setdefault((r["shape"], bool(r.get("held_out"))), []).append(r)
    for key in sorted(strata):
        group = strata[key]
        flags = _apportion(len(group), {"test": config["test_fraction"], "dev": 1 - config["test_fraction"]})
        rng.shuffle(flags)
        for r, f in zip(group, flags):
            r["partition"] = f
    return rows
