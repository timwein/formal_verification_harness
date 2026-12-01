"""Shared context for the invariant library.

`Ctx` is what the gate knows when it checks one action: the contract terms known
on the as-of date, the recorded facts, the ledger already posted, and the action.
It also states, as formulas, which term value is in effect on a date (the
change-order rules), so every invariant reads terms the same way.

This module must not import the ledger simulator. The two are compared, not shared.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from core import dates as D
from invariants.smt import And, Bool, BoolVal, E, If, IntVal, Model, Sum, evaluate, lift


class Obligation:
    """One thing the gate must prove about an action."""
    __slots__ = ("id", "invariant", "statement", "formula", "explain", "mode", "added", "prefer", "tier")

    def __init__(self, id: str, invariant: str, statement: str, formula: E,
                 explain: Callable[[Model], str], mode: str = "ledger", added: bool = False,
                 prefer: Optional[List[Tuple[E, int]]] = None, tier: Optional[str] = None) -> None:
        self.id, self.invariant, self.statement = id, invariant, statement
        self.formula, self.explain, self.mode, self.added = formula, explain, mode, added
        self.prefer = prefer or []
        # brief: restates the build brief's section 5.  added: a guard the library author added.
        # exact: requires that what is due is posted, in full, when due.
        self.tier = tier or ("added" if added else "brief")


def ordinal(s: str) -> int:
    return D.ordinal(s)


def slot_value(op: Dict[str, Any], slot: str) -> Optional[int]:
    """The value an op gives a slot, or None if the op does not touch it."""
    kind = op["op"]
    if kind == "set_rate":
        return op["rate"] if slot == "rate:" + op["role"] else None
    if kind == "set_cap":
        return op["amount"] if slot == "cap" else None
    if kind == "rebaseline":
        for row in op["milestones"]:
            if slot == "milestone_amount:" + row["id"] and "amount" in row:
                return row["amount"]
            if slot == "milestone_target:" + row["id"] and "target_date" in row:
                return ordinal(row["target_date"])
        return None
    if kind == "add_scope_fixed":
        m = op["milestone"]
        if slot == "milestone_amount:" + m["id"]:
            return m["amount"]
        if slot == "milestone_target:" + m["id"]:
            return ordinal(m["target_date"])
        return None
    if kind == "set_retainer":
        if slot == "monthly_fee" and "monthly_fee" in op:
            return op["monthly_fee"]
        if slot == "included_hours_q" and "included_hours_q" in op:
            return op["included_hours_q"]
        return None
    if kind == "set_rollover_limit":
        return op["limit_hours_q"] if slot == "rollover_limit" else None
    if kind == "set_overage_rate":
        return op["overage_rate"] if slot == "overage_rate" else None
    if kind == "extend_term":
        return ordinal(op["end_date"]) if slot == "end_date" else None
    return None


class Ctx:
    def __init__(self, terms: Dict[str, Any], history: Dict[str, Any], ledger: Dict[str, Any],
                 action: Dict[str, Any]) -> None:
        self.terms, self.history, self.prior, self.action = terms, history, ledger or {}, action
        self.shape: str = terms["shape"]
        self.as_of: str = action["as_of"]
        self.as_of_day: int = ordinal(self.as_of)
        self.clause: Dict[str, Dict[str, Any]] = {c["type"]: c for c in terms["clauses"] if c["type"] != "judgment"}
        self.judgment_clauses = [c for c in terms["clauses"] if c["type"] == "judgment"]
        known = [co for co in terms.get("change_orders", []) if co["signed_date"] <= self.as_of]
        self.proposed: Optional[Dict[str, Any]] = action.get("change_order")
        self.cos = sorted(known + ([self.proposed] if self.proposed else []),
                          key=lambda c: (c["effective_date"], c["signed_date"], c["id"]))
        self.assume: List[E] = []          # constraints that define the admissible futures
        self.notes: List[str] = []         # the same assumptions, in English, for the certificate
        self.free_judgments: Dict[str, Dict[str, Any]] = {}   # variable name -> {id, kind, question}
        self.samplers: List[Callable[[Any], Dict[str, Any]]] = []  # draw one admissible future (used without Z3)
        self._facts()
        self._judgments()
        self._ledger()

    # ------------------------------------------------------------------ facts
    def _facts(self) -> None:
        h = self.history
        self.approval: Dict[str, str] = {}
        for r in h.get("approvals", []):
            if r["actual_date"] <= self.as_of:
                cur = self.approval.get(r["milestone"])
                if cur is None or r["actual_date"] < cur:
                    self.approval[r["milestone"]] = r["actual_date"]
        self.claims = {r["milestone"]: r for r in h.get("claims", []) if r["claimed_date"] <= self.as_of}
        self.dets = [r for r in h.get("determinations", []) if r["date"] <= self.as_of]
        plan = (self.action.get("plan") or {}).get("assignments")
        self.assignments: Dict[str, Dict[str, Any]] = {a["id"]: a for a in h.get("assignments", [])}
        self.planned_assignments: List[Dict[str, Any]] = plan if plan is not None else list(h.get("assignments", []))
        self.timecards: Dict[str, Dict[str, Any]] = {t["id"]: t for t in h.get("timecards", [])}

    def tc_counts(self, tc: Dict[str, Any]) -> bool:
        return tc.get("status") == "Approved" and tc.get("billable") is True

    def tc_days(self, tc: Dict[str, Any]) -> List[Tuple[str, int]]:
        """(date, quarter-hours) for days worked on or before the as-of date."""
        out = []
        for i, q in enumerate(tc["hours_q"]):
            day = D.add_days(tc["week_start"], i)
            if q > 0 and day <= self.as_of:
                out.append((day, q))
        return out

    def tc_role(self, tc: Dict[str, Any]) -> Optional[str]:
        a = self.assignments.get(tc["assignment"])
        return a["role"] if a else None

    # -------------------------------------------------------------- judgments
    def _judgments(self) -> None:
        self.pending_completion: Dict[str, E] = {}     # milestone -> free Bool
        self.overrun_grants: List[Tuple[int, int]] = []
        self.overrun_free: Optional[E] = None
        self.rollover_gate: Callable[[int], E] = lambda month_end_day: BoolVal(True)
        for c in self.judgment_clauses:
            jid, kind = c["id"], c["kind"]
            dets = [r for r in self.dets if r["judgment"] == jid]
            granted = [r for r in dets if r.get("granted") is True]
            if kind == "substantial_completion":
                m = c["milestone"]
                if granted:
                    first = min(r["date"] for r in granted)
                    if m not in self.approval or first < self.approval[m]:
                        self.approval[m] = first
                elif m not in self.approval and m in self.claims and not dets:
                    v = self._free(jid, kind, "Is milestone %s substantially complete, as claimed on %s?"
                                   % (m, self.claims[m]["claimed_date"]))
                    self.pending_completion[m] = v
            elif kind == "reasonable_overrun":
                self.overrun_grants = [(ordinal(r["date"]), int(r.get("amount", 0))) for r in granted]
                if not dets:
                    self.overrun_free = self._free(jid, kind, "Is billing above the cap a reasonable overrun "
                                                               "under the contract?")
            elif kind == "discretionary_rollover":
                if granted:
                    start = ordinal(min(r["date"] for r in granted))
                    self.rollover_gate = lambda month_end_day, s=start: BoolVal(month_end_day >= s)
                elif dets:
                    self.rollover_gate = lambda month_end_day: BoolVal(False)
                else:
                    v = self._free(jid, kind, "Does the client permit unused hours to be carried forward?")
                    self.rollover_gate = lambda month_end_day, v=v: v

    def _free(self, jid: str, kind: str, question: str) -> E:
        name = "judgment_%s" % jid
        self.free_judgments[name] = {"id": jid, "kind": kind, "question": question}
        return Bool(name)

    # ----------------------------------------------------------------- ledger
    def _ledger(self) -> None:
        post = self.action.get("post") or {}
        self.items: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        for new, src in ((False, self.prior), (True, post)):
            for ev in src.get("billing_events", []):
                self.events.append({"e": ev, "new": new, "day": ordinal(ev["date"])})
                for it in ev.get("items", []):
                    self.items.append({"e": ev, "i": it, "new": new, "day": ordinal(ev["date"])})
        self.lines: List[Dict[str, Any]] = []
        for new, src in ((False, self.prior), (True, post)):
            for ln in src.get("recognition", []):
                self.lines.append({"l": ln, "new": new, "p": D.month_index(ln["period"])})
        self.line_by_id = {r["l"]["id"]: r["l"] for r in self.lines}
        self.event_by_id = {r["e"]["id"]: r["e"] for r in self.events}
        self.schedule: List[Dict[str, Any]] = list(self.action.get("schedule") or [])

    def stream(self, line: Dict[str, Any]) -> Tuple[Any, ...]:
        """What a recognition line is revenue for. A reversal belongs to the line it reverses."""
        s = line["source"]
        t = s.get("type")
        if t == "reversal":
            ref = self.line_by_id.get(s.get("reverses"))
            if ref is None or ref["source"].get("type") == "reversal":
                return ("unknown",)
            return self.stream(ref)
        if t == "milestone":
            return ("milestone", s.get("milestone"))
        if t == "holdback":
            return ("holdback",)
        if t == "timecard":
            return ("timecard",)
        if t == "retainer_fee":
            return ("retainer_fee", s.get("month"))
        if t == "true_up":
            return ("true_up", (s.get("quarter_end") or "")[:7])   # a date or a month; compared by month
        return ("other", t)

    def lines_of(self, *stream: Any) -> List[Dict[str, Any]]:
        return [r for r in self.lines if self.stream(r["l"]) == tuple(stream)]

    def items_of(self, category: str, **match: Any) -> List[Dict[str, Any]]:
        return [r for r in self.items if r["i"].get("category") == category
                and all(r["i"].get(k) == v for k, v in match.items())]

    # ------------------------------------------------- terms in effect on a day
    def taking_ops(self, slot: str) -> List[Tuple[int, int, str]]:
        """(effective day, value, change order id) for each op that takes effect on a slot.
        Because change orders are ordered by effective date, whether a locked earlier op
        blocks a later one does not depend on the day asked about."""
        out: List[Tuple[int, int, str]] = []
        locked, holder = False, None
        for co in self.cos:
            for op in co["ops"]:
                v = slot_value(op, slot)
                if v is None:
                    continue
                if locked and op.get("overrides") != holder:
                    continue
                out.append((ordinal(co["effective_date"]), v, co["id"]))
                locked, holder = bool(op.get("locked")), co["id"]
        return out

    def slot(self, slot: str, base: int, day: Any) -> E:
        expr: E = IntVal(base)
        d = lift(day)
        for eff, v, _ in self.taking_ops(slot):
            expr = If(d >= eff, IntVal(v), expr)
        return expr

    def holder(self, slot: str, day: int) -> Optional[str]:
        """Id of the change order whose value is in effect on a day (None: the base contract)."""
        cur = None
        for eff, _, co in self.taking_ops(slot):
            if day >= eff:
                cur = co
        return cur

    def co(self, co_id: Optional[str]) -> Optional[Dict[str, Any]]:
        for c in self.cos:
            if c["id"] == co_id:
                return c
        return None

    def py(self, e: Any) -> Any:
        """Value of a formula that has no unknowns."""
        return evaluate(lift(e), {})

    # fixed price
    def added_milestones(self) -> List[Tuple[Dict[str, Any], int]]:
        out = []
        for co in self.cos:
            for op in co["ops"]:
                if op["op"] == "add_scope_fixed":
                    out.append((op, ordinal(co["effective_date"])))
        return out

    def milestone_ids(self) -> List[str]:
        base = [m["id"] for m in self.clause.get("milestones", {}).get("items", [])]
        return base + [op["milestone"]["id"] for op, _ in self.added_milestones() if op["milestone"]["id"] not in base]

    def milestone_base(self, m: str) -> Optional[Dict[str, Any]]:
        for it in self.clause.get("milestones", {}).get("items", []):
            if it["id"] == m:
                return it
        for op, _ in self.added_milestones():
            if op["milestone"]["id"] == m:
                return op["milestone"]
        return None

    def exists(self, m: str, day: Any) -> E:
        for it in self.clause.get("milestones", {}).get("items", []):
            if it["id"] == m:
                return BoolVal(True)
        for op, eff in self.added_milestones():
            if op["milestone"]["id"] == m:
                return lift(day) >= eff
        return BoolVal(False)

    def m_amount(self, m: str, day: Any) -> E:
        base = self.milestone_base(m)
        return self.slot("milestone_amount:" + m, base["amount"] if base else 0, day)

    def fee(self, day: Any) -> E:
        d = lift(day)
        base = self.clause.get("fixed_fee", {}).get("total", 0)
        return Sum([IntVal(base)] + [If(d >= eff, IntVal(op["fee_increase"]), IntVal(0))
                                     for op, eff in self.added_milestones()])

    def holdback(self, day: Any) -> E:
        d = lift(day)
        base = self.clause.get("holdback", {}).get("amount", 0)
        return Sum([IntVal(base)] + [If(d >= eff, IntVal(op.get("holdback_increase", 0)), IntVal(0))
                                     for op, eff in self.added_milestones()])

    def approved_by(self, m: str, day: int) -> E:
        """Is milestone m approved on or before a (known) day?"""
        a = self.approval.get(m)
        if a is not None:
            return IntVal(ordinal(a)) <= IntVal(day)
        if m in self.pending_completion:
            return And(self.pending_completion[m], IntVal(self.as_of_day) <= IntVal(day))
        return BoolVal(False)

    def approval_day(self, m: str) -> Optional[int]:
        """Day the milestone's amount is fixed: its approval, or today if approval awaits a judgment."""
        if m in self.approval:
            return ordinal(self.approval[m])
        if m in self.pending_completion:
            return self.as_of_day
        return None

    # time and materials
    def roles(self) -> List[str]:
        base = [r["role"] for r in self.clause.get("rate_card", {}).get("rates", [])]
        for co in self.cos:
            for op in co["ops"]:
                if op["op"] == "set_rate" and op["role"] not in base:
                    base.append(op["role"])
        return base

    def rate(self, role: str, day: Any) -> E:
        base = 0
        for r in self.clause.get("rate_card", {}).get("rates", []):
            if r["role"] == role:
                base = r["rate"]
        return self.slot("rate:" + role, base, day)

    @property
    def has_cap(self) -> bool:
        """A time-and-materials contract need not have a cap. Without one there is nothing to stay under."""
        return "billing_cap" in self.clause

    def cap(self, day: Any) -> E:
        d = lift(day)
        base = self.slot("cap", self.clause.get("billing_cap", {}).get("amount", 0), day)
        return Sum([base] + [If(d >= g, IntVal(amt), IntVal(0)) for g, amt in self.overrun_grants])

    # retainer
    def monthly_fee(self, day: Any) -> E:
        return self.slot("monthly_fee", self.clause.get("retainer", {}).get("monthly_fee", 0), day)

    def included(self, day: Any) -> E:
        return self.slot("included_hours_q", self.clause.get("retainer", {}).get("included_hours_q", 0), day)

    def rollover_limit(self, day: Any) -> E:
        return self.slot("rollover_limit", self.clause.get("rollover", {}).get("limit_hours_q", 0), day)

    def overage_rate(self, day: Any) -> E:
        return self.slot("overage_rate", self.clause.get("true_up", {}).get("overage_rate", 0), day)

    def end_date(self) -> str:
        """End date after every known (and proposed) change order."""
        day = ordinal(self.terms["end_date"])
        for _, v, _ in self.taking_ops("end_date"):
            day = v
        return D.from_ordinal(day)

    def term_months(self) -> List[str]:
        return D.months_between(self.terms["start_date"], self.end_date())
