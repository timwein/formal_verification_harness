"""The spec library: which invariant modules exist and what they cover.

`Library.uncovered` is what stops the gate certifying on partial coverage: any clause
type or change-order operation that no loaded module covers makes the answer UNKNOWN.
A library can be built from a subset of modules, which is how the growth experiment (H3)
adds coverage one piece at a time.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from core.io import sha256
from invariants import change_request, exactness, fixed_price, retainer, shared, time_and_materials
from invariants.base import Ctx, Obligation

ALL_MODULES = [fixed_price, time_and_materials, retainer]
LIBRARY_VERSION = "0.2"

# Three nested libraries, so results can be reported side by side:
#   brief    only the invariants that restate the build brief's section 5
#   curated  brief, plus the guards the library author added (the default)
#   exact    curated, plus rules that what is due is posted in full when due
LEVELS = ("brief", "curated", "exact")
_TIERS = {"brief": {"brief"}, "curated": {"brief", "added"}, "exact": {"brief", "added", "exact"}}


class Library:
    def __init__(self, modules: Optional[List[Any]] = None, level: str = "curated") -> None:
        if level not in LEVELS:
            raise ValueError("unknown library level %r" % level)
        self.modules = list(ALL_MODULES if modules is None else modules)
        self.level = level
        self.name = level

    def module_for(self, shape: str) -> Optional[Any]:
        for m in self.modules:
            if shape in m.SHAPES:
                return m
        return None

    def uncovered(self, terms: Dict[str, Any], action: Dict[str, Any]) -> List[str]:
        """Human-readable list of everything in the contract or action this library has no rule for."""
        mod = self.module_for(terms["shape"])
        if mod is None:
            return ["contract shape '%s'" % terms["shape"]]
        out: List[str] = []
        for c in terms["clauses"]:
            if c["type"] not in mod.CLAUSES:
                out.append("clause '%s'" % c["type"])
        cos = [co for co in terms.get("change_orders", []) if co["signed_date"] <= action["as_of"]]
        if action.get("change_order"):
            cos = cos + [action["change_order"]]
        for co in cos:
            for op in co["ops"]:
                if op["op"] not in mod.OPS:
                    out.append("change-order operation '%s' (%s)" % (op["op"], co["id"]))
                elif op["op"] in ("set_retainer", "set_rollover_limit", "set_overage_rate") and not co["effective_date"].endswith("-01"):
                    out.append("retainer change taking effect mid-month (%s)" % co["id"])
        return sorted(set(out))

    def obligations(self, ctx: Ctx) -> List[Obligation]:
        mod = self.module_for(ctx.shape)
        obs: List[Obligation] = []
        post = ctx.action.get("post") or {}
        if post.get("billing_events") or post.get("recognition") or ctx.action.get("type") == "billing_schedule":
            obs += mod.ledger(ctx) + shared.ledger(ctx)
        elif ctx.proposed is not None and hasattr(mod, "ledger"):
            # a change request with nothing to post still has to leave the contract well formed
            obs += [o for o in mod.ledger(ctx) if o.invariant == "FP-3"]
        obs += change_request.proposal(ctx)
        obs += mod.forward(ctx)
        if self.level == "exact":
            if post.get("billing_events") or post.get("recognition") or ctx.action.get("type") == "billing_schedule":
                obs += exactness.ledger(ctx)
            obs += exactness.forward(ctx)
        return [o for o in obs if o.tier in _TIERS[self.level]]

    def fingerprint(self) -> str:
        """Hash of the invariant source files, recorded in every certificate."""
        here = os.path.dirname(os.path.abspath(__file__))
        names = sorted(["base.py", "shared.py", "change_request.py", "smt.py"]
                       + (["exactness.py"] if self.level == "exact" else [])
                       + [m.__name__.split(".")[-1] + ".py" for m in self.modules])
        blob = ""
        for n in names:
            with open(os.path.join(here, n)) as f:
                blob += "## %s\n%s" % (n, f.read())
        return sha256(blob)

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "level": self.level, "version": LIBRARY_VERSION,
                "modules": [m.NAME for m in self.modules], "fingerprint": self.fingerprint()}
