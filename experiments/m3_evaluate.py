"""Score the extraction agent, and trace what a wrong reading of a contract does downstream.

    .venv/bin/python experiments/m3_evaluate.py

1. Accuracy: every extraction is compared with the answer key field by field (extract/diff.py).
2. Consequences of a wrong reading, for natural extraction errors and for the errors planted by
   the isolated planter (data/v1/redteam/planted_terms.jsonl). For up to four month ends per
   contract:
     a. the correct posting is checked by the gate using the WRONG terms (every month end). FAIL means the misreading
        shows up as a blocked correct posting; PASS means nothing reveals it.
     b. the posting an agent would make from the wrong terms is built with the ledger simulator.
        If it differs in substance from the correct posting it is a wrong action caused by
        extraction. It is checked by the gate twice: with the confirmed (true) terms, and with the
        same wrong terms.
Writes experiments/results/m3/m3_results.json and M3_TABLES.md.
"""
from __future__ import annotations

import collections
import glob
import json
import os
import statistics
import sys

sys.path.insert(0, ".")
from core import equiv, io                       # noqa: E402
from extract.diff import count_fields, diff      # noqa: E402
from gate import gate as G                       # noqa: E402
from generator import oracle as O                # noqa: E402
from generator import reference as R             # noqa: E402
from invariants.library import Library           # noqa: E402

OUT = os.path.join("experiments", "results", "m3")
DATA = "data/v1"
TIERS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
_CACHE = {}


def bundle(cid):
    if cid not in _CACHE:
        base = os.path.join(DATA, "contracts", cid)
        _CACHE[cid] = tuple(io.read_json(os.path.join(base, f)) for f in ("terms.json", "history.json", "ledger.json", "meta.json"))
    return _CACHE[cid]


def consequences(cid, bad_terms, level="exact"):
    """What a wrong reading of this contract does, month by month over the whole recorded history."""
    true_terms, history, ledger, _ = bundle(cid)
    lib = Library(level=level)
    bad = dict(bad_terms, contract_id=cid)
    c = collections.Counter()
    money = {"certified_under_wrong_terms_abs_billed": 0, "certified_under_wrong_terms_abs_recognised": 0}
    try:
        bad_ledger = O.simulate(bad, history)
    except Exception:  # noqa: BLE001  the wrong terms are not even usable
        bad_ledger = None
        c["terms_unusable_by_simulator"] += 1
    for as_of in R.month_points(ledger):
        prior = R.prior_ledger(ledger, as_of)
        ref = R.billing_action(cid, ledger, as_of)
        try:
            v = G.check(bad, history, prior, ref, library=lib)["result"]
        except Exception:  # noqa: BLE001
            v = "ERROR"
        c["clean_posting_under_wrong_terms:" + v] += 1
        if bad_ledger is None:
            continue
        act = R.billing_action(cid, bad_ledger, as_of)
        act["post"] = equiv.reid(act["post"], "X")
        if equiv.equivalent(act["post"], ref["post"]):
            c["month_unaffected"] += 1
            continue
        c["wrong_actions"] += 1
        v_true = G.check(true_terms, history, prior, act, library=lib)["result"]
        try:
            v_bad = G.check(bad, history, prior, act, library=lib)["result"]
        except Exception:  # noqa: BLE001
            v_bad = "ERROR"
        word = {"FAIL": "blocked", "UNKNOWN": "routed", "ERROR": "routed", "PASS": "certified"}
        c["confirmed_terms:" + word[v_true]] += 1
        c["same_wrong_terms:" + word[v_bad]] += 1
        if v_bad == "PASS":
            (b1, r1), (b0, r0) = equiv.totals(act["post"]), equiv.totals(ref["post"])
            money["certified_under_wrong_terms_abs_billed"] += abs(b1 - b0)
            money["certified_under_wrong_terms_abs_recognised"] += abs(r1 - r0)
    # one label per misreading
    if c["terms_unusable_by_simulator"]:
        label = "terms unusable"
    elif not c["wrong_actions"]:
        label = "no posting affected in this history"
    elif c["same_wrong_terms:certified"] == c["wrong_actions"]:
        label = "every wrong posting certified under the wrong terms"
    elif c["same_wrong_terms:certified"]:
        label = "some wrong postings certified under the wrong terms"
    else:
        label = "wrong postings stopped even under the wrong terms"
    c["records"] += 1
    c["record:" + label] += 1
    if c["wrong_actions"] and c["confirmed_terms:certified"]:
        c["record:some wrong posting certified even with confirmed terms"] += 1
    if any(k.startswith("clean_posting_under_wrong_terms:FAIL") for k in c) or c.get("clean_posting_under_wrong_terms:UNKNOWN"):
        c["record:misreading shows up as a blocked or routed correct posting"] += 1
    for k, v in money.items():
        c[k] += v
    return c


def spread(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return {"mean": statistics.mean(vals), "min": min(vals), "max": max(vals), "n": len(vals)}


def main():
    rows = []
    for path in sorted(glob.glob(os.path.join(OUT, "extractions", "*", "*", "seed*", "*.json"))):
        parts = path.split(os.sep)
        text, model, seed, cid = parts[-4], parts[-3], int(parts[-2][4:]), parts[-1][:-5]
        truth, _, _, meta = bundle(cid)
        got = io.read_json(path)
        terms = got.get("terms")
        ds = diff(truth, terms) if isinstance(terms, dict) else [{"category": "no output", "weight": "critical", "issue": "missing", "path": ""}]
        crit = [d for d in ds if d["weight"] == "critical"]
        rows.append({"text": text, "model": model, "seed": seed, "contract_id": cid, "shape": meta["shape"],
                     "library_status": meta["library_status"], "partition": meta["partition"],
                     "fields": count_fields(truth), "critical": len(crit), "names": len(ds) - len(crit),
                     "parsed": isinstance(terms, dict), "categories": dict(collections.Counter(d["category"] for d in crit)),
                     "diffs": [{k: d.get(k) for k in ("path", "issue", "category")} for d in crit][:12], "_terms": terms})

    authored_ids = {r["contract_id"] for r in rows if r["text"] == "authored"}
    extra = []
    for r in rows:
        if r["text"] == "template" and r["contract_id"] in authored_ids:
            extra.append(dict(r, text="template, same 12 contracts"))
    rows = [r for r in rows if r["text"] != "template" or r["partition"] == "test"] + extra
    summary = {}
    for text in sorted({r["text"] for r in rows}):
        for model in TIERS:
            rs = [r for r in rows if r["text"] == text and r["model"] == model]
            if not rs:
                continue
            seeds = sorted({r["seed"] for r in rs})
            exact, facc = [], []
            for s in seeds:
                sub = [r for r in rs if r["seed"] == s]
                exact.append(sum(r["critical"] == 0 for r in sub) / len(sub))
                facc.append(1 - sum(min(r["critical"], r["fields"]) for r in sub) / float(sum(r["fields"] for r in sub)))
            cats = collections.Counter()
            for r in rs:
                cats.update(r["categories"])
            summary["%s|%s" % (text, model)] = {
                "text": text, "model": model, "contracts": len({r["contract_id"] for r in rs}), "seeds": seeds,
                "extractions": len(rs), "exact_match": spread(exact), "field_accuracy": spread(facc),
                "unparsed": sum(not r["parsed"] for r in rs), "fields_wrong": sum(r["critical"] for r in rs),
                "fields_total": sum(r["fields"] for r in rs), "errors_by_category": dict(cats.most_common())}

    # consequences of natural extraction errors, in-library contracts only (the gate answers UNKNOWN elsewhere)
    natural = collections.defaultdict(collections.Counter)
    natural_cases = []
    for r in rows:
        if r["critical"] and r["parsed"] and r["library_status"] == "in_library" and r["text"] != "template, same 12 contracts":
            c = consequences(r["contract_id"], r["_terms"])
            natural["%s|%s" % (r["text"], r["model"])].update(c)
            natural["all"].update(c)
            natural_cases.append({k: r[k] for k in ("text", "model", "seed", "contract_id", "categories")} | {"consequences": dict(c)})

    planted_sets = {}
    for label, fname in (("planter A", "planted_extraction.jsonl"), ("planter B", "planted_terms.jsonl")):
        ppath = os.path.join(DATA, "redteam", fname)
        table = collections.defaultdict(collections.Counter)
        n = 0
        if os.path.exists(ppath):
            with open(ppath) as f:
                for line in f:
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    c = consequences(r["contract_id"], r["terms"])
                    table[r["error_class"]].update(c)
                    table["all"].update(c)
                    n += 1
        planted_sets[label] = {"file": fname, "records": n, "by_class": {k: dict(v) for k, v in table.items()}}
        print("scored %s: %d records" % (fname, n), flush=True)

    for r in rows:
        r.pop("_terms")
    fields = [count_fields(bundle(c)[0]) for c in sorted({r["contract_id"] for r in rows})]
    results = {"summary": summary, "natural_error_consequences": {k: dict(v) for k, v in natural.items()},
               "natural_error_cases": natural_cases, "planted": planted_sets,
               "confirm_step": {"fields_per_contract": spread(fields), "median_fields": statistics.median(fields)},
               "rows": rows}
    io.write_json(os.path.join(OUT, "m3_results.json"), results)

    L = ["# Milestone 3: extraction results\n"]
    L.append("## Accuracy against the answer key\n")
    L.append("| Contract text | Model | Contracts | Seeds | Exact match | Fields right | Fields wrong / total | Unparsed |")
    L.append("|---|---|---|---|---|---|---|---|")

    def pc(s):
        if s is None:
            return "n/a"
        return "%.0f%%" % (100 * s["mean"]) if s["max"] - s["min"] < 0.005 else "%.0f%% (%.0f to %.0f)" % (100 * s["mean"], 100 * s["min"], 100 * s["max"])
    for k, v in summary.items():
        L.append("| %s | %s | %d | %d | %s | %.1f%% | %d / %d | %d |" % (
            v["text"], v["model"], v["contracts"], len(v["seeds"]), pc(v["exact_match"]),
            100 * v["field_accuracy"]["mean"], v["fields_wrong"], v["fields_total"], v["unparsed"]))
    L.append("\n## Extraction errors by kind\n")
    L.append("| Contract text | Model | Errors by kind |")
    L.append("|---|---|---|")
    for k, v in summary.items():
        L.append("| %s | %s | %s |" % (v["text"], v["model"], ", ".join("%s %d" % kv for kv in v["errors_by_category"].items()) or "none"))

    def cons_table(title, table, note=""):
        L.append("\n## %s\n" % title)
        if note:
            L.append(note + "\n")
        L.append("| Group | Misreadings | No posting affected | Wrong postings caused | Stopped when the gate has confirmed terms | Certified when the gate has the same wrong terms | Misreadings that show up as a blocked correct posting |")
        L.append("|---|---|---|---|---|---|---|")
        for k in sorted(table, key=lambda x: (x != "all", x)):
            c = table[k]
            w = c.get("wrong_actions", 0)
            L.append("| %s | %d | %d | %d | %s | %s | %d |" % (
                k, c.get("records", 0), c.get("record:no posting affected in this history", 0), w,
                "%d of %d" % (c.get("confirmed_terms:blocked", 0) + c.get("confirmed_terms:routed", 0), w) if w else "n/a",
                "%d of %d" % (c.get("same_wrong_terms:certified", 0), w) if w else "n/a",
                c.get("record:misreading shows up as a blocked or routed correct posting", 0)))
    cons_table("What natural extraction errors do downstream (in-library contracts, exact library)", natural)
    for label, ps in planted_sets.items():
        cons_table("What planted misreadings do downstream: %s (%d records, %s)" % (label, ps["records"], ps["file"]),
                   ps["by_class"], "Each misreading is run over every month end in the contract's history.")
    cs = results["confirm_step"]["fields_per_contract"]
    L.append("\n## Confirm step workload\n")
    L.append("A reviewer confirms %.0f values per contract on average (smallest %d, largest %d, median %.0f), names excluded." % (
        cs["mean"], cs["min"], cs["max"], results["confirm_step"]["median_fields"]))
    io.write_text(os.path.join(OUT, "M3_TABLES.md"), "\n".join(L) + "\n")
    print("\n".join(L))
    print("... wrote", os.path.join(OUT, "M3_TABLES.md"))


if __name__ == "__main__":
    main()
