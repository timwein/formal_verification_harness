"""A small server that answers gate questions over stdin and stdout, one JSON object per line.

The model-calling scripts run under the system python3, which has no Z3; they start this under
.venv and ask it for verdicts:   .venv/bin/python experiments/gate_worker.py
"""
from __future__ import annotations

import copy
import json
import os
import sys

sys.path.insert(0, ".")
from core import equiv, io                      # noqa: E402
from experiments import gates                   # noqa: E402
from experiments.h1_tasks import truncate_history   # noqa: E402
from extract.diff import diff as terms_diff     # noqa: E402
from gate import gate as G                      # noqa: E402
from generator import oracle as O               # noqa: E402
from generator import reference as R            # noqa: E402
from invariants.library import Library          # noqa: E402

_LIBS = {}


def lib(level):
    if level not in _LIBS:
        _LIBS[level] = Library(level=level)
    return _LIBS[level]


def op_library(q):
    fn = G.check_lenient if q.get("lenient") else G.check
    try:
        v = fn(q["terms"], q["history"], q["ledger"], q["action"], library=lib(q.get("level", "exact")),
               trust_proposed_change_order=bool(q.get("trust_change_order")))
    except Exception as exc:  # noqa: BLE001  never approve what cannot be read
        return {"verdict": "FAIL", "reason": "malformed", "feedback": "FAIL: the action could not be read (%s)." % type(exc).__name__,
                "invariants": ["WF"], "lenient": None}
    if v.get("lenient") and v["result"] == "PASS":
        feedback = "PASS  %s  as of %s" % (v.get("action_id"), v.get("as_of"))
    else:
        feedback = G.render(v)
    return {"verdict": v["result"], "reason": v["reason"], "feedback": feedback,
            "invariants": sorted({c["invariant"] for c in v["counterexamples"]}), "lenient": v.get("lenient"),
            "unknown": v.get("unknown"), "conditional": bool(v.get("certificate") and v["certificate"].get("kind") == "conditional")}


def op_spec(q):
    out = gates.spec(q["module_path"], [{"task_id": "x", "history": q["history"], "ledger": q["ledger"], "action": q["action"]}])[0]
    return {"verdict": out["verdict"], "feedback": gates.spec_feedback(out), "detail": {k: out.get(k) for k in ("violated", "unknown", "error")}}


def op_compare(q):
    d = gates.compare(q["proposed"], q["reference"])
    (b1, r1), (b0, r0) = equiv.totals(q["proposed"].get("post") or {}), equiv.totals(q["reference"].get("post") or {})
    d.update(billed=b1, recognised=r1, ref_billed=b0, ref_recognised=r0)
    return d


def op_pending(q):
    """A decision point between a claim and its determination: the judgment is still open."""
    cid, as_of = q["contract_id"], q["as_of"]
    base = os.path.join("data/v1", "contracts", cid)
    terms, history = io.read_json(os.path.join(base, "terms.json")), io.read_json(os.path.join(base, "history.json"))
    h = truncate_history(history, as_of)
    ledger = O.simulate(terms, h)
    month_start = as_of[:8] + "01"
    prior = R.slice_ledger(ledger, through=None) if False else {
        "schema": ledger.get("schema", "ledger/1"), "contract_id": cid,
        "billing_events": [e for e in ledger["billing_events"] if e["date"] < month_start],
        "recognition": [r for r in ledger["recognition"] if r["period"] < as_of[:7]]}
    post = {"billing_events": [e for e in ledger["billing_events"] if month_start <= e["date"] <= as_of],
            "recognition": [r for r in ledger["recognition"] if r["period"] == as_of[:7]]}
    action = {"schema": "action/1", "action_id": "%s@%s" % (cid, as_of), "contract_id": cid, "type": "billing_schedule",
              "as_of": as_of, "post": post}
    v = G.check(terms, h, prior, action, library=lib("exact"))
    return {"history": h, "ledger": prior, "action": action, "reference_verdict": v["result"]}


def op_diff(q):
    ds = [d for d in terms_diff(q["truth"], q["got"]) if d["weight"] == "critical"]
    return {"critical": len(ds), "categories": sorted({d["category"] for d in ds}), "paths": [d["path"] for d in ds][:12]}


OPS = {"library": op_library, "spec": op_spec, "compare": op_compare, "pending": op_pending, "diff": op_diff}

if __name__ == "__main__":
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            q = json.loads(line)
            out = OPS[q["op"]](q)
        except Exception as exc:  # noqa: BLE001
            out = {"error": "%s: %s" % (type(exc).__name__, exc)}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
