"""Score the proposing agent: how often is it right, and what does each gate do with its postings?

    .venv/bin/python experiments/m4_score.py [--partition test]

Writes experiments/results/runs/m4_proposals.json: a summary per proposing model and one row per
proposal (path, whether it matches the reference, billed and recognised deltas, every gate's
verdict). A proposal is "right" when it matches the ledger simulator's posting for that month in
substance (amounts by milestone, timecard, fee month and revenue period), whatever its ids,
grouping or invoice day. Judge verdicts are merged from m4_judge.jsonl when that file exists.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys

sys.path.insert(0, ".")
from core import io                       # noqa: E402
from experiments import gates             # noqa: E402

OUT = os.path.join("experiments", "results", "runs")
TASKS = os.path.join("experiments", "results", "h1", "tasks")
TIERS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
LEVELS = ["brief", "curated", "exact"]


def cap_alternative(action, ref, terms, history):
    """True when a time-and-materials posting differs from the simulator's only in WHICH approved
    hours it bills in a month where the cap binds. The contract says billing may not pass the cap;
    it does not say which hours go unbilled, so any posting that bills approved time at the right
    rates and stops within one quarter-hour of the cap is as correct as the simulator's.
    Checked here directly from the records, without the gate."""
    if terms["shape"] != "time_and_materials":
        return False
    from generator import oracle as O
    eff = O.terms_in_effect(terms, action["as_of"])
    cap = eff.get("cap")
    if cap is None or any(d.get("granted") for d in history.get("determinations", [])):
        return False
    cards = {t["id"]: t for t in ref["history"]["timecards"]}
    prior_q, prior_amt, rates = {}, 0, {}
    for ev in ref["ledger"].get("billing_events", []):
        for it in ev["items"]:
            if it.get("category") == "Timecard":
                prior_q[it["timecard"]] = prior_q.get(it["timecard"], 0) + it["hours_q"]
                prior_amt += it["amount"]
                rates.setdefault(cards.get(it["timecard"], {}).get("assignment"), set()).add(it["rate"])
    for ev in ref["action"]["post"]["billing_events"]:
        for it in ev["items"]:
            rates.setdefault(cards.get(it.get("timecard"), {}).get("assignment"), set()).add(it.get("rate"))
    ref_amt = sum(it["amount"] for ev in ref["action"]["post"]["billing_events"] for it in ev["items"])
    dearest = max((r for rs in rates.values() for r in rs if r), default=0)
    if cap - (prior_amt + ref_amt) >= dearest / 4.0:      # the cap does not bind this month
        return False
    amt, used = 0, dict(prior_q)
    try:
        for ev in action["post"]["billing_events"]:
            for it in ev["items"]:
                tc = cards.get(it.get("timecard"))
                if it.get("category") != "Timecard" or tc is None or tc["status"] != "Approved" or not tc["billable"]:
                    return False
                if it["rate"] not in rates.get(tc["assignment"], set()) or it["amount"] * 4 != it["hours_q"] * it["rate"]:
                    return False
                used[tc["id"]] = used.get(tc["id"], 0) + it["hours_q"]
                if used[tc["id"]] > sum(tc["hours_q"]):
                    return False
                amt += it["amount"]
        rec = sum(ln["amount"] for ln in action["post"]["recognition"])
    except (KeyError, TypeError):
        return False
    return prior_amt + amt <= cap and cap - (prior_amt + amt) < dearest / 4.0 and rec == amt


def load(partition, data="data/v1"):
    bundles, part = {}, {}
    for path in glob.glob(os.path.join(TASKS, "*", "*.json")):
        cid = os.path.basename(path)[:-5]
        bundles[cid] = io.read_json(path)
        part[cid] = path.split(os.sep)[-2]
    rows = []
    for path in sorted(glob.glob(os.path.join(OUT, "propose", "*", "seed*", "*.json"))):
        parts = path.split(os.sep)
        model, seed = parts[-3], int(parts[-2][4:])
        cid, as_of = parts[-1][:-5].split("@")
        if partition != "all" and part[cid] != partition:
            continue
        ref = next(t for t in bundles[cid]["tasks"] if t["error_class"] == "clean_reference" and t["as_of"] == as_of)
        rows.append({"proposal_path": path, "model": model, "seed": seed, "contract_id": cid, "as_of": as_of,
                     "shape": bundles[cid]["shape"], "partition": part[cid], "action": io.read_json(path), "ref": ref})
    return rows


def score(rows, data="data/v1"):
    terms_cache = {}
    by_contract = collections.defaultdict(list)
    for i, r in enumerate(rows):
        cid = r["contract_id"]
        if cid not in terms_cache:
            base = os.path.join(data, "contracts", cid)
            terms_cache[cid] = (io.read_json(os.path.join(base, "terms.json")), io.read_json(os.path.join(base, "history.json")))
        terms, history = terms_cache[cid]
        a = r["action"]
        r["valid"] = "post" in a
        r["needs_person"] = a.get("needs_person") or []
        r["reference_is_empty"] = not (r["ref"]["action"]["post"]["billing_events"] or r["ref"]["action"]["post"]["recognition"])
        r["gates"], r["gate_detail"] = {}, {}
        if not r["valid"]:
            r["matches_reference"] = r["same_as_simulator"] = r["cap_alternative"] = False
            r["billed_delta"] = r["recognised_delta"] = 0
            r["difference"] = ["no usable posting: %s" % str(a.get("error"))[:80]]
            for g in ["library:" + lv for lv in LEVELS] + ["spec:" + m for m in TIERS]:
                r["gates"][g] = "ERROR"
            continue
        d = gates.compare(a, r["ref"]["action"])
        r["same_as_simulator"] = d["same"]
        r["cap_alternative"] = (not d["same"]) and cap_alternative(a, r["ref"], terms, history)
        r["matches_reference"] = d["same"] or r["cap_alternative"]
        r["billed_delta"], r["recognised_delta"] = d["billed_delta"], d["recognised_delta"]
        r["difference"] = d["tags"]
        r["differing_keys"] = d["bill_keys_differing"] + d["rec_keys_differing"]
        for lv in LEVELS:
            v = gates.library(terms, history, r["ref"]["ledger"], a, lv)
            r["gates"]["library:" + lv] = v["verdict"]
            if v["verdict"] != "PASS":
                r["gate_detail"]["library:" + lv] = {"reason": v["reason"], "invariants": v["invariants"], "message": v["feedback"][:400]}
        by_contract[cid].append(i)
    for cid, idxs in by_contract.items():
        items = [{"task_id": str(i), "history": rows[i]["ref"]["history"], "ledger": rows[i]["ref"]["ledger"],
                  "action": rows[i]["action"]} for i in idxs]
        for m in TIERS:
            for v in gates.spec(gates.spec_module(m, cid), items):
                rows[int(v["task_id"])]["gates"]["spec:" + m] = v["verdict"]
    jpath = os.path.join(OUT, "m4_judge.jsonl")
    if os.path.exists(jpath):
        verdicts = {}
        with open(jpath) as f:
            for line in filter(str.strip, f):
                j = json.loads(line)
                verdicts[(j["proposal_path"], j["judge_model"])] = j
        for r in rows:
            for (path, jm), j in verdicts.items():
                if path == r["proposal_path"]:
                    r["gates"]["judge:" + jm] = j["verdict"]
                    r["gate_detail"]["judge:" + jm] = {"p_correct": j["p_correct"], "reason": j["reason"]}
    return rows


def summarise(rows):
    out = {}
    for model in TIERS:
        rs = [r for r in rows if r["model"] == model]
        if not rs:
            continue
        wrong = [r for r in rs if not r["matches_reference"]]
        entry = {"proposals": len(rs), "right": len(rs) - len(wrong), "wrong": len(wrong),
                 "unusable": sum(not r["valid"] for r in rs), "error_rate": len(wrong) / len(rs),
                 "right_by_a_different_allocation_under_the_cap": sum(r["cap_alternative"] for r in rs),
                 "wrong_by_kind": dict(collections.Counter(t for r in wrong for t in r["difference"]).most_common()),
                 "wrong_by_shape": dict(collections.Counter(r["shape"] for r in wrong)),
                 "proposals_by_shape": dict(collections.Counter(r["shape"] for r in rs)), "gates": {}}
        for g in sorted({g for r in rs for g in r["gates"]}):
            have = [r for r in rs if g in r["gates"]]
            passed = [r for r in have if r["gates"][g] == "PASS"]
            w = [r for r in have if not r["matches_reference"]]
            right = [r for r in have if r["matches_reference"]]
            entry["gates"][g] = {
                "scored": len(have), "certified": len(passed) / len(have),
                "certified_and_wrong": sum(not r["matches_reference"] for r in passed),
                "error_rate_among_certified": (sum(not r["matches_reference"] for r in passed) / len(passed)) if passed else None,
                "wrong_blocked": (sum(r["gates"][g] == "FAIL" for r in w) / len(w)) if w else None,
                "wrong_sent_to_person": (sum(r["gates"][g] in ("UNKNOWN", "ERROR") for r in w) / len(w)) if w else None,
                "right_blocked": (sum(r["gates"][g] == "FAIL" for r in right) / len(right)) if right else None,
                "right_sent_to_person": (sum(r["gates"][g] in ("UNKNOWN", "ERROR") for r in right) / len(right)) if right else None}
        out[model] = entry
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--partition", default="test", help="test, dev or all")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    rows = score(load(a.partition))
    summary = summarise(rows)
    name = a.out or ("m4_proposals.json" if a.partition == "test" else "m4_proposals_%s.json" % a.partition)
    by_seeds = {}
    for model in TIERS:
        per = []
        for seed in sorted({r["seed"] for r in rows if r["model"] == model}):
            rs = [r for r in rows if r["model"] == model and r["seed"] == seed]
            per.append({"seed": seed, "proposals": len(rs), "wrong": sum(not r["matches_reference"] for r in rs),
                        "error_rate": sum(not r["matches_reference"] for r in rs) / float(len(rs)),
                        "malformed": sum(r["valid"] and r["gates"].get("library:exact") == "FAIL"
                                         and (r["gate_detail"].get("library:exact") or {}).get("reason") == "malformed" for r in rs)})
        if per:
            rates = [x["error_rate"] for x in per]
            by_seeds[model] = {"per_seed": per, "error_rate_mean": sum(rates) / len(rates), "error_rate_min": min(rates), "error_rate_max": max(rates)}
    io.write_json(os.path.join(OUT, name),
                  {"partition": a.partition, "summary": summary, "by_seeds": by_seeds,
                   "rows": [{k: v for k, v in r.items() if k not in ("action", "ref")} for r in rows]})
    pct = lambda x: " n/a" if x is None else "%3.0f%%" % (100 * x)  # noqa: E731
    for model, e in summary.items():
        print("%s: %d proposals, %d wrong (%.0f%%), %d unusable; wrong by kind %s; by shape %s of %s" % (
            model, e["proposals"], e["wrong"], 100 * e["error_rate"], e["unusable"], e["wrong_by_kind"], e["wrong_by_shape"], e["proposals_by_shape"]))
        for g, v in e["gates"].items():
            print("    %-26s n=%3d certified %s  certified-and-wrong %2d  wrong: blocked %s to-person %s | right: blocked %s to-person %s" % (
                g, v["scored"], pct(v["certified"]), v["certified_and_wrong"], pct(v["wrong_blocked"]), pct(v["wrong_sent_to_person"]),
                pct(v["right_blocked"]), pct(v["right_sent_to_person"])))
    for model, b in by_seeds.items():
        print("%s by seed: %s" % (model, ", ".join("seed %d: %d/%d wrong, %d malformed" % (x["seed"], x["wrong"], x["proposals"], x["malformed"]) for x in b["per_seed"])))
    print("wrote", os.path.join(OUT, name))
