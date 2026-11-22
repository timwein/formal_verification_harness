"""Accounting identities that hold for every contract shape.

  SH-1  Total recognised revenue equals total contract value over the life of the contract.
  SH-2  No negative recognition in any period, except an explicit, reasoned reversal.
  SH-3  Billed amounts never exceed the contract value or the cap without an approved change order.

SH-1 and SH-3 need each shape's notion of contract value, so their instances are
built in the shape modules. SH-2 is the same everywhere and lives here.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core import dates as D
from core.units import usd
from invariants.base import Ctx, Obligation
from invariants.smt import And, BoolVal, IntVal, Model, Sum


def ledger(ctx: Ctx) -> List[Obligation]:
    obs: List[Obligation] = []
    for r in ctx.lines:
        if not r["new"]:
            continue
        ln = r["l"]
        src = ln["source"]
        if src.get("type") != "reversal":
            obs.append(Obligation("SH-2[%s]" % ln["id"], "SH-2", "Recognition line %s is not negative." % ln["id"],
                                  IntVal(ln["amount"]) >= 0,
                                  lambda model, ln=ln: "Recognition line %s recognises %s in %s. A negative amount is allowed "
                                  "only as an explicit reversal of an earlier line, with a reason." % (
                                      ln["id"], usd(ln["amount"]), D.month_label(ln["period"]))))
            continue
        ref = ctx.line_by_id.get(src.get("reverses"))
        reason = (src.get("reason") or "").strip()
        valid_ref = ref is not None and ref is not ln and ref["source"].get("type") != "reversal" and ref["period"] <= ln["period"]
        undone = Sum([IntVal(-x["l"]["amount"]) for x in ctx.lines
                      if x["l"]["source"].get("type") == "reversal" and x["l"]["source"].get("reverses") == src.get("reverses")])
        ok = And(BoolVal(valid_ref), BoolVal(bool(reason)), IntVal(ln["amount"]) < 0,
                 undone <= (ref["amount"] if valid_ref else 0))

        def explain(model: Model, ln: Dict[str, Any] = ln, ref: Any = ref, reason: str = reason, valid_ref: bool = valid_ref,
                    undone: Any = undone) -> str:
            head = "Recognition line %s is a reversal of %s" % (ln["id"], usd(-ln["amount"]))
            if not valid_ref:
                return head + ", but it does not point to an earlier, non-reversal recognition line."
            if not reason:
                return head + " of line %s, but gives no reason." % ref["id"]
            if ln["amount"] >= 0:
                return head + ", but its amount is not negative."
            return head + " of line %s. Reversals of that line now total %s, more than the %s it recognised." % (
                ref["id"], usd(model.val(undone)), usd(ref["amount"]))
        obs.append(Obligation("SH-2[%s]" % ln["id"], "SH-2",
                              "Reversal %s names an earlier line, gives a reason, and does not undo more than was recognised." % ln["id"],
                              ok, explain))
    return obs
