"""Rules for a proposed change order (the PSA record is a Change Request).

  CR-1  An amendment applies only from its effective date: a proposal cannot take effect before it is made.
  CR-2  Each operation is well formed against the contract as it stands (added by the library author).

That the amended contract still satisfies every shape invariant (for example, milestone
amounts plus holdback equal the fee after the change) is checked by the shape modules,
which read terms with the proposal applied. Precedence between amendments, including
locked terms, is part of how every invariant reads a term (base.Ctx.taking_ops).
"""
from __future__ import annotations

from typing import Any, Dict, List

from core import dates as D
from core.units import usd
from invariants.base import Ctx, Obligation, ordinal
from invariants.smt import And, BoolVal, Eq, IntVal, Model, Sum


def _no(text: str, oid: str, statement: str) -> Obligation:
    return Obligation(oid, "CR-2", statement, BoolVal(False), lambda model, text=text: text, added=True)


def proposal(ctx: Ctx) -> List[Obligation]:
    co = ctx.proposed
    if not co:
        return []
    obs: List[Obligation] = []
    eff = co["effective_date"]
    obs.append(Obligation("CR-1[%s]" % co["id"], "CR-1",
                          "Change Order %s takes effect no earlier than the date it is proposed." % co["id"],
                          And(BoolVal(eff >= ctx.as_of), BoolVal(co.get("signed_date", ctx.as_of) <= eff)),
                          lambda model: "Change Order %s is proposed on %s with an effective date of %s. An amendment applies "
                          "only from its effective date, so it cannot reach back before it is signed." % (
                              co["id"], D.long_date(ctx.as_of), D.long_date(eff))))
    prior_ctx_cos = [c for c in ctx.cos if c is not co]
    ids_before = [m["id"] for m in ctx.clause.get("milestones", {}).get("items", [])]
    for c in prior_ctx_cos:
        ids_before += [op["milestone"]["id"] for op in c["ops"] if op["op"] == "add_scope_fixed"]
    for n, op in enumerate(co["ops"]):
        oid = "CR-2[%s.%d]" % (co["id"], n + 1)
        kind = op["op"]
        if kind == "rebaseline":
            for row in op["milestones"]:
                m = row["id"]
                if m not in ids_before:
                    obs.append(_no("Change Order %s re-baselines milestone %s, which is not in the contract." % (co["id"], m),
                                   oid, "A re-baseline names existing milestones."))
                elif m in ctx.approval:
                    obs.append(_no("Change Order %s re-baselines milestone %s, which was already approved on %s. An approved "
                                   "milestone's amount and date are final." % (co["id"], m, D.long_date(ctx.approval[m])),
                                   oid, "A re-baseline touches only milestones not yet approved."))
                elif row.get("amount", 1) <= 0 or ("target_date" in row and row["target_date"] < eff):
                    obs.append(_no("Change Order %s gives milestone %s a non-positive amount or a target date before the "
                                   "change takes effect." % (co["id"], m), oid, "Re-baselined values are valid."))
        elif kind == "add_scope_fixed":
            m = op["milestone"]
            ok = (m["id"] not in ids_before and m["amount"] > 0 and op.get("holdback_increase", 0) >= 0
                  and op["fee_increase"] == m["amount"] + op.get("holdback_increase", 0) and m["target_date"] >= eff)
            obs.append(Obligation(oid, "CR-2", "Added scope is a new milestone whose amount plus holdback equals the fee increase.",
                                  BoolVal(ok),
                                  lambda model, op=op, m=m: "Change Order %s adds milestone %s for %s with a holdback increase of %s, "
                                  "but raises the fee by %s%s." % (
                                      co["id"], m["id"], usd(m["amount"]), usd(op.get("holdback_increase", 0)), usd(op["fee_increase"]),
                                      " (the milestone id is already in use)" if m["id"] in ids_before else ""),
                                  added=True))
        elif kind == "set_rate":
            if op["rate"] <= 0 or op["rate"] % 100:
                obs.append(_no("Change Order %s sets a rate of %s for %s, which is not a valid whole-dollar rate." % (
                    co["id"], usd(op["rate"]), op["role"]), oid, "A rate is a positive whole-dollar amount."))
        elif kind == "set_cap":
            billed = sum(x["i"]["amount"] for x in ctx.items_of("Timecard"))
            if op["amount"] < billed:
                obs.append(_no("Change Order %s sets the billing cap to %s, below the %s already billed." % (
                    co["id"], usd(op["amount"]), usd(billed)), oid, "A cap is not set below what has been billed."))
        elif kind == "set_retainer":
            if op.get("monthly_fee", 1) <= 0 or op.get("included_hours_q", 0) < 0:
                obs.append(_no("Change Order %s sets a non-positive monthly fee or negative included hours." % co["id"],
                               oid, "Retainer values are valid."))
        elif kind == "extend_term":
            cur = ctx.terms["end_date"]
            for c in prior_ctx_cos:
                for o in c["ops"]:
                    if o["op"] == "extend_term":
                        cur = o["end_date"]
            if op["end_date"] < cur:
                obs.append(_no("Change Order %s moves the end date back to %s from %s." % (
                    co["id"], D.long_date(op["end_date"]), D.long_date(cur)), oid, "A term extension does not shorten the term."))
    return obs
