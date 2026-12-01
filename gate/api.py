"""JSON in, JSON out: the entry points behind the demo page's workbench.

    rules(request)   what the library would have to prove for these inputs. Nothing is solved.
    run(request)     the gate's verdict, with the SMT-LIB script of every obligation it proved.
    replay(request)  a check on the terms themselves: would each month already on the ledger still
                     pass the gate under them? A month that would now be rejected points at a
                     misread term (or at a wrong posting). No model and no answer key.
    info()           versions of the gate, the library and the prover.

A request is {"terms": ..., "history": ..., "ledger": ..., "action": ..., "level": "curated",
"provenance": {...}}. `provenance` is optional: where the terms came from and who confirmed them
(gate.terms_record). The gate refuses model-read terms nobody has confirmed, and writes the record
into every certificate.

The same file serves both places the workbench can run: the local server (`ui/serve.py`, started
by `make ui`) imports it, and the copy of the gate that runs in a browser tab loads it unchanged.
Neither adds a rule or a shortcut: `run` is `gate.check` and `rules` lists what `gate.check`
would be asked to prove.
"""
from __future__ import annotations

import json
import sys
from typing import Any, Dict, List

from core import dates as D
from core.io import sha256
from gate import gate as G
from invariants import smt
from invariants.base import Ctx
from invariants.library import LEVELS, LIBRARY_VERSION, Library

FORMULA_LIMIT = 6000     # characters of one formula sent to the page
SCRIPT_LIMIT = 200000    # characters of one SMT-LIB script sent to the page


def info() -> Dict[str, Any]:
    return {"ok": True, "gate_version": G.GATE_VERSION, "library_version": LIBRARY_VERSION, "levels": list(LEVELS),
            "z3": smt.Z3_VERSION, "python": sys.version.split()[0], "platform": sys.platform}


def _parts(req: Dict[str, Any]):
    terms, action = req.get("terms"), req.get("action")
    if not isinstance(terms, dict) or not isinstance(terms.get("clauses"), list) or not isinstance(terms.get("shape"), str):
        raise ValueError("The contract needs a shape and a list of clauses.")
    if not isinstance(action, dict):
        raise ValueError("There is no action to check.")
    history = req.get("history") if isinstance(req.get("history"), dict) else {}
    ledger = req.get("ledger") if isinstance(req.get("ledger"), dict) else {}
    level = req.get("level") or "curated"
    if level not in LEVELS:
        raise ValueError("Unknown rule set %r." % level)
    prov = req.get("provenance")
    if prov is not None and not isinstance(prov, dict):
        raise ValueError("The record of where the terms came from must be an object.")
    return terms, history, ledger, action, Library(level=level), prov


def _hashes(terms, history, ledger, action) -> Dict[str, str]:
    return {"terms": sha256(terms), "history": sha256(history), "ledger": sha256(ledger or {}), "action": sha256(action)}


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n; ... %d more characters not shown" % (len(text) - limit)


def rules(req: Dict[str, Any]) -> Dict[str, Any]:
    """Every obligation the library builds for these inputs, as a statement, a formula and a script.

    Nothing is proved here. `stage` says how far the gate would get before it starts proving:
    malformed (it would reject the action), uncovered (it would answer UNKNOWN), or ready.
    """
    try:
        terms, history, ledger, action, library, prov = _parts(req)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    out: Dict[str, Any] = {"ok": True, "stage": "ready", "problems": [], "uncovered": [], "obligations": [],
                           "unconfirmed": [], "unsigned": [], "conditions": [], "terms": None,
                           "assumptions": [], "judgments": [], "level": library.level,
                           "hashes": _hashes(terms, history, ledger, action)}
    try:
        out["problems"] = G._malformed(terms, ledger, action)
        if not out["problems"]:
            out["uncovered"] = library.uncovered(terms, action)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        out["problems"] = ["The inputs could not be read (%s: %s)." % (type(exc).__name__, exc)]
    if out["problems"]:
        out["stage"] = "malformed"
        return out
    reason, items, out["terms"] = G.routed(terms, action, prov)
    if reason == "unconfirmed":
        out["unconfirmed"] = items
    elif reason == "unsigned":
        out["unsigned"] = [i["text"] for i in items]
    elif action.get("change_order") is not None:
        out["conditions"] = ["Change order %s is proposed, not signed. The certificate would hold only if it is signed "
                             "as written, and would clear nothing to be posted."
                             % action["change_order"].get("id")]
    if out["uncovered"]:
        out["stage"] = "uncovered"
        if library.module_for(terms["shape"]) is None:
            return out
    if reason:
        out["stage"] = reason
    try:
        ctx = Ctx(terms, history, ledger, action)
        obligations = library.obligations(ctx)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        if out["stage"] in ("ready", "unconfirmed", "unsigned"):
            out["stage"] = "malformed"
            out["problems"] = ["The action could not be interpreted (%s: %s)." % (type(exc).__name__, exc)]
        return out
    unknowns = smt.free_vars(ctx.assume)
    for ob in obligations:
        names = smt.free_vars([ob.formula])
        script = smt.smt2(ob.formula, ctx.assume)
        out["obligations"].append({
            "id": ob.id, "invariant": ob.invariant, "statement": ob.statement, "mode": ob.mode, "tier": ob.tier,
            "formula": _clip(smt.to_text(ob.formula, FORMULA_LIMIT), FORMULA_LIMIT),
            "unknowns": sorted(names), "smt2": _clip(script, SCRIPT_LIMIT), "smt2_sha256": sha256(script)})
    out["assumptions"] = list(ctx.notes)
    out["n_assumptions"] = len(ctx.assume)
    out["n_unknowns"] = len(unknowns)
    out["judgments"] = [dict(v) for _, v in sorted(ctx.free_judgments.items())]
    return out


def run(req: Dict[str, Any]) -> Dict[str, Any]:
    """The gate's verdict for these inputs. Scripts are kept so the page can show what was proved."""
    try:
        terms, history, ledger, action, library, prov = _parts(req)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        verdict = G.check(terms, history, ledger, action, library=library, keep_smt2=True, provenance=prov)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return {"ok": False, "error": "The inputs could not be read (%s: %s)." % (type(exc).__name__, exc)}
    cert = verdict.get("certificate")
    if cert:
        for row in cert["obligations"]:
            if "smt2" in row:
                row["smt2"] = _clip(row["smt2"], SCRIPT_LIMIT)
    return {"ok": True, "verdict": verdict, "text": G.render(verdict), "level": library.level,
            "hashes": _hashes(terms, history, ledger, action)}


REPLAY_MONTHS = 36      # the most recent months replayed in one call


def replay(req: Dict[str, Any]) -> Dict[str, Any]:
    """Each month already on the ledger, put to the gate again under these terms.

    The ledger is cut at each month end: what was posted before that month is the prior ledger and
    that month's entries are the action. FAIL (or terms the gate cannot read) counts as rejected;
    UNKNOWN does not, because a term the library has no rule for is not evidence of a misreading.
    """
    terms = req.get("terms")
    if not isinstance(terms, dict) or not isinstance(terms.get("clauses"), list) or not isinstance(terms.get("shape"), str):
        return {"ok": False, "error": "The contract needs a shape and a list of clauses."}
    history = req.get("history") if isinstance(req.get("history"), dict) else {}
    ledger = req.get("ledger") if isinstance(req.get("ledger"), dict) else {}
    level = req.get("level") or "curated"
    if level not in LEVELS:
        return {"ok": False, "error": "Unknown rule set %r." % level}
    library = Library(level=level)
    try:
        events = [e for e in ledger.get("billing_events") or [] if isinstance(e.get("date"), str)]
        lines = [ln for ln in ledger.get("recognition") or [] if isinstance(ln.get("period"), str)]
        months = sorted({D.month_of(e["date"]) for e in events} | {ln["period"] for ln in lines})
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return {"ok": False, "error": "The ledger could not be read (%s: %s)." % (type(exc).__name__, exc)}
    out: Dict[str, Any] = {"ok": True, "level": level, "has_postings": bool(months), "months": [], "rejected": 0, "findings": [],
                           "skipped_earlier_months": max(0, len(months) - REPLAY_MONTHS)}
    for m in months[-REPLAY_MONTHS:]:
        row: Dict[str, Any] = {"month": m, "label": m}
        try:
            first, last = D.month_start(m), D.month_end(m)
            row["label"] = D.month_label(m)
            prior = {"schema": "ledger/1", "billing_events": [e for e in events if e["date"] < first],
                     "recognition": [ln for ln in lines if ln["period"] < m]}
            action = {"schema": "action/1", "action_id": "replay@%s" % last, "contract_id": terms.get("contract_id"),
                      "type": "billing_schedule", "as_of": last,
                      "post": {"billing_events": [e for e in events if first <= e["date"] <= last],
                               "recognition": [ln for ln in lines if ln["period"] == m]}}
            v = G.check(terms, history, prior, action, library=library)
            row.update(result=v["result"], reason=v["reason"], texts=[c["text"] for c in v["counterexamples"]][:3])
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
            row.update(result="ERROR", reason="unreadable", texts=["The gate could not read this month under these terms (%s)." % type(exc).__name__])
        out["months"].append(row)
        if row["result"] in ("FAIL", "ERROR"):
            out["rejected"] += 1
            out["findings"].append({"text": "The entries posted for %s would be rejected under these terms." % row["label"],
                                    "detail": row["texts"][0] if row["texts"] else "", "month": m})
    return out


def handle(kind: str, body: str) -> str:
    """One call from the page: kind is "info", "rules", "run" or "replay"; body and the answer are JSON text."""
    try:
        if kind == "info":
            return json.dumps(info())
        req = json.loads(body) if body else {}
        if not isinstance(req, dict):
            raise ValueError("The request must be a JSON object.")
        if kind == "rules":
            return json.dumps(rules(req))
        if kind == "run":
            return json.dumps(run(req))
        if kind == "replay":
            return json.dumps(replay(req))
        return json.dumps({"ok": False, "error": "Unknown call %r." % kind})
    except Exception as exc:  # never let a bad request take the engine down
        return json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
