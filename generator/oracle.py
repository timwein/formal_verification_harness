"""Ledger simulator ("oracle") for professional-services contracts.

Implements docs/SEMANTICS.md. Given a contract's terms (`terms/1`) and its
delivery history (`history/1`) it computes the correct ledger (`ledger/1`):
billing events with their items, and revenue-recognition lines.

All arithmetic is integer: cents, quarter-hours, basis points. The two public
functions are pure and deterministic and never mutate their inputs.

Where SEMANTICS.md is silent or ambiguous the most literal reading is taken;
each such choice is listed in docs/DISAGREEMENTS.md under
"Ambiguities found by the simulator author" and cited below as "(A<n>)".
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from core import dates as D
from core.units import amount_for

# ---------------------------------------------------------------------------
# Vocabulary (SEMANTICS 2, 2.1, 2.2, 3.1)
# ---------------------------------------------------------------------------

SHAPES = ("fixed_price", "time_and_materials", "retainer", "hybrid")

_FP = frozenset(["fixed_price", "hybrid"])
_TM = frozenset(["time_and_materials", "hybrid"])
CLAUSE_SHAPES = {
    "fixed_fee": _FP,
    "milestones": _FP,
    "holdback": _FP,
    "rate_card": _TM,
    "billing_cap": _TM,
    "retainer": frozenset(["retainer"]),
    "rollover": frozenset(["retainer"]),
    "true_up": frozenset(["retainer"]),
    "judgment": frozenset(SHAPES),
    "upfront_deposit": frozenset(["fixed_price"]),
    "late_delivery_credit": frozenset(["fixed_price"]),
    "volume_discount": frozenset(["time_and_materials"]),
    "monthly_minimum": frozenset(["time_and_materials"]),
    "annual_escalator": frozenset(["retainer"]),
    "tm_phase": frozenset(["hybrid"]),
}

OPS = frozenset([
    "add_scope_fixed", "rebaseline", "set_rate", "set_cap", "set_retainer",
    "set_rollover_limit", "set_overage_rate", "extend_term", "remove_milestone",
])

JUDGMENT_KINDS = frozenset(["substantial_completion", "reasonable_overrun", "discretionary_rollover"])

# Keys returned by terms_in_effect, per shape (SEMANTICS 11).
_SHAPE_KEYS = {
    "fixed_price": ("fee", "holdback", "milestones", "end_date"),
    "time_and_materials": ("rates", "cap", "end_date"),
    "retainer": ("monthly_fee", "included_hours_q", "rollover_limit", "overage_rate", "end_date"),
    "hybrid": ("fee", "holdback", "milestones", "rates", "cap", "end_date"),
}

_FAR_FUTURE = "9999-12-31"

# Same-date ordering of billing events (and recognition lines); A21.
_RANK_DEPOSIT, _RANK_MILESTONE, _RANK_DESCOPE, _RANK_HOLDBACK = 0, 1, 2, 3
_RANK_TM_RUN, _RANK_RETAINER_FEE, _RANK_TRUE_UP = 4, 5, 6


# ---------------------------------------------------------------------------
# Light validation of terms
# ---------------------------------------------------------------------------

def _validate_terms(terms: dict) -> Tuple[str, Dict[str, dict], Dict[str, dict]]:
    """Return (shape, clauses-by-type, judgments-by-id); raise ValueError if malformed."""
    if not isinstance(terms, dict):
        raise ValueError("terms must be a dict")
    schema = terms.get("schema", "terms/1")
    if schema != "terms/1":
        raise ValueError("unsupported terms schema %r (expected 'terms/1')" % (schema,))
    shape = terms.get("shape")
    if shape not in SHAPES:
        raise ValueError("unknown shape %r; expected one of %s" % (shape, ", ".join(SHAPES)))
    for key in ("start_date", "end_date"):
        if not isinstance(terms.get(key), str):
            raise ValueError("terms.%s is required" % key)

    clauses: Dict[str, dict] = {}
    judgments: Dict[str, dict] = {}
    for clause in terms.get("clauses", []):
        ctype = clause.get("type")
        if ctype not in CLAUSE_SHAPES:
            raise ValueError("unknown clause type %r" % (ctype,))
        if shape not in CLAUSE_SHAPES[ctype]:
            raise ValueError("clause %r does not apply to shape %r" % (ctype, shape))
        if ctype == "judgment":
            kind = clause.get("kind")
            if kind not in JUDGMENT_KINDS:
                raise ValueError("unknown judgment kind %r" % (kind,))
            if kind == "substantial_completion" and not clause.get("milestone"):
                raise ValueError("judgment %r of kind substantial_completion needs a milestone" % clause.get("id"))
            jid = clause.get("id")
            if jid in judgments:
                raise ValueError("duplicate judgment id %r" % (jid,))
            judgments[jid] = clause
            continue
        if ctype in clauses:
            raise ValueError("more than one %r clause" % ctype)
        clauses[ctype] = clause
    if shape == "retainer" and "retainer" not in clauses:
        raise ValueError("a retainer contract needs a retainer clause")

    for co in terms.get("change_orders", []):
        for key in ("id", "signed_date", "effective_date"):
            if key not in co:
                raise ValueError("change order is missing %r" % key)
        if co["signed_date"] > co["effective_date"]:
            raise ValueError("change order %s: signed_date after effective_date" % co["id"])
        for op in co.get("ops", []):
            if op.get("op") not in OPS:
                raise ValueError("change order %s: unknown op %r" % (co["id"], op.get("op")))
    return shape, clauses, judgments


# ---------------------------------------------------------------------------
# Section 2.3: which value is in effect on a date
# ---------------------------------------------------------------------------

def _ordered_change_orders(terms: dict, on_date: str, known_as_of: Optional[str]) -> List[dict]:
    """Change orders effective on or before on_date (and known by known_as_of),
    ordered by (effective_date, signed_date, id). SEMANTICS 2.3 step 2."""
    cos = [co for co in terms.get("change_orders", [])
           if co["effective_date"] <= on_date
           and (known_as_of is None or co["signed_date"] <= known_as_of)]
    return sorted(cos, key=lambda co: (co["effective_date"], co["signed_date"], co["id"]))


def _op_slot_values(op: dict) -> List[Tuple[str, Any]]:
    """The (slot, value) pairs an op touches. SEMANTICS 2.2 / 2.3."""
    kind = op["op"]
    if kind == "add_scope_fixed":
        # A1: the new milestone's amount and target are treated as touched slots.
        m = op["milestone"]
        out = [("milestone_amount:" + m["id"], m["amount"])]
        if m.get("target_date") is not None:
            out.append(("milestone_target:" + m["id"], m["target_date"]))
        return out
    if kind == "rebaseline":
        out = []
        for m in op.get("milestones", []):
            if "target_date" in m:
                out.append(("milestone_target:" + m["id"], m["target_date"]))
            if "amount" in m:
                out.append(("milestone_amount:" + m["id"], m["amount"]))
        return out
    if kind == "set_rate":
        return [("rate:" + op["role"], op["rate"])]
    if kind == "set_cap":
        return [("cap", op["amount"])]
    if kind == "set_retainer":
        out = []
        if "monthly_fee" in op:
            out.append(("monthly_fee", op["monthly_fee"]))
        if "included_hours_q" in op:
            out.append(("included_hours_q", op["included_hours_q"]))
        return out
    if kind == "set_rollover_limit":
        return [("rollover_limit", op["limit_hours_q"])]
    if kind == "set_overage_rate":
        return [("overage_rate", op["overage_rate"])]
    if kind == "extend_term":
        return [("end_date", op["end_date"])]
    return []  # remove_milestone touches no slot (it changes existence and the fee)


def _resolve(terms: dict, on_date: str, known_as_of: Optional[str]) -> dict:
    """Every resolved value on on_date, regardless of shape."""
    _shape, clauses, _judgments = _validate_terms(terms)

    # slot -> [value, holder_is_locked, holder_change_order_id]; step 1: base, no holder.
    slots: Dict[str, list] = {}

    def base(slot: str, value: Any) -> None:
        slots[slot] = [value, False, None]

    for r in clauses.get("rate_card", {}).get("rates", []):
        base("rate:" + r["role"], r["rate"])
    if "billing_cap" in clauses:
        base("cap", clauses["billing_cap"]["amount"])
    names: Dict[str, str] = {}
    existing: List[str] = []
    for m in clauses.get("milestones", {}).get("items", []):
        names[m["id"]] = m.get("name")
        existing.append(m["id"])
        base("milestone_amount:" + m["id"], m["amount"])
        base("milestone_target:" + m["id"], m.get("target_date"))
    if "retainer" in clauses:
        base("monthly_fee", clauses["retainer"]["monthly_fee"])
        base("included_hours_q", clauses["retainer"]["included_hours_q"])
    if "rollover" in clauses:
        base("rollover_limit", clauses["rollover"].get("limit_hours_q"))
    if "true_up" in clauses:
        base("overage_rate", clauses["true_up"].get("overage_rate"))
    base("end_date", terms["end_date"])

    fee = clauses["fixed_fee"]["total"] if "fixed_fee" in clauses else None
    holdback = clauses["holdback"]["amount"] if "holdback" in clauses else 0

    # Step 3: apply ops in order, honouring locks.
    for co in _ordered_change_orders(terms, on_date, known_as_of):
        for op in co.get("ops", []):
            for slot, value in _op_slot_values(op):
                cur = slots.get(slot)
                if cur is not None and cur[1] and op.get("overrides") != cur[2]:
                    continue  # held by a locked op and not expressly overridden
                slots[slot] = [value, bool(op.get("locked")), co["id"]]
            kind = op["op"]
            if kind == "add_scope_fixed":
                mid = op["milestone"]["id"]
                names[mid] = op["milestone"].get("name")
                if mid not in existing:
                    existing.append(mid)
                if fee is not None:
                    fee += op.get("fee_increase", 0)
                holdback += op.get("holdback_increase", 0)
            elif kind == "remove_milestone":
                mid = op["id"]
                if mid in existing:  # A6
                    existing.remove(mid)
                    if fee is not None:
                        fee -= slots["milestone_amount:" + mid][0]

    rates = {s[5:]: v[0] for s, v in slots.items() if s.startswith("rate:")}
    milestones = {}
    for mid in existing:
        milestones[mid] = {
            "name": names.get(mid),
            "amount": slots["milestone_amount:" + mid][0],
            "target_date": slots.get("milestone_target:" + mid, [None])[0],
        }

    def val(slot: str) -> Any:
        return slots[slot][0] if slot in slots else None

    return {
        "fee": fee,
        "holdback": holdback,
        "milestones": milestones,
        "rates": rates,
        "cap": val("cap"),
        "monthly_fee": val("monthly_fee"),
        "included_hours_q": val("included_hours_q"),
        "rollover_limit": val("rollover_limit"),
        "overage_rate": val("overage_rate"),
        "end_date": val("end_date"),
    }


def terms_in_effect(terms: dict, on_date: str, known_as_of: str = None) -> dict:
    """Resolved terms on a date, using only change orders signed on or before
    known_as_of (default: all). Returns keys that apply to the shape:
    fee, holdback, milestones {id: {name, amount, target_date}}, rates {role: rate},
    cap, monthly_fee, included_hours_q, rollover_limit, overage_rate, end_date."""
    shape = _validate_terms(terms)[0]
    full = _resolve(terms, on_date, known_as_of)
    return {k: full[k] for k in _SHAPE_KEYS[shape]}


# ---------------------------------------------------------------------------
# Ledger builder: collects events and lines, then sorts and assigns ids
# ---------------------------------------------------------------------------

class _Ledger:
    def __init__(self) -> None:
        self.events: List[dict] = []
        self.lines: List[dict] = []

    def event(self, date: str, rank: int, key: str, items: List[dict]) -> dict:
        ev = {"date": date, "_sort": (date, rank, key), "items": items}
        self.events.append(ev)
        return ev

    def line(self, period: str, amount: int, source: dict, sort: tuple, event: Optional[dict] = None) -> None:
        self.lines.append({"period": period, "amount": amount, "source": source,
                           "_sort": (period,) + sort, "_event": event})

    def finish(self) -> dict:
        events = sorted(self.events, key=lambda e: e["_sort"])
        out_events = []
        item_no = 0
        for n, ev in enumerate(events, 1):
            ev["id"] = "BE-%04d" % n
            items = []
            for it in ev["items"]:
                item_no += 1
                items.append(dict([("id", "BEI-%04d" % item_no)] + list(it.items())))
            out_events.append({"id": ev["id"], "date": ev["date"], "items": items})
        out_lines = []
        for n, ln in enumerate(sorted(self.lines, key=lambda l: l["_sort"]), 1):
            source = dict(ln["source"])
            if ln["_event"] is not None:
                source["billing_event"] = ln["_event"]["id"]
            out_lines.append({"id": "RT-%04d" % n, "period": ln["period"],
                              "amount": ln["amount"], "source": source})
        return {"schema": "ledger/1", "billing_events": out_events, "recognition": out_lines}


def _misc(component: str, amount: int, **extra: Any) -> dict:
    item = {"category": "Miscellaneous Adjustment", "component": component, "amount": amount}
    item.update(extra)
    return item


# ---------------------------------------------------------------------------
# Context shared by the rule families
# ---------------------------------------------------------------------------

class _Context:
    def __init__(self, terms: dict, history: dict) -> None:
        self.terms = terms
        self.history = history
        self.shape, self.clauses, self.judgments = _validate_terms(terms)
        self._cache: Dict[str, dict] = {}
        self.final = self.at(_FAR_FUTURE)  # every change order applied
        self.assignments = {a["id"]: a for a in history.get("assignments", [])}
        # SEMANTICS 3: only Approved, billable timecards count anywhere.
        self.timecards = [tc for tc in history.get("timecards", [])
                          if tc.get("status") == "Approved" and tc.get("billable") is True]
        # Granted determinations, by judgment kind, as (date, determination, clause).
        self.granted: Dict[str, List[Tuple[str, dict, dict]]] = {k: [] for k in JUDGMENT_KINDS}
        for det in history.get("determinations", []):
            clause = self.judgments.get(det.get("judgment"))
            if clause is not None and det.get("granted") is True:  # A10
                self.granted[clause["kind"]].append((det["date"], det, clause))
        for k in self.granted:
            self.granted[k].sort(key=lambda t: (t[0], t[2]["id"]))

    def at(self, date: str) -> dict:
        if date not in self._cache:
            self._cache[date] = _resolve(self.terms, date, None)
        return self._cache[date]

    def role_of(self, tc: dict) -> str:
        a = self.assignments.get(tc.get("assignment"))
        if a is None:
            raise ValueError("timecard %s refers to unknown assignment %r" % (tc.get("id"), tc.get("assignment")))
        return a["role"]

    def worked_days(self) -> List[Tuple[str, str, str, int]]:
        """(work date, timecard id, role, quarter-hours) for every counting day with hours."""
        out = []
        for tc in self.timecards:
            role = self.role_of(tc)
            for i, h in enumerate(tc.get("hours_q", [])):
                if h > 0:
                    out.append((D.add_days(tc["week_start"], i), tc["id"], role, h))
        return sorted(out, key=lambda t: (t[0], t[1]))


# ---------------------------------------------------------------------------
# Section 3.1 (substantial_completion) and section 5: approvals
# ---------------------------------------------------------------------------

def _approval_dates(ctx: _Context) -> Dict[str, str]:
    """Effective approval date of each milestone: the earliest of its plain
    approval records and granted substantial_completion determinations, counting
    only dates on which the milestone exists (A4, A5)."""
    candidates: Dict[str, List[str]] = {}
    for ap in ctx.history.get("approvals", []):
        candidates.setdefault(ap["milestone"], []).append(ap["actual_date"])
    for date, _det, clause in ctx.granted["substantial_completion"]:
        candidates.setdefault(clause["milestone"], []).append(date)
    approved: Dict[str, str] = {}
    for mid, ds in candidates.items():
        for day in sorted(ds):
            if mid in ctx.at(day)["milestones"]:
                approved[mid] = day
                break
    return approved


def _final_acceptance(ctx: _Context, approved: Dict[str, str]) -> Optional[str]:
    """First date on which every milestone existing that date is approved (section 5).
    Candidate dates are approval dates and change-order effective dates (A7)."""
    candidates = set(approved.values())
    candidates.update(co["effective_date"] for co in ctx.terms.get("change_orders", []))
    for day in sorted(candidates):
        existing = ctx.at(day)["milestones"]
        if existing and all(mid in approved and approved[mid] <= day for mid in existing):
            return day
    return None


def _late_credit(ctx: _Context, amount: int, approved_on: str, target: Optional[str]) -> int:
    """Section 9.2 late_delivery_credit."""
    clause = ctx.clauses.get("late_delivery_credit")
    if clause is None or target is None:
        return 0
    days_late = D.days_between(target, approved_on) - clause.get("grace_days", 0)
    if days_late <= 0:
        return 0
    weeks = days_late // 7
    bp = min(weeks * clause["per_week_bp"], clause["cap_bp"])
    return (amount * bp) // 10000


def _fixed_price_rules(ctx: _Context, ledger: _Ledger) -> None:
    """Sections 5, 9.1, 9.2, 9.6: milestones, holdback, deposit, late credit, descope."""
    approved = _approval_dates(ctx)

    # 9.1 deposit: billed on agreement_date, never recognised.
    deposit = ctx.clauses.get("upfront_deposit")
    deposit_left = 0
    if deposit is not None:
        deposit_left = deposit["amount"]
        ledger.event(ctx.terms.get("agreement_date") or ctx.terms["start_date"], _RANK_DEPOSIT, "",
                     [_misc("deposit", deposit["amount"])])

    # 5: one event per approved milestone, in approval order (ties by milestone id).
    for mid, day in sorted(approved.items(), key=lambda kv: (kv[1], kv[0])):
        m = ctx.at(day)["milestones"][mid]
        net = m["amount"] - _late_credit(ctx, m["amount"], day, m["target_date"])  # 9.2, A15
        ledger.line(D.month_of(day), net, {"type": "milestone", "milestone": mid},
                    (day, _RANK_MILESTONE, mid))
        billed = net
        if deposit is not None:  # 9.1: credit the deposit, omit items reduced to zero
            credit = min(billed, deposit_left)
            deposit_left -= credit
            billed -= credit
            if credit > 0 and billed == 0:
                continue
        ledger.event(day, _RANK_MILESTONE, mid, [{"category": "Milestone", "milestone": mid, "amount": billed}])

    # 9.6 remove_milestone: descope WIP fee billed and recognised on the effective date.
    for co in ctx.terms.get("change_orders", []):
        for n, op in enumerate(co.get("ops", [])):
            if op["op"] != "remove_milestone":
                continue
            day = co["effective_date"]
            key = "%s#%03d" % (co["id"], n)
            ledger.event(day, _RANK_DESCOPE, key, [_misc("descope_wip", op["wip_fee"])])
            ledger.line(D.month_of(day), op["wip_fee"], {"type": "descope_wip", "change_order": co["id"]},
                        (day, _RANK_DESCOPE, key))

    # 5: holdback released on final acceptance, only with a holdback clause (A8).
    if "holdback" in ctx.clauses:
        fa = _final_acceptance(ctx, approved)
        if fa is not None:
            amount = ctx.at(fa)["holdback"]
            ledger.event(fa, _RANK_HOLDBACK, "", [_misc("holdback_release", amount)])
            ledger.line(D.month_of(fa), amount, {"type": "holdback"}, (fa, _RANK_HOLDBACK, ""))


# ---------------------------------------------------------------------------
# Section 6 (+ 3.1 reasonable_overrun, 8, 9.3, 9.4): time and materials
# ---------------------------------------------------------------------------

def _cap_on(ctx: _Context, day: str) -> Optional[int]:
    """Cap in effect on a date plus granted reasonable_overrun raises dated on or
    before it (3.1, A11). None means no cap."""
    cap = ctx.at(day)["cap"]
    if cap is None:
        return None
    for date, det, _clause in ctx.granted["reasonable_overrun"]:
        if date <= day:
            cap += det.get("amount", 0)
    return cap


def _tm_run_months(ctx: _Context, days: List[Tuple[str, str, str, int]]) -> List[str]:
    """Months with a billing run (section 6): start month through the latest of the
    final end month, the last timecard day's month and the last CO's effective month (A13)."""
    last = [ctx.final["end_date"]]
    for tc in ctx.timecards:
        last.append(D.add_days(tc["week_start"], 6))
    last.extend(co["effective_date"] for co in ctx.terms.get("change_orders", []))
    return D.months_between(ctx.terms["start_date"], max(last))


def _discounted(rate: int, discount_bp: int) -> int:
    """9.3: discounted rate rounded down to a whole dollar."""
    return (rate * (10000 - discount_bp) // 1000000) * 100


def _bill_run(ctx: _Context, run_date: str, pending: List[list], cap_room: Optional[int],
              state: Dict[str, int]) -> Tuple[List[Tuple[str, str, int, int]], Optional[int]]:
    """One billing run (section 6). `pending` holds [day, timecard, role, unbilled_q]
    in billing order and is updated in place. Returns the billed segments
    (day, timecard, hours_q, rate) and the cap room left."""
    vd = ctx.clauses.get("volume_discount")
    segments: List[Tuple[str, str, int, int]] = []
    for entry in pending:
        day, tc_id, role, _h = entry
        if day > run_date:
            break
        if entry[3] == 0:
            continue
        rates = ctx.at(day)["rates"]
        if role not in rates:
            raise ValueError("no rate for role %r on %s" % (role, day))
        base_rate = rates[role]
        stopped = False
        while entry[3] > 0:
            # 9.3: split the hours where the cumulative threshold is crossed.
            if vd is not None and state["billed_q"] >= vd["threshold_hours_q"]:
                rate, chunk = _discounted(base_rate, vd["discount_bp"]), entry[3]
            elif vd is not None:
                rate, chunk = base_rate, min(entry[3], vd["threshold_hours_q"] - state["billed_q"])
            else:
                rate, chunk = base_rate, entry[3]
            if cap_room is None or rate == 0:
                billable = chunk
            else:
                billable = min(chunk, max(0, (4 * cap_room) // rate))  # A12: never negative
            if billable > 0:
                segments.append((day, tc_id, billable, rate))
                entry[3] -= billable
                state["billed_q"] += billable
                if cap_room is not None:
                    cap_room -= amount_for(billable, rate)
            if billable < chunk:
                stopped = True  # section 6: stop the run
                break
        if stopped:
            break
    return segments, cap_room


def _timecard_items(segments: List[Tuple[str, str, int, int]]) -> List[dict]:
    """Section 6 items: one per timecard and run of consecutive billed days at one rate."""
    groups: List[dict] = []
    open_by_tc: Dict[str, dict] = {}
    for day, tc_id, hours, rate in segments:
        g = open_by_tc.get(tc_id)
        if g is not None and g["rate"] == rate and D.add_days(g["work_to"], 1) == day:
            g["work_to"] = day
            g["hours_q"] += hours
        else:
            g = {"timecard": tc_id, "work_from": day, "work_to": day, "hours_q": hours, "rate": rate}
            groups.append(g)
            open_by_tc[tc_id] = g
    groups.sort(key=lambda g: (g["work_from"], g["timecard"], g["rate"]))
    return [{"category": "Timecard", "timecard": g["timecard"], "work_from": g["work_from"],
             "work_to": g["work_to"], "hours_q": g["hours_q"], "rate": g["rate"],
             "amount": amount_for(g["hours_q"], g["rate"])} for g in groups]


def _time_and_materials_rules(ctx: _Context, ledger: _Ledger) -> None:
    """Sections 6, 8 (hours before tm_phase never billed), 9.3, 9.4."""
    days = ctx.worked_days()
    phase = ctx.clauses.get("tm_phase")
    if phase is not None:
        days = [t for t in days if t[0] >= phase["start_date"]]
    pending = [[day, tc, role, h] for day, tc, role, h in days]
    minimum = ctx.clauses.get("monthly_minimum")
    min_months = set(D.months_between(ctx.terms["start_date"], ctx.final["end_date"]))
    capped_total = 0  # Timecard items, plus minimum top-ups (9.4), in earlier events
    state = {"billed_q": 0}

    for month in _tm_run_months(ctx, days):
        run_date = D.month_end(month)
        cap = _cap_on(ctx, run_date)
        room = None if cap is None else cap - capped_total
        segments, room = _bill_run(ctx, run_date, pending, room, state)
        items = _timecard_items(segments)
        total = sum(it["amount"] for it in items)
        capped_total += total
        topup = 0
        if minimum is not None and month in min_months and total < minimum["amount"]:
            topup = minimum["amount"] - total
            if room is not None:
                topup = min(topup, max(0, room))
            if topup > 0:
                items.append(_misc("minimum_topup", topup))
                capped_total += topup
        if not items:
            continue  # section 6: a month with nothing billable has no event
        ev = ledger.event(run_date, _RANK_TM_RUN, "", items)
        if any(it["category"] == "Timecard" for it in items):  # section 6 revenue
            ledger.line(month, total, {"type": "timecard"}, (run_date, _RANK_TM_RUN, "a"), ev)
        if topup > 0:
            ledger.line(month, topup, {"type": "minimum_topup"}, (run_date, _RANK_TM_RUN, "b"), ev)


# ---------------------------------------------------------------------------
# Section 7 (+ 3.1 discretionary_rollover, 9.5): retainer
# ---------------------------------------------------------------------------

def _escalated_fee(fee: int, percent_bp: int, years: int) -> int:
    """9.5: fee × (1 + bp/10000)^years, rounded half-up to a whole dollar."""
    num = fee * (10000 + percent_bp) ** years
    den = (10000 ** years) * 100
    return ((2 * num + den) // (2 * den)) * 100


def _rollover_applies(ctx: _Context, month: str) -> bool:
    """3.1 discretionary_rollover: without such a clause rollover always applies;
    with one, only to months ending on or after a granted determination's date."""
    if not any(c["kind"] == "discretionary_rollover" for c in ctx.judgments.values()):
        return True
    end = D.month_end(month)
    return any(date <= end for date, _d, _c in ctx.granted["discretionary_rollover"])


def _quarters(months: List[str]) -> List[List[str]]:
    """Section 7: consecutive three-month blocks from the first month; the last may be shorter."""
    return [months[i:i + 3] for i in range(0, len(months), 3)]


def _monthly_sum_overage(ctx: _Context, quarters: List[List[str]], usage: Dict[str, int],
                         limited: bool, expires: bool) -> List[int]:
    """Section 7, basis monthly_sum: per-month bank; a quarter's overage is the sum."""
    out, bank = [], 0
    for q in quarters:
        q_over = 0
        for m in q:
            snap_first = ctx.at(D.month_start(m))
            available = snap_first["included_hours_q"] + bank
            used = usage.get(m, 0)
            q_over += max(0, used - available)
            if limited and _rollover_applies(ctx, m):
                limit = ctx.at(D.month_end(m))["rollover_limit"] or 0
                bank = min(limit, max(0, available - used))
            else:
                bank = 0
        if expires:
            bank = 0
        out.append(q_over)
    return out


def _quarter_net_overage(ctx: _Context, quarters: List[List[str]], usage: Dict[str, int],
                         limited: bool, expires: bool) -> List[int]:
    """Section 7, basis quarter_net: one bank per quarter."""
    out, bank = [], 0
    for q in quarters:
        included = sum(ctx.at(D.month_start(m))["included_hours_q"] for m in q)
        used = sum(usage.get(m, 0) for m in q)
        out.append(max(0, used - (included + bank)))
        if limited and not expires and _rollover_applies(ctx, q[-1]):  # A18
            limit = ctx.at(D.month_end(q[-1]))["rollover_limit"] or 0
            bank = min(limit, max(0, included + bank - used))
        else:
            bank = 0
    return out


def _retainer_rules(ctx: _Context, ledger: _Ledger) -> None:
    """Section 7 monthly fees and true-ups, with 9.5 annual escalator."""
    retainer = ctx.clauses["retainer"]
    months = D.months_between(ctx.terms["start_date"], ctx.final["end_date"])  # A16
    escalator = ctx.clauses.get("annual_escalator")
    advance = retainer.get("billing_timing") == "advance"
    first = D.month_index(months[0]) if months else 0

    for m in months:
        fee = ctx.at(D.month_start(m))["monthly_fee"]
        if escalator is not None:
            fee = _escalated_fee(fee, escalator["percent_bp"], (D.month_index(m) - first) // 12)
        day = D.month_start(m) if advance else D.month_end(m)
        ledger.event(day, _RANK_RETAINER_FEE, m, [_misc("retainer_fee", fee, month=m)])
        ledger.line(m, fee, {"type": "retainer_fee", "month": m}, (day, _RANK_RETAINER_FEE, m))

    true_up = ctx.clauses.get("true_up")
    if true_up is None or not months:
        return  # A19
    usage: Dict[str, int] = {}
    month_set = set(months)
    for day, _tc, _role, h in ctx.worked_days():
        if D.month_of(day) in month_set:  # A17
            usage[D.month_of(day)] = usage.get(D.month_of(day), 0) + h
    rollover = ctx.clauses.get("rollover") or {}
    limited = rollover.get("mode") == "limited"
    expires = bool(rollover.get("expires_at_quarter_end"))
    quarters = _quarters(months)
    if true_up.get("basis") == "quarter_net":
        overages = _quarter_net_overage(ctx, quarters, usage, limited, expires)
    elif true_up.get("basis") == "monthly_sum":
        overages = _monthly_sum_overage(ctx, quarters, usage, limited, expires)
    else:
        raise ValueError("unknown true_up basis %r" % (true_up.get("basis"),))

    for q, over in zip(quarters, overages):
        if over <= 0:
            continue
        q_end = D.month_end(q[-1])
        rate = ctx.at(q_end)["overage_rate"]
        amount = amount_for(over, rate)
        ledger.event(q_end, _RANK_TRUE_UP, q_end,
                     [_misc("true_up", amount, quarter_end=q_end, hours_q=over, rate=rate)])
        ledger.line(D.month_of(q_end), amount, {"type": "true_up", "quarter_end": q_end},
                    (q_end, _RANK_TRUE_UP, q_end))


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

_SHAPE_RULES: Dict[str, Tuple[Callable[[_Context, _Ledger], None], ...]] = {
    "fixed_price": (_fixed_price_rules,),
    "time_and_materials": (_time_and_materials_rules,),
    "retainer": (_retainer_rules,),
    "hybrid": (_fixed_price_rules, _time_and_materials_rules),  # section 8
}


def simulate(terms: dict, history: dict) -> dict:
    """The correct ledger (ledger/1) for the whole history."""
    ctx = _Context(terms, history or {})
    ledger = _Ledger()
    for rule in _SHAPE_RULES[ctx.shape]:
        rule(ctx, ledger)
    return ledger.finish()
