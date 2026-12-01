"""Build ui/data.js and ui/gate_src.json for the demo page.     .venv/bin/python ui/build_data.py

The saved results on the page come from here: the queued actions are run through the real gate
when this script runs, and the results panels are read from the saved experiment results. None of
those figures is typed in by hand.

New runs made in the page's workbench are not computed here. They go to the gate itself: to the
local server (ui/serve.py) when there is one, otherwise to a copy of the gate running in the
browser tab, built from ui/gate_src.json, which this script writes from the gate's source files.

The same goes for reading a contract's text. The page's sample contracts and the saved readings
of them are put into ui/data.js here; no model is called. A saved reading is attached only if it
was made from exactly the text the page will show.
"""
from __future__ import annotations

import datetime
import json
import os
import sys

sys.path.insert(0, ".")
from core import io                               # noqa: E402
from extract.diff import diff as terms_diff       # noqa: E402
from gate import gate as G                        # noqa: E402
from generator import reference as R              # noqa: E402
from invariants.library import Library            # noqa: E402
from tests import test_gate_cases as T            # noqa: E402

RES = os.path.join("experiments", "results")
DATA = "data/v1"
TIERS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
SHORT = {"claude-haiku-5-5": "Haiku 5.5", "claude-sonnet-5-5": "Sonnet 5.5", "claude-opus-5-5": "Opus 5.5"}


def load(path, default=None):
    return io.read_json(path) if os.path.exists(path) else default


def money(c):
    return "$" + format(c / 100.0, ",.2f").replace(".00", "")


def fmt(key, v):
    if v is None:
        return "not stated"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        if key.endswith("_q"):
            return "%g hours" % (v / 4.0)
        if key.endswith("_bp"):
            return "%g%%" % (v / 100.0)
        if any(w in key for w in ("amount", "fee", "total", "rate", "increase", "price", "cap")):
            return money(v)
    return str(v)


def flat(terms):
    """Terms as an ordered list of (key, label, value) a reviewer can read down."""
    rows = []

    def add(key, label, value):
        rows.append((key, label, fmt(key.split(".")[-1], value)))

    def obj(prefix, label, d, skip=()):
        for k, v in d.items():
            if k in skip or isinstance(v, (dict, list)):
                continue
            add("%s.%s" % (prefix, k), label if k == "rate" else "%s: %s" % (label, k.replace("_q", "").replace("_bp", "").replace("_", " ")), v)
    for k in ("shape", "agreement_date", "start_date", "end_date"):
        add(k, k.replace("_", " ").capitalize(), terms.get(k))
    for c in terms.get("clauses") or []:
        t = c.get("type")
        name = str(t).replace("_", " ").capitalize()
        if t == "judgment":
            add("judgment.%s.%s" % (c.get("kind"), c.get("milestone") or ""), "Judgment clause", "%s%s" % (
                str(c.get("kind")).replace("_", " "), " on " + c["milestone"] if c.get("milestone") else ""))
            continue
        obj("clauses.%s" % t, name, c, skip=("type",))
        for it in c.get("items") or []:
            obj("clauses.%s.%s" % (t, it.get("id")), "Milestone %s" % it.get("id"), it, skip=("id", "name"))
        for r in c.get("rates") or []:
            obj("clauses.%s.%s" % (t, str(r.get("role")).lower()), "Rate, %s" % r.get("role"), r, skip=("role",))
    for co in terms.get("change_orders") or []:
        cid = "CO-" + "".join(ch for ch in str(co.get("id")) if ch.isdigit())
        for k in ("signed_date", "effective_date"):
            add("%s.%s" % (cid, k), "%s: %s" % (cid, k.replace("_", " ")), co.get(k))
        for op in co.get("ops") or []:
            kind = op.get("op")
            tag = "%s.%s%s" % (cid, kind, "." + str(op.get("role")).lower() if op.get("role") else "")
            label = "%s, %s%s" % (cid, str(kind).replace("_", " "), " (%s)" % op["role"] if op.get("role") else "")
            obj(tag, label, op, skip=("op", "role"))
            for m in op.get("milestones") or []:
                obj("%s.%s" % (tag, m.get("id")), "%s for %s" % (label, m.get("id")), m, skip=("id", "name"))
            if isinstance(op.get("milestone"), dict):
                obj("%s.milestone" % tag, "%s, new milestone %s" % (label, op["milestone"].get("id")), op["milestone"], skip=("name",))
    return rows


TYPED = {"source": "typed"}     # the page's own examples are written out by hand in tests/test_gate_cases.py


def verdict_view(v):
    out = {"result": v["result"], "reason": v["reason"], "text": G.render(v),
           "counterexamples": [{"invariant": c["invariant"], "statement": c["statement"], "text": c["text"]} for c in v["counterexamples"]],
           "obligations": len(v["obligations"]), "elapsed_ms": v["stats"]["elapsed_ms"], "engine": v["stats"]["engine"],
           "unknown": v.get("unknown") or {}}
    cert = v.get("certificate")
    if cert:
        out["certificate"] = {"id": cert["certificate_id"], "prover": cert["prover"], "library": cert["library"],
                              "kind": cert["kind"], "conditions": cert["conditions"], "terms": cert["terms"],
                              "terms_line": G.describe_terms(cert["terms"]),
                              "inputs": cert["inputs"], "assumptions": cert.get("assumptions", []),
                              "obligations": [{"id": o["id"], "statement": o["statement"], "scope": o["scope"], "engine": o["engine"]}
                                              for o in cert["obligations"]]}
    return out


def schedule_view(sched):
    def when(w):
        if w["on"] == "approval":
            return "when %s is approved" % w["milestone"]
        if w["on"] == "final_acceptance":
            return "at final acceptance"
        return "on %s, whatever has happened" % w["date"]
    return [{"id": s["id"], "kind": s["kind"], "what": s.get("milestone") or s["component"], "amount": money(s["amount"]), "when": when(s["when"]),
             "cents": s["amount"], "on": s["when"]["on"], "date": s["when"].get("date"), "milestone": s.get("milestone")} for s in sched]


def input_hashes(terms, history, ledger, action):
    """The same four hashes a certificate carries, so the page can show them for every verdict."""
    return {"terms": io.sha256(terms), "history": io.sha256(history), "ledger": io.sha256(ledger or {}), "action": io.sha256(action)}


def ledger_totals(ledger):
    events, lines = ledger.get("billing_events") or [], ledger.get("recognition") or []
    return {"billed": sum(i["amount"] for e in events for i in e["items"]), "recognised": sum(x["amount"] for x in lines),
            "billing_events": len(events), "recognition_lines": len(lines)}


def plain_reason(x):
    """An uncovered term from the gate, as a short phrase."""
    x = x.replace("'", "")
    if "shape hybrid" in x:
        return "the hybrid contract shape"
    return x.replace("clause ", "").replace("_", " ") + " clause" if x.startswith("clause ") else x.replace("_", " ")


def step1():
    """Two readings of one contract, side by side. No model misread a contract in the extraction
    experiment, so the second reading is one of the misreadings planted by the isolated planter."""
    cid, plant_id = "TM-0003", "X-0144"
    base = os.path.join(DATA, "contracts", cid)
    key = io.read_json(os.path.join(base, "terms.json"))
    a = load(os.path.join(RES, "m3", "extractions", "authored", "claude-opus-5-5", "seed1", cid + ".json"))
    plant = None
    with open(os.path.join(DATA, "redteam", "planted_extraction.jsonl")) as f:
        for line in f:
            r = json.loads(line)
            if r["plant_id"] == plant_id:
                plant = r
    if not a or not plant:
        return None
    ra, rb, rk = (dict((k, (lab, val)) for k, lab, val in flat(t)) for t in (a["terms"], plant["terms"], key))
    order = [k for k, _, _ in flat(a["terms"])] + [k for k in rb if k not in ra]
    rows = [{"label": (ra.get(k) or rb.get(k))[0], "a": ra[k][1] if k in ra else None, "b": rb[k][1] if k in rb else None,
             "key": rk[k][1] if k in rk else None} for k in order]
    for r in rows:
        r["agree"] = r["a"] == r["b"]
    from experiments.m3_evaluate import consequences
    c = consequences(cid, plant["terms"])
    return {"contract_id": cid, "provider": key.get("provider"), "client": key.get("client"), "project": key.get("project_name"),
            "text": io.read_text(os.path.join(base, "text", "authored.md")),
            "reader_a": "Extraction agent (Opus 5.5)", "reader_b": "Second reading (planted misreading)",
            "planted": {"id": plant_id, "description": plant["description"], "by": plant["planted_by"]},
            "rows": rows, "disagreements": sum(not r["agree"] for r in rows), "fields": len(rows),
            "a_matches_key": not [d for d in terms_diff(key, a["terms"]) if d["weight"] == "critical"],
            "if_unconfirmed": {"months": sum(v for k, v in c.items() if k.startswith("clean_posting_under_wrong_terms:")),
                               "wrong_postings": c.get("wrong_actions", 0),
                               "certified_with_wrong_terms": c.get("same_wrong_terms:certified", 0),
                               "stopped_with_confirmed_terms": c.get("confirmed_terms:blocked", 0) + c.get("confirmed_terms:routed", 0),
                               "misbilled_and_certified": money(c.get("certified_under_wrong_terms_abs_billed", 0))}}


def steps234():
    h = T.fp_history(*T.M12)
    terms = T.fp_terms()
    first = T.safe_schedule()
    first[1]["when"] = {"on": "date", "date": "2026-07-31"}
    co = T.demo_change_order()
    blocked = T.action("2026-06-15", kind="change_request", change_order=co, schedule=first)
    revised = T.action("2026-06-15", kind="change_request", change_order=T.demo_change_order(), schedule=T.safe_schedule())
    v2, v3 = G.check(terms, h, T.FP_PRIOR, blocked, provenance=TYPED), G.check(terms, h, T.FP_PRIOR, revised, provenance=TYPED)
    contract = {"name": terms["project_name"], "provider": terms["provider"], "client": terms["client"],
                "summary": ["Fixed fee %s with a 10%% holdback of %s" % (money(24000000), money(2400000))] +
                           ["%s %s: %s, target %s%s" % (m["id"], m["name"], money(m["amount"]), m["target_date"],
                                                         " (approved %s)" % dict(T.M12)[m["id"]] if m["id"] in dict(T.M12) else "")
                            for m in terms["clauses"][1]["items"]]}
    change = ["Move M3's target date to 2026-09-11 and M4's to 2026-10-30", "Extend the term to 2026-11-27"]
    clause = {c["type"]: c for c in terms["clauses"]}
    op = {o["op"]: o for o in co["ops"]}
    fp_in = {"terms": {"fee": clause["fixed_fee"]["total"], "holdback": clause["holdback"]["amount"], "holdback_bp": clause["holdback"]["percent_bp"],
                       "start_date": terms["start_date"], "end_date": terms["end_date"],
                       "milestones": [{"id": m["id"], "name": m["name"], "amount": m["amount"], "target_date": m["target_date"],
                                       "approved": dict(T.M12).get(m["id"])} for m in clause["milestones"]["items"]]},
             "ledger": ledger_totals(T.FP_PRIOR),
             "change_order": {"id": co["id"], "effective_date": co["effective_date"], "end_date": op["extend_term"]["end_date"],
                              "milestones": op["rebaseline"]["milestones"]}}
    two = {"contract": contract, "change": change, "schedule": schedule_view(first), "verdict": verdict_view(v2), "as_of": "2026-06-15",
           "inputs": dict(fp_in, hashes=input_hashes(terms, h, T.FP_PRIOR, blocked))}
    three = {"schedule": schedule_view(T.safe_schedule()), "verdict": verdict_view(v3), "changed_line": "S2",
             "inputs": dict(fp_in, hashes=input_hashes(terms, h, T.FP_PRIOR, revised))}

    tm = T.tm_terms(judgment=True)
    prior = T.tm_prior(already=90 * T.K)
    act = T.action("2026-07-31", *T.july_run())
    v4 = G.check(tm, T.tm_history(), prior, act, provenance=TYPED)
    granted = T.tm_history(determinations=[{"judgment": "J1", "date": "2026-07-20", "granted": True, "amount": 10 * T.K}])
    v4b = G.check(tm, granted, prior, act, provenance=TYPED)
    small = T.tm_history(determinations=[{"judgment": "J1", "date": "2026-07-20", "granted": True, "amount": 2 * T.K}])
    v4c = G.check(tm, small, prior, act, provenance=TYPED)
    cap = next(c for c in tm["clauses"] if c["type"] == "billing_cap")
    billed = sum(i["amount"] for e in prior["billing_events"] for i in e["items"])
    this = sum(i["amount"] for e in act["post"]["billing_events"] for i in e["items"])
    four = {"contract": {"name": tm.get("project_name"), "client": tm.get("client"),
                         "summary": ["Time and materials under a not-to-exceed amount of %s" % money(cap["amount"]),
                                     "Billed before July: %s" % money(billed), "July invoice proposed: %s" % money(this),
                                     "The contract allows billing above the cap if the client finds the overrun reasonable. No decision is recorded."]},
            "verdict": verdict_view(v4), "if_granted": verdict_view(v4b), "if_granted_small": verdict_view(v4c),
            "granted_amount": money(10 * T.K), "small_amount": money(2 * T.K)}
    base_h = T.tm_history()
    role = {a["id"]: a["role"] for a in base_h["assignments"]}
    card = {t["id"]: role[t["assignment"]] for t in base_h["timecards"]}
    four["as_of"] = act["as_of"]
    four["inputs"] = {"terms": {"cap": cap["amount"], "rates": next(c for c in tm["clauses"] if c["type"] == "rate_card")["rates"]},
                      "ledger": ledger_totals(prior),
                      "invoice": {"total": this, "items": [{"role": card.get(i["timecard"]), "hours": i["hours_q"] / 4.0, "rate": i["rate"], "amount": i["amount"]}
                                                           for e in act["post"]["billing_events"] for i in e["items"]]},
                      "hashes": input_hashes(tm, base_h, prior, act)}
    # A granted overrun raises the cap in effect by the amount granted (see the gate's own message for the smaller grant).
    four["decisions"] = [{"amount": d["amount"], "date": d["date"], "cap_in_effect": cap["amount"] + d["amount"], "verdict": verdict_view(v),
                          "history_sha256": io.sha256(hist)}
                         for d, v, hist in ((small["determinations"][0], v4c, small), (granted["determinations"][0], v4b, granted))]
    return two, three, four


def dashboard():
    man = io.read_json(os.path.join(DATA, "manifest.json"))["contracts"]
    test = sorted((m for m in man if m["partition"] == "test"), key=lambda m: m["contract_id"])
    picks = []
    for status, n in (("in_library", 13), ("held_out_variation", 4), ("held_out_shape", 3)):
        group = [m for m in test if m["library_status"] == status]
        step = len(group) / float(n)
        picks += [group[int(i * step)] for i in range(n)]
    lib = Library(level="curated")
    rows, log = [], []
    for m in sorted(picks, key=lambda m: m["contract_id"]):
        cid = m["contract_id"]
        base = os.path.join(DATA, "contracts", cid)
        terms, history, ledger = (io.read_json(os.path.join(base, f)) for f in ("terms.json", "history.json", "ledger.json"))
        c = {"PASS": 0, "judgment": 0, "uncovered": 0, "FAIL": 0}
        why = set()
        for as_of in R.month_points(ledger):
            act = R.billing_action(cid, ledger, as_of)
            v = G.check(terms, history, R.prior_ledger(ledger, as_of), act, library=lib, provenance={"source": "generated"})
            c["PASS" if v["result"] == "PASS" else "FAIL" if v["result"] == "FAIL" else v["reason"]] += 1
            reasons = sorted(set(plain_reason(x) for x in (v.get("unknown") or {}).get("uncovered", [])))
            why.update(reasons)
            post = ledger_totals(act.get("post") or {})
            log.append({"contract_id": cid, "shape": m["shape"].replace("_", " "), "as_of": as_of, "billed": post["billed"], "recognised": post["recognised"],
                        "result": v["result"], "reason": v["reason"], "why": reasons, "obligations": len(v["obligations"]),
                        "ms": v["stats"]["elapsed_ms"], "certificate": ((v.get("certificate") or {}).get("certificate_id") or "")[:16]})
        n = sum(c.values())
        rows.append({"contract_id": cid, "shape": m["shape"].replace("_", " "), "status": m["library_status"], "postings": n,
                     "certified": c["PASS"], "judgment": c["judgment"], "uncovered": c["uncovered"], "blocked": c["FAIL"],
                     "why": sorted(why)})
    tot = {k: sum(r[k] for r in rows) for k in ("postings", "certified", "judgment", "uncovered", "blocked")}
    tot["contracts"] = len(rows)
    tot["contracts_fully_certified"] = sum(r["certified"] == r["postings"] for r in rows)
    return {"rows": rows, "totals": tot, "library": "curated", "log": log}


def h1_view():
    d = load(os.path.join(RES, "h1", "h1_results.json"))
    if not d:
        return None
    names = {"a:brief": "Library, brief rules only", "a:curated": "Library, curated", "a:exact": "Library, with exactness rules"}
    names.update({"b:" + m: "Model-written rules, " + SHORT[m] for m in TIERS})
    names.update({"c:" + m: "Judge with no solver, " + SHORT[m] for m in TIERS})
    rows = []
    for k in list(names):
        arm = d["arms"].get(k)
        if not arm:
            continue
        row = {"gate": names[k], "arm": k[0], "seeds": len(arm["seeds"])}
        for scope in ("in_library", "held_out"):
            o = arm["by_scope"][scope]["over_seeds"]
            row[scope] = {m: {"mean": o[m]["mean"], "min": o[m]["min"], "max": o[m]["max"]} for m in ("catch", "false_alarm", "unknown")}
        rows.append(row)
    n = d["arms"]["a:curated"]["by_scope"]
    return {"rows": rows, "n": {s: {"wrong": list(n[s]["per_seed"].values())[0]["n_wrong"], "clean": list(n[s]["per_seed"].values())[0]["n_clean"]}
                               for s in ("in_library", "held_out")}, "stop_rule": d["stop_rule"]}


def spend():
    sys.path.insert(0, ".")
    from experiments import budget, llm
    rows = {"Extraction (milestone 3)": llm.spent(budget.LOGS["m3"]), "Proposing agent (milestone 4)": llm.spent(budget.LOGS["runs"]) + llm.spent(budget.LOGS["m4"]),
            "Language-model judge (arm c, proposals, H4 gate)": llm.spent(budget.LOGS["judge"]), "Adversarial agent (H4)": llm.spent(budget.LOGS["h4"]),
            "Real contracts": llm.spent(budget.LOGS["real"]),
            "Contracts read in the workbench": llm.spent(budget.LOGS["workbench"])}
    earlier = llm.spent(os.path.join(RES, "h1", "calls.jsonl")) + llm.spent(os.path.join(DATA, "logs", "author_calls.jsonl"))
    return {"since_h1": rows, "since_h1_total": sum(rows.values()), "cap": budget.NEW_CAP_USD, "h1_and_before": earlier}


GATE_SRC_DIRS = ("core", "gate", "invariants", "extract")


def write_gate_src():
    """The gate's own source files in one file, for the copy of the gate that runs in a browser tab.

    The page's worker (ui/gate_worker.js) writes these files into an in-browser Python and imports
    them unchanged, so the rules in the browser are the rules in this repository."""
    files = {}
    for d in GATE_SRC_DIRS:
        for name in sorted(os.listdir(d)):
            if name.endswith(".py"):
                files["%s/%s" % (d, name)] = io.read_text(os.path.join(d, name))
    out = os.path.join("ui", "gate_src.json")
    with open(out, "w") as f:
        json.dump({"note": "generated by ui/build_data.py from core/, gate/, invariants/ and extract/; do not edit",
                   "sha256": io.sha256(files), "files": files}, f, indent=0, sort_keys=True)
        f.write("\n")
    print("wrote %s (%d files, %d KB)" % (out, len(files), os.path.getsize(out) // 1024))


SAMPLE_READINGS = os.path.join(RES, "workbench", "samples")
# long-form contracts from the synthetic set, whose text a model wrote from the term sheet
LONG_FORM = [("FP-0032", "two change orders", "Two change orders: one adds scope, one moves milestones and extends the term."),
             ("TM-0010", "rates changed twice", "Hourly rates changed twice by change order."),
             ("FP-0004", "late-delivery credit", "Has a late-delivery credit, a term the rule library has no rule for.")]


def demo_samples():
    """The example contracts as text: what the generator's template renders from each example's terms."""
    from generator import termsheet
    rows = [("demo-fp", T.fp_terms()), ("demo-tm", T.tm_terms(judgment=True)), ("demo-rt", T.rt_terms())]
    return [{"id": sid, "terms": t, "text": termsheet.render(t)} for sid, t in rows]


def reader():
    """What the page needs to read a contract: the prompt, the sample contracts and saved readings of them."""
    from extract import agent
    from extract import api as X
    models = [m["id"] for m in X.MODELS]
    samples = []
    for d in demo_samples():
        t, readings = d["terms"], {}
        for m in models:
            saved = load(os.path.join(SAMPLE_READINGS, d["id"], m + ".json"))
            if saved and saved["text_sha256"] == io.sha256(d["text"]):
                readings[m] = {"terms": saved["terms"], "reading": dict(saved["reading"], saved="read for this page")}
        samples.append({"id": d["id"], "title": t["project_name"], "shape": t["shape"], "kind": "example",
                        "sub": "The text of this page's %s example, as the data generator's template words it." % T_SHAPE[t["shape"]],
                        "text": d["text"], "readings": readings})
    calls = {}
    path = os.path.join(RES, "m3", "calls.jsonl")
    if os.path.exists(path):
        with open(path) as f:
            for line in filter(str.strip, f):
                c = json.loads(line)
                if c.get("text_source") == "authored" and c.get("seed") == 1 and c.get("contract_id") in [x[0] for x in LONG_FORM]:
                    calls[(c["contract_id"], c["model"])] = c
    for cid, hint, sub in LONG_FORM:
        base = os.path.join(DATA, "contracts", cid)
        if not os.path.exists(os.path.join(base, "text", "authored.md")):
            continue
        text, key, readings = io.read_text(os.path.join(base, "text", "authored.md")), io.read_json(os.path.join(base, "terms.json")), {}
        for m in models:
            got, c = load(os.path.join(RES, "m3", "extractions", "authored", m, "seed1", cid + ".json")), calls.get((cid, m))
            if got and got.get("terms") and c and c.get("user") == text and c.get("system_sha256") == io.sha256(agent.system_prompt()):
                readings[m] = {"terms": got["terms"], "reading": {
                    "model": m, "model_served": c.get("model_served") or m, "at": c.get("logged_at"), "latency_s": c.get("latency_s"),
                    "cost_usd": c.get("cost_usd"), "usage": c.get("usage"), "stop_reason": c.get("stop_reason"),
                    "system_sha256": c["system_sha256"], "text_sha256": io.sha256(text), "saved": "from the extraction experiment"}}
        samples.append({"id": cid, "title": key["project_name"], "shape": key["shape"], "kind": "long", "hint": hint, "sub": sub, "text": text, "readings": readings})
    f1 = load(os.path.join(RES, "f1", "f1_results.json")) or {}
    planted, alarms = (f1.get("planted") or {}).get("all") or {}, f1.get("false_alarms") or {}
    return {"prompt": agent.system_prompt(), "prompt_sha256": io.sha256(agent.system_prompt()), "models": X.MODELS, "default_model": X.DEFAULT_MODEL,
            "max_chars": X.MAX_TEXT, "samples": samples,
            # what the three checks that need no posting history did in the F1 experiment
            "tested": {"misreadings": planted.get("misreadings"), "caught": (planted.get("no_replay") or {}).get("caught"),
                       "correct_readings": sum(v.get("n", 0) for v in alarms.values()), "false_alarms": sum(v.get("any", 0) for v in alarms.values())}}


T_SHAPE = {"fixed_price": "fixed-price", "time_and_materials": "time-and-materials", "retainer": "retainer"}


def workbench():
    """Starting points for the workbench: whole inputs, as the gate takes them."""
    fp, fp_h = T.fp_terms(), T.fp_history(*T.M12)
    first = T.safe_schedule()
    first[1]["when"] = {"on": "date", "date": "2026-07-31"}
    tm = T.tm_terms(judgment=True)
    out = [
        {"id": "fp-change", "title": "Change order on a fixed-price project", "shape": "fixed_price", "sample": "demo-fp",
         "sub": "CO-1 moves two milestones and extends the term. One revenue entry is left on its old date.",
         "terms": fp, "history": fp_h, "ledger": T.FP_PRIOR,
         "action": T.action("2026-06-15", kind="change_request", change_order=T.demo_change_order(), schedule=first)},
        {"id": "fp-invoice", "title": "Milestone invoice", "shape": "fixed_price", "sample": "demo-fp",
         "sub": "M3 was approved on July 22. Bill it and recognise it in July.",
         "terms": fp, "history": T.fp_history(*T.M12, ("M3", "2026-07-22")), "ledger": T.FP_PRIOR,
         "action": T.action("2026-07-31", [T.ev("BE-3", "2026-07-22", T.ms_item("BEI-3", "M3", 40 * T.K))],
                            [T.line("RT-3", "2026-07", 40 * T.K, type="milestone", milestone="M3")])},
        {"id": "tm-invoice", "title": "Time-and-materials invoice over the cap", "shape": "time_and_materials", "sample": "demo-tm",
         "sub": "July's hours take billing past the not-to-exceed amount. No decision on the overrun is recorded.",
         "terms": tm, "history": T.tm_history(), "ledger": T.tm_prior(already=90 * T.K), "action": T.action("2026-07-31", *T.july_run())},
        {"id": "rt-march", "title": "Retainer month with a true-up", "shape": "retainer", "sample": "demo-rt",
         "sub": "March's fee, and the quarter's hours above the included amount.",
         "terms": T.rt_terms(), "history": T.rt_history(), "ledger": T.RT_PRIOR, "action": T.march(80)},
    ]
    for t in out:
        t["action"]["action_id"] = "%s@%s" % (t["terms"]["contract_id"], t["action"]["as_of"])
        t["action"]["contract_id"] = t["terms"]["contract_id"]
        v = G.check(t["terms"], t["history"], t["ledger"], t["action"], provenance=TYPED)
        t["expected"] = {"result": v["result"], "reason": v["reason"], "obligations": len(v["obligations"])}
    return {"templates": out}


def main():
    two, three, four = steps234()
    m3 = load(os.path.join(RES, "m3", "m3_results.json"), {})
    m4 = load(os.path.join(RES, "runs", "m4_proposals.json"), {})
    demo = {
        "generated": datetime.date.today().isoformat(),
        "walkthrough": {"step1": step1(), "step2": two, "step3": three, "step4": four},
        "dashboard": dashboard(),
        "h3": load(os.path.join(RES, "h3", "h3_results.json")),
        "h1": h1_view(),
        "m3": {"summary": m3.get("summary"), "planted": {k: {"records": v["records"], "all": v["by_class"].get("all")} for k, v in (m3.get("planted") or {}).items()},
               "confirm_step": m3.get("confirm_step")},
        "m4": {"summary": m4.get("summary"), "by_seeds": m4.get("by_seeds")},
        "h4": load(os.path.join(RES, "h4", "h4_results.json")),
        "h5": load(os.path.join(RES, "h5", "h5_results.json")),
        "spend": spend(),
        "workbench": workbench(),
        "reader": reader(),
    }
    if demo["h4"]:
        demo["h4"].pop("episodes", None) if False else None
    out = os.path.join("ui", "data.js")
    with open(out, "w") as f:
        f.write("// generated by ui/build_data.py; do not edit\nwindow.DEMO = ")
        json.dump(demo, f, separators=(",", ":"))
        f.write(";\n")
    w = demo["walkthrough"]
    print("wrote %s (%d KB)" % (out, os.path.getsize(out) // 1024))
    write_gate_src()
    print("workbench:", [(t["id"], t["expected"]["result"], t["expected"]["obligations"]) for t in demo["workbench"]["templates"]])
    print("reader samples:", [(x["id"], len(x["text"]), sorted(SHORT.get(m, m) for m in x["readings"])) for x in demo["reader"]["samples"]], demo["reader"]["tested"])
    print("step 1:", w["step1"] and (w["step1"]["contract_id"], "fields", w["step1"]["fields"], "disagreements", w["step1"]["disagreements"],
                                    "A right", w["step1"]["a_matches_key"], w["step1"]["if_unconfirmed"],
                                    [r for r in w["step1"]["rows"] if not r["agree"]]))
    print("step 2:", w["step2"]["verdict"]["result"], [c["text"] for c in w["step2"]["verdict"]["counterexamples"]][:1])
    print("step 3:", w["step3"]["verdict"]["result"], "certificate", w["step3"]["verdict"].get("certificate", {}).get("id", "")[:16],
          "obligations", len(w["step3"]["verdict"].get("certificate", {}).get("obligations", [])))
    print("step 4:", w["step4"]["verdict"]["result"], w["step4"]["verdict"]["reason"], "| if granted:", w["step4"]["if_granted"]["result"],
          "| if granted too little:", w["step4"]["if_granted_small"]["result"])
    print("dashboard:", demo["dashboard"]["totals"])


if __name__ == "__main__":
    main()
