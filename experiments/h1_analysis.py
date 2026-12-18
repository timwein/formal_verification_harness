"""Where do arm (b)'s mistakes come from: misreading the contract, or writing a wrong rule?

    .venv/bin/python experiments/h1_analysis.py [--tag seed1]

For every model-written module, check whether each money figure and each change-order
effective date in the answer key appears in the module's source. A figure that is missing
means the model did not carry that term into its spec: an extraction-layer error, made
naturally. Then cross that with each module's results: false alarms on clean actions and
misses on wrong ones. Writes experiments/results/h1/arm_b_error_layers<tag>.json.

The figure check is a proxy. A module can hold the right figure and still use it wrongly
(counted here as a rule error), and a figure can appear for the wrong reason.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, ".")
from core import io   # noqa: E402

OUT = os.path.join("experiments", "results", "h1")


def key_figures(terms):
    money, dates = set(), set()
    for c in terms["clauses"]:
        t = c["type"]
        if t == "fixed_fee":
            money.add(c["total"])
        elif t == "milestones":
            money.update(m["amount"] for m in c["items"])
        elif t in ("holdback", "billing_cap", "upfront_deposit", "monthly_minimum"):
            money.add(c["amount"])
        elif t == "rate_card":
            money.update(r["rate"] for r in c["rates"])
        elif t == "retainer":
            money.add(c["monthly_fee"])
        elif t == "true_up":
            money.add(c["overage_rate"])
    for co in terms["change_orders"]:
        dates.add(co["effective_date"])
        for op in co["ops"]:
            k = op["op"]
            if k == "add_scope_fixed":
                money.update([op["milestone"]["amount"], op["fee_increase"]])
            elif k == "rebaseline":
                money.update(r["amount"] for r in op["milestones"] if "amount" in r)
            elif k == "set_rate":
                money.add(op["rate"])
            elif k == "set_cap":
                money.add(op["amount"])
            elif k == "set_retainer" and "monthly_fee" in op:
                money.add(op["monthly_fee"])
            elif k == "set_overage_rate":
                money.add(op["overage_rate"])
            elif k == "remove_milestone":
                money.add(op["wip_fee"])
    return money, dates


def missing_from(source, money, dates):
    ints = {int(x.replace("_", "")) for x in re.findall(r"(?<![\w.])\d[\d_]*(?![\w.])", source)}
    floats = {x for x in re.findall(r"\d+\.\d+", source)}
    out = []
    for cents in sorted(money):
        dollars = cents // 100
        ok = cents in ints or (cents % 100 == 0 and (dollars in ints or ("%d.00" % dollars) in floats))
        if not ok and cents % 100000 == 0:          # written as 281 * 1000 or 281_000 style
            ok = (cents // 100000) in ints
        if not ok:
            out.append("$%s" % format(dollars, ","))
    for d in sorted(dates):
        y, m, dd = int(d[:4]), int(d[5:7]), int(d[8:])
        if d not in source and not re.search(r"%d\s*,\s*0?%d\s*,\s*0?%d\b" % (y, m, dd), source):
            out.append("effective date %s" % d)
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tag", default="")
    p.add_argument("--data", default="data/v1")
    p.add_argument("--text", default="template")
    a = p.parse_args()
    tag = ("_" + a.tag) if a.tag else ""
    rows = [json.loads(line) for line in open(os.path.join(OUT, "h1_verdicts%s.jsonl" % tag)) if line.strip()]
    rows = [r for r in rows if r["arm"] == "b"]
    sub = "arm_b" if a.text == "template" else "arm_b_" + a.text
    per = collections.defaultdict(lambda: collections.Counter())
    names = collections.defaultdict(collections.Counter)
    for r in rows:
        k = (r["variant"], r["seed"], r["contract_id"], r["coverage"])
        if r["is_wrong"]:
            per[k]["wrong"] += 1
            per[k]["missed"] += r["verdict"] == "PASS"
        else:
            per[k]["clean"] += 1
            per[k]["false_alarm"] += r["verdict"] == "FAIL"
            if r["verdict"] == "FAIL":
                for n in (r["detail"] or [])[:2]:
                    names[(r["variant"], r["coverage"])][str(n)[:70]] += 1
        per[k]["error"] += r["verdict"] == "ERROR"
    out = {"modules": [], "summary": {}}
    for (model, seed, cid, coverage), c in sorted(per.items()):
        terms = io.read_json(os.path.join(a.data, "contracts", cid, "terms.json"))
        path = os.path.join(OUT, sub, model, "seed%d" % seed, cid + ".py")
        src = io.read_text(path) if os.path.exists(path) else ""
        no_module = src.startswith("# NO MODULE") or not src
        missing = [] if no_module else missing_from(src, *key_figures(terms))
        out["modules"].append({"model": model, "seed": seed, "contract_id": cid, "coverage": coverage,
                               "no_module": no_module, "missing_figures": missing, "false_alarms": c["false_alarm"],
                               "clean": c["clean"], "missed": c["missed"], "wrong": c["wrong"], "errors": c["error"],
                               "lines": src.count("\n")})
    for model in sorted({m["model"] for m in out["modules"]}):
        for coverage in ("in_library", "held_out"):
            ms = [m for m in out["modules"] if m["model"] == model and m["coverage"] == coverage]
            if not ms:
                continue
            bad = [m for m in ms if m["false_alarms"] or m["missed"]]
            out["summary"]["%s|%s" % (model, coverage)] = {
                "modules": len(ms), "produced_no_module": sum(m["no_module"] for m in ms),
                "modules_missing_a_key_figure": sum(bool(m["missing_figures"]) for m in ms),
                "modules_with_a_wrong_verdict": len(bad),
                "of_those_missing_a_key_figure": sum(bool(m["missing_figures"]) for m in bad),
                "of_those_with_every_figure_present": sum(not m["missing_figures"] and not m["no_module"] for m in bad),
                "false_alarms": sum(m["false_alarms"] for m in ms), "false_alarms_in_modules_missing_a_figure":
                    sum(m["false_alarms"] for m in ms if m["missing_figures"]),
                "missed": sum(m["missed"] for m in ms), "median_lines": sorted(m["lines"] for m in ms)[len(ms) // 2],
                "top_false_alarm_invariants": names[(model, coverage)].most_common(6)}
    io.write_json(os.path.join(OUT, "arm_b_error_layers%s.json" % tag), out)
    for k, v in out["summary"].items():
        print(k, {x: y for x, y in v.items() if x != "top_false_alarm_invariants"})
        for n, cnt in v["top_false_alarm_invariants"][:4]:
            print("     %3d  %s" % (cnt, n))


if __name__ == "__main__":
    main()
