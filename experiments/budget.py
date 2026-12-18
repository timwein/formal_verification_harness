"""One spending cap shared by the experiments after H1 (extraction, proposing agent,
language-model judge, adversarial agent, real contracts) and by the contracts read in the demo
page's workbench. Set on 28 Nov 2026 at $120; raised on 1 Dec 2026 to $190 for more judge seeds, a
stronger adversary and the real contracts."""
from __future__ import annotations

import os

from experiments import llm

NEW_CAP_USD = 190.0
R = os.path.join("experiments", "results")
LOGS = {"m3": os.path.join(R, "m3", "calls.jsonl"), "m4": os.path.join(R, "m4", "calls.jsonl"),
        "judge": os.path.join(R, "judge", "calls.jsonl"), "h4": os.path.join(R, "h4", "calls.jsonl"),
        "real": os.path.join(R, "real", "calls.jsonl"),
        # the forked session's extraction and proposing-agent calls, which share the same cap
        "runs": os.path.join(R, "runs", "calls.jsonl"),
        # contracts read in the demo page's workbench, and the saved readings of its sample contracts
        "workbench": os.path.join(R, "workbench", "calls.jsonl")}


def spent_new() -> float:
    return sum(llm.spent(p) for p in LOGS.values())


def budget(limit_for_this_run: float = None) -> llm.Budget:
    """A guard that stops at the shared cap, or sooner at a per-run limit."""
    used = spent_new()
    cap = NEW_CAP_USD if limit_for_this_run is None else min(NEW_CAP_USD, used + limit_for_this_run)
    return llm.Budget(cap, used)
