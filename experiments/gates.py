"""One place to ask any gate for a verdict on an action. Used by M4, H4 and H5.

Gates:
  none            approves everything
  library:<level> the invariant library through gate.check (brief, curated or exact)
  spec:<model>    a model-written invariant module from H1 arm (b), run in the sandbox
  judge:<model>   a language-model judge (verdicts are produced by experiments/judge.py)

Run under .venv (needs Z3). Verdicts are "PASS", "FAIL", "UNKNOWN" or "ERROR".
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Dict, List

sys.path.insert(0, ".")
from gate import gate as G                      # noqa: E402
from invariants.library import Library          # noqa: E402

H1 = os.path.join("experiments", "results", "h1")
_LIBS: Dict[str, Library] = {}


def library(terms, history, ledger, action, level="curated") -> Dict[str, Any]:
    if level not in _LIBS:
        _LIBS[level] = Library(level=level)
    v = G.check(terms, history, ledger, action, library=_LIBS[level])
    return {"verdict": v["result"], "reason": v["reason"],
            "feedback": G.render(v), "invariants": sorted({c["invariant"] for c in v["counterexamples"]})}


def spec_module(model: str, cid: str, seed: int = 1) -> str:
    return os.path.join(H1, "arm_b", model, "seed%d" % seed, cid + ".py")


def spec(module_path: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Run a model-written module on items [{task_id, history, ledger, action}]; one verdict per item."""
    if not os.path.exists(module_path):
        return [{"task_id": it["task_id"], "verdict": "ERROR", "error": "no module for this contract"} for it in items]
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"tasks": items}, f)
        bundle = f.name
    try:
        p = subprocess.run([sys.executable, "-I", "experiments/h1_sandbox.py", module_path, bundle],
                           capture_output=True, text=True, timeout=600)
        out = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None
    except subprocess.TimeoutExpired:
        out = None
    finally:
        os.unlink(bundle)
    if out is None:
        return [{"task_id": it["task_id"], "verdict": "ERROR", "error": "the module failed to run"} for it in items]
    return out


def spec_feedback(v: Dict[str, Any]) -> str:
    if v["verdict"] == "FAIL":
        return "REJECTED. Rules violated: " + "; ".join(v.get("violated", [])[:6])
    if v["verdict"] == "UNKNOWN":
        return "SENT TO A PERSON: " + "; ".join(v.get("unknown", [])[:3])
    if v["verdict"] == "ERROR":
        return "REJECTED: the checker could not read the posting (%s)." % v.get("error", "")[:200]
    return "APPROVED."


def substance(action: Dict[str, Any]) -> Dict[str, Any]:
    """What a posting does, ignoring ids, grouping and the day an invoice is dated."""
    bill: Dict[str, List[int]] = {}
    rec: Dict[str, int] = {}
    post = action.get("post") or {}
    for ev in post.get("billing_events") or []:
        for it in ev.get("items") or []:
            cat = it.get("category")
            if cat == "Timecard":
                key = "timecard:%s" % it.get("timecard")
                cur = bill.setdefault(key, [0, 0])
                cur[0] += int(it.get("hours_q") or 0)
                cur[1] += int(it.get("amount") or 0)
            elif cat == "Milestone":
                key = "milestone:%s" % it.get("milestone")
                bill.setdefault(key, [0, 0])[1] += int(it.get("amount") or 0)
            else:
                tag = it.get("month") or str(it.get("quarter_end") or "")[:7]
                key = "%s:%s" % (it.get("component"), tag)
                bill.setdefault(key, [0, 0])[1] += int(it.get("amount") or 0)
    for ln in post.get("recognition") or []:
        s = ln.get("source") or {}
        t = s.get("type")
        tag = s.get("milestone") or s.get("month") or str(s.get("quarter_end") or "")[:7] or ""
        if t == "reversal":
            tag = "of:%s" % s.get("reverses")
        key = "%s:%s@%s" % (t, tag, ln.get("period"))
        rec[key] = rec.get(key, 0) + int(ln.get("amount") or 0)
    return {"bill": {k: v for k, v in bill.items() if v != [0, 0]}, "rec": {k: v for k, v in rec.items() if v}}


def compare(proposed: Dict[str, Any], reference: Dict[str, Any]) -> Dict[str, Any]:
    """Is a proposed posting the same in substance as the reference, and if not, how does it differ?"""
    b = substance(reference)
    try:
        a = substance(proposed)
    except (TypeError, ValueError, AttributeError):
        # a field of the wrong type (for example a list where a number belongs): not a usable posting
        return {"same": False, "billed_delta": 0, "recognised_delta": 0, "tags": ["unreadable posting"],
                "bill_keys_differing": [], "rec_keys_differing": []}
    billed = sum(v[1] for v in a["bill"].values()) - sum(v[1] for v in b["bill"].values())
    recog = sum(a["rec"].values()) - sum(b["rec"].values())
    same = a == b
    tags = []
    if not same:
        if billed > 0:
            tags.append("over-billed")
        if billed < 0:
            tags.append("under-billed")
        if recog > 0:
            tags.append("revenue overstated")
        if recog < 0:
            tags.append("revenue understated")
        if billed == 0 and recog == 0:
            tags.append("right totals, wrong detail")
    return {"same": same, "billed_delta": billed, "recognised_delta": recog, "tags": tags,
            "bill_keys_differing": sorted(k for k in set(a["bill"]) | set(b["bill"]) if a["bill"].get(k) != b["bill"].get(k))[:8],
            "rec_keys_differing": sorted(k for k in set(a["rec"]) | set(b["rec"]) if a["rec"].get(k) != b["rec"].get(k))[:8]}
