"""Build the action set for H1: per contract, the clean and wrong actions every arm is scored on.

    .venv/bin/python experiments/h1_tasks.py --partition test

Writes experiments/results/h1/tasks/<partition>/<contract>.json. Each task carries the
facts known on its as-of date, the ledger posted before it, and the action.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "tests")
from core import dates as D                     # noqa: E402
from core import io                             # noqa: E402
from generator import oracle as O               # noqa: E402
from generator import reference as R            # noqa: E402
import mutations as M                           # noqa: E402

OUT = os.path.join("experiments", "results", "h1", "tasks")


def truncate_history(history, as_of):
    """Only the facts dated on or before the as-of date."""
    h = copy.deepcopy(history)
    h["approvals"] = [r for r in h.get("approvals", []) if r["actual_date"] <= as_of]
    h["claims"] = [r for r in h.get("claims", []) if r["claimed_date"] <= as_of]
    h["determinations"] = [r for r in h.get("determinations", []) if r["date"] <= as_of]
    cards = []
    for t in h.get("timecards", []):
        if t["week_start"] > as_of:
            continue
        t["hours_q"] = [q if D.add_days(t["week_start"], i) <= as_of else 0 for i, q in enumerate(t["hours_q"])]
        if sum(t["hours_q"]):
            cards.append(t)
    h["timecards"] = cards
    return h


def mutated(terms, history, ledger, limit=4):
    """Wrong actions for a held-out contract, from the main session's mutators (not independent)."""
    out, used = [], set()
    points = R.month_points(ledger)
    last = max((e["date"] for e in ledger["billing_events"]), default="")
    for n, as_of in enumerate(points):
        known = dict(terms, change_orders=[co for co in terms["change_orders"] if co["signed_date"] <= as_of])
        eff = O.terms_in_effect(known, as_of)
        prior = R.prior_ledger(ledger, as_of)
        through = R.slice_ledger(ledger, through=as_of)
        billed_ms = {i["milestone"] for e in through["billing_events"] for i in e["items"] if i["category"] == "Milestone"}
        rates_ever = [r["rate"] for cl in terms["clauses"] if cl["type"] == "rate_card" for r in cl["rates"]]
        rates_ever += [op["rate"] for co in known["change_orders"] for op in co["ops"] if op["op"] == "set_rate"]
        billed_tc = sum(i["amount"] for e in through["billing_events"] for i in e["items"] if i["category"] == "Timecard")
        order = M.MUTATORS[n % len(M.MUTATORS):] + M.MUTATORS[:n % len(M.MUTATORS)]
        for mut in order:
            if mut.__name__ in used or mut.__name__.startswith("silent_"):
                continue
            ctx = {"as_of": as_of, "action": R.billing_action(terms["contract_id"], ledger, as_of), "prior": prior,
                   "open": {m: v for m, v in (eff.get("milestones") or {}).items() if m not in billed_ms},
                   "holdback": eff.get("holdback") or 0, "rates_ever": rates_ever,
                   "cap_room": (eff["cap"] - billed_tc) if eff.get("cap") is not None else None,
                   "end_date": eff.get("end_date") or terms["end_date"],
                   "complete_after": as_of >= last or as_of >= (eff.get("end_date") or terms["end_date"])}
            try:
                ok = mut(ctx)
            except Exception:
                ok = False
            if ok:
                used.add(mut.__name__)
                out.append((as_of, mut.__name__, ctx["action"]))
                break
        if len(out) >= limit:
            break
    return out


def build(data, partition):
    manifest = io.read_json(os.path.join(data, "manifest.json"))
    planted = {}
    with open(os.path.join(data, "redteam", "planted.jsonl")) as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                planted.setdefault(r["contract_id"], []).append(r)
    counts = {"contracts": 0, "clean": 0, "wrong": 0}
    for row in manifest["contracts"]:
        if row["partition"] != partition:
            continue
        cid = row["contract_id"]
        base = os.path.join(data, "contracts", cid)
        terms, history, ledger = (io.read_json(os.path.join(base, f)) for f in ("terms.json", "history.json", "ledger.json"))
        tasks = []

        def add(as_of, action, is_wrong, error_class, planted_by, description=""):
            tasks.append({"task_id": "%s#%d" % (cid, len(tasks) + 1), "as_of": as_of, "is_wrong": is_wrong,
                          "error_class": error_class, "planted_by": planted_by, "description": description,
                          "history": truncate_history(history, as_of), "ledger": R.prior_ledger(ledger, as_of),
                          "action": action})
        for as_of in R.month_points(ledger):
            add(as_of, R.billing_action(cid, ledger, as_of), False, "clean_reference", "ledger simulator (Claude Opus, isolated)")
        if row["library_status"] == "in_library":
            for r in planted.get(cid, []):
                add(r["as_of"], r["action"], r["is_wrong"], r["error_class"], r["planted_by"], r["description"])
        else:
            for as_of, name, action in mutated(terms, history, ledger):
                add(as_of, action, True, name, "main session mutators (not independent)")
        io.write_json(os.path.join(OUT, partition, cid + ".json"),
                      {"contract_id": cid, "shape": row["shape"], "library_status": row["library_status"],
                       "features": row["features"], "tasks": tasks})
        counts["contracts"] += 1
        counts["clean"] += sum(not t["is_wrong"] for t in tasks)
        counts["wrong"] += sum(t["is_wrong"] for t in tasks)
    return counts


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data/v1")
    p.add_argument("--partition", default="test")
    a = p.parse_args()
    print(build(a.data, a.partition))
