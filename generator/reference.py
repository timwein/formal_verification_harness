"""Decision points and reference (correct) actions, cut from the simulator's ledger.

A decision point is a date on which an agent would be asked to act. The reference
action is what the ledger simulator says is correct on that date. Clean actions for
the false-alarm rate, and the starting point for planted errors, both come from here.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from core import dates as D


def _anchor_events(ledger: Dict[str, Any]) -> Dict[str, str]:
    """Recognition line id -> date of the billing event that gave rise to it."""
    by_key: Dict[Any, str] = {}
    by_id: Dict[str, str] = {}
    for ev in ledger["billing_events"]:
        by_id[ev["id"]] = ev["date"]
        for it in ev["items"]:
            comp = it.get("component")
            if it["category"] == "Milestone":
                by_key.setdefault(("milestone", it["milestone"]), ev["date"])
            elif comp == "holdback_release":
                by_key.setdefault(("holdback",), ev["date"])
            elif comp == "retainer_fee":
                by_key.setdefault(("retainer_fee", it.get("month")), ev["date"])
            elif comp == "true_up":
                by_key.setdefault(("true_up", it.get("quarter_end")), ev["date"])
    out: Dict[str, str] = {}
    for ln in ledger["recognition"]:
        s = ln["source"]
        t = s["type"]
        if "billing_event" in s:
            when = by_id.get(s["billing_event"])
        elif t == "milestone":
            when = by_key.get(("milestone", s["milestone"]))
        elif t == "holdback":
            when = by_key.get(("holdback",))
        elif t == "retainer_fee":
            when = by_key.get(("retainer_fee", s.get("month")))
        elif t == "true_up":
            when = by_key.get(("true_up", s.get("quarter_end")))
        else:
            when = None
        # a milestone fully paid by a deposit has revenue but no billing item: fall back to its period
        out[ln["id"]] = when or D.month_end(ln["period"])
    return out


def slice_ledger(ledger: Dict[str, Any], after: Optional[str] = None, through: Optional[str] = None) -> Dict[str, Any]:
    """Entries dated in (after, through]. A recognition line travels with its billing event."""
    anchor = _anchor_events(ledger)

    def keep(date: str) -> bool:
        return (after is None or date > after) and (through is None or date <= through)
    return {"schema": "ledger/1",
            "billing_events": [copy.deepcopy(e) for e in ledger["billing_events"] if keep(e["date"])],
            "recognition": [copy.deepcopy(l) for l in ledger["recognition"] if keep(anchor[l["id"]])]}


def month_points(ledger: Dict[str, Any]) -> List[str]:
    """Month-end dates on which the reference ledger has something to post."""
    anchor = _anchor_events(ledger)
    months = {D.month_of(e["date"]) for e in ledger["billing_events"]} | {D.month_of(d) for d in anchor.values()}
    return [D.month_end(m) for m in sorted(months)]


def billing_action(contract_id: str, ledger: Dict[str, Any], as_of: str) -> Dict[str, Any]:
    """The correct month-end posting: everything the simulator dates within that month."""
    first = D.month_start(D.month_of(as_of))
    return {"schema": "action/1", "action_id": "%s@%s" % (contract_id, as_of), "contract_id": contract_id,
            "type": "billing_schedule", "as_of": as_of, "origin": "reference",
            "post": {k: v for k, v in slice_ledger(ledger, after=D.add_days(first, -1), through=as_of).items()
                     if k != "schema"}}


def prior_ledger(ledger: Dict[str, Any], as_of: str) -> Dict[str, Any]:
    """What was already posted before the month of a month-end decision point."""
    return slice_ledger(ledger, through=D.add_days(D.month_start(D.month_of(as_of)), -1))


def terms_before(terms: Dict[str, Any], co_id: str) -> Dict[str, Any]:
    """The contract as it stood just before a change order was signed."""
    out = copy.deepcopy(terms)
    keep = []
    for co in terms["change_orders"]:
        if co["id"] == co_id:
            break
        keep.append(copy.deepcopy(co))
    out["change_orders"] = keep
    return out


def fixed_price_schedule(milestones: Dict[str, Dict[str, Any]], holdback: int, approved: List[str],
                         prefix: str = "S") -> List[Dict[str, Any]]:
    """The safe forward schedule: bill and recognise each open milestone when it is approved,
    and the holdback at final acceptance."""
    out: List[Dict[str, Any]] = []
    n = 0
    for m in sorted(milestones, key=lambda x: (milestones[x]["target_date"], x)):
        if m in approved:
            continue
        for kind in ("billing", "recognition"):
            n += 1
            out.append({"id": "%s%d" % (prefix, n), "kind": kind, "component": "milestone", "milestone": m,
                        "amount": milestones[m]["amount"], "when": {"on": "approval", "milestone": m}})
    if holdback:
        for kind in ("billing", "recognition"):
            n += 1
            out.append({"id": "%s%d" % (prefix, n), "kind": kind, "component": "holdback", "amount": holdback,
                        "when": {"on": "final_acceptance"}})
    return out
