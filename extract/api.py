"""JSON in, JSON out: reading a contract's text, behind the demo page's workbench.

    check(request)   the no-model checks on a reading (extract/checks.py): do the terms agree with
                     themselves, is every figure in the terms stated in the text, is every amount,
                     percentage and date in the text used by a term. Also where in the text each
                     figure is stated, so the page can show it beside the term.
    read(request)    one model call (extract/agent.py): contract text in, terms out, then check().
    request(request) the request read() would send, for a page that makes the model call itself:
                     where there is no server holding a key, a visitor can supply their own and
                     their browser sends this request straight to the Anthropic API.
    parsed(request)  what read() does after the model call: the API's reply in, terms and checks out.
    info()           whether read() can run here, with which models and under what spending limit.

A check request is {"terms": ..., "text": "..."}; a read request is {"text": "...", "model": "..."}.

check() uses no model and no solver, so it also runs in the copy of the gate that a browser tab
loads. read() needs the `anthropic` package and an API key, so it runs only behind the local
server (ui/serve.py). It keeps no contract text: the call log records sizes, hashes, tokens and
cost, not the text or the reply.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.io import sha256
from extract import agent
from extract import checks as C

MODELS = [{"id": "claude-opus-5-5", "label": "Opus 5.5"}, {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5"},
          {"id": "claude-haiku-5-5", "label": "Haiku 5.5"}]
DEFAULT_MODEL = "claude-opus-5-5"
MAX_TEXT = 150000        # characters of contract text read in one call
MAX_OUTPUT_TOKENS = 20000  # as in the extraction experiment
RAW_LIMIT = 4000         # characters of an unreadable reply sent back to the page

CONFIG: Dict[str, Any] = {"limit_usd": 2.0}     # how much one run of the local server may spend on reading
_LOCK = threading.Lock()
_GUARD: Any = None                             # experiments.llm.Budget, made at the first read

CHECKS = [("consistency", "The terms agree with themselves"),
          ("grounding", "Every figure in the terms is stated in the text"),
          ("coverage", "Every amount, percentage and date in the text is used by a term")]
RULE_TEXT = {
    "dates_in_order": "The agreement, start and end dates are out of order.",
    "fee_identity": "The milestone amounts plus the holdback do not add up to the fee.",
    "holdback_matches_percent": "The holdback amount is not the stated percentage of the fee.",
    "change_order_dates": "A change order's dates are out of order.",
    "add_scope_identity": "A change order's fee increase is not its new milestone plus its holdback increase.",
    "references_resolve": "A term refers to something that does not exist.",
    "fee_identity_after_change_orders": "After a change order, the milestones plus the holdback no longer add up to the fee.",
    "clauses_fit_shape": "The clauses do not fit the kind of contract.",
    "positive_values": "A value is zero, negative or more than 100%.",
    "unique_ids": "An id is used twice.",
    "term_extension_later": "A term extension does not move the end date later.",
    "milestone_dates_in_term": "A milestone's target date is outside the term.",
}
MONEY_RULES = {"fee_identity", "holdback_matches_percent", "add_scope_identity", "fee_identity_after_change_orders"}
NAME_KEYS = ("project_name", "provider", "client")
_CONTAINERS = {"clauses", "items", "rates", "ops", "change_orders", "milestones"}


# ---- check ---------------------------------------------------------------------------------------

def _label(path: str) -> str:
    """'clauses[milestones].items[M1].amount' as 'Milestones · M1 · amount'."""
    out: List[str] = []
    for part in path.split("."):
        name, _, rest = part.partition("[")
        tag = rest[:-1] if rest.endswith("]") else ""
        if name in _CONTAINERS:         # a list: name its row, not the list
            if tag:
                out.append(tag.replace("_", " ") if tag == tag.lower() else tag)
            continue
        for suffix in ("_bp", "_q"):
            if name.endswith(suffix):
                name = name[:-len(suffix)]
        out.append(name.replace("_", " "))
    text = " · ".join(out)
    return text[:1].upper() + text[1:]


def _detail(rule: str, detail: str) -> str:
    """A consistency finding's detail for a reader: the checks write amounts in cents."""
    if rule not in MONEY_RULES:
        return detail
    dollars = lambda m: "$" + format(int(m.group(1)) / 100.0, ",.2f").replace(".00", "")  # noqa: E731
    return re.sub(r"(?<![\w.$-])(\d+)(?![\d%.])", dollars, detail).replace(" != ", " does not equal ")


def _utf16(text: str) -> Callable[[int], int]:
    """Offsets as the page counts them. A browser counts a character outside the basic plane as two."""
    if all(ord(c) <= 0xFFFF for c in text):
        return lambda i: i
    table, n = [0], 0
    for c in text:
        n += 2 if ord(c) > 0xFFFF else 1
        table.append(n)
    return lambda i: table[i]


def check(req: Dict[str, Any]) -> Dict[str, Any]:
    """The three no-model checks on these terms against this text, and where each figure is stated."""
    terms, text = req.get("terms"), req.get("text")
    if not isinstance(terms, dict) or not isinstance(terms.get("clauses"), list):
        return {"ok": False, "error": "There are no terms to check."}
    text = text if isinstance(text, str) else ""
    has_text = bool(text.strip())
    out: Dict[str, Any] = {"ok": True, "has_text": has_text, "checks": [], "values": [], "figures": [],
                           "hashes": {"terms": sha256(terms), "text": sha256(text)}}
    try:
        found = {"consistency": C.consistency(terms),
                 "grounding": C.grounding(terms, text) if has_text else [],
                 "coverage": C.coverage(terms, text) if has_text else []}
        values = C.term_values(terms)
        spans = C.figure_spans(text) if has_text else []
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        return {"ok": False, "error": "These terms could not be checked (%s: %s). A value is probably missing or of the wrong kind."
                                      % (type(exc).__name__, exc)}
    at = _utf16(text)
    where: Dict[Any, List[List[int]]] = {}
    for kind, value, a, b in spans:
        where.setdefault((kind, value), []).append([at(a), at(b)])
    ungrounded = {f["field"] for f in found["grounding"]}
    used = set()
    for path, kind, value in values:
        used.add((kind, value))
        out["values"].append({"path": path, "label": _label(path), "kind": kind, "show": C._show(kind, value),
                              "grounded": path not in ungrounded, "spans": where.get((kind, value), []) if has_text else []})
    low = text.lower()
    if len(low) != len(text):       # keep offsets: lower-case only the characters that stay one character
        low = "".join(c.lower() if len(c.lower()) == 1 else c for c in text)
    for key in NAME_KEYS:
        name = terms.get(key)
        if isinstance(name, str) and name.strip() and has_text:
            hits, i, needle = [], 0, name.strip().lower()
            while len(hits) < 20:
                i = low.find(needle, i)
                if i < 0:
                    break
                hits.append([at(i), at(i + len(needle))])
                i += len(needle)
            out["values"].append({"path": key, "label": _label(key), "kind": "name", "show": name.strip(), "grounded": True, "spans": hits})
    # the figures to mark in the text: every amount, percentage and date, and any hours or count a term uses
    taken: List[List[int]] = []
    for kind, value, a, b in spans:
        if kind in ("money", "percent", "date"):
            out["figures"].append({"kind": kind, "show": C._show(kind, value), "start": at(a), "end": at(b), "used": (kind, value) in used})
            taken.append([a, b])
    for kind, value, a, b in spans:
        if kind in ("hours", "count") and (kind, value) in used and not any(a < y and x < b for x, y in taken):
            out["figures"].append({"kind": kind, "show": C._show(kind, value), "start": at(a), "end": at(b), "used": True})
            taken.append([a, b])
    out["figures"].sort(key=lambda f: f["start"])
    labels = {v["path"]: v["label"] for v in out["values"]}
    for cid, title in CHECKS:
        rows = []
        for f in found[cid]:
            if cid == "consistency":
                rows.append({"text": RULE_TEXT.get(f["rule"], f["rule"]), "detail": _detail(f["rule"], f["detail"]), "rule": f["rule"]})
            elif cid == "grounding":
                rows.append({"text": "%s (%s) is not stated anywhere in the text." % (labels.get(f["field"], f["field"]), f["value"]), "path": f["field"]})
            else:
                rows.append({"text": "%s is in the text, but no term uses it." % f["value"], "kind": f["kind"], "show": f["value"]})
        out["checks"].append({"id": cid, "title": title, "findings": rows, "skipped": cid != "consistency" and not has_text})
    out["open"] = sum(len(c["findings"]) for c in out["checks"])
    return out


# ---- read ----------------------------------------------------------------------------------------

EFFORT = "medium"        # as experiments/llm.py sends, so a reading here is the kind the experiment measured
# USD per million tokens (input, output, cache read), for the cost shown beside a reading made in the
# browser. The same figures as experiments/llm.py, which the copy of this file in a browser tab cannot import.
_PRICES = {"claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-sonnet-5-5": (2.00, 10.00, 0.10), "claude-opus-5-5": (4.00, 20.00, 0.20)}


def _validate(req: Dict[str, Any]):
    text, model = req.get("text"), req.get("model") or DEFAULT_MODEL
    if not isinstance(text, str) or not text.strip():
        return None, None, "There is no contract text to read."
    if len(text) > MAX_TEXT:
        return None, None, "This text is %s characters; the reader takes up to %s." % (format(len(text), ","), format(MAX_TEXT, ","))
    if model not in [m["id"] for m in MODELS]:
        return None, None, "Unknown model %r." % model
    return text, model, None


def request(req: Dict[str, Any]) -> Dict[str, Any]:
    """The Messages API request for reading this text: the same prompt, limits and effort as read()."""
    text, model, why = _validate(req)
    if why:
        return {"ok": False, "error": why}
    system = agent.system_prompt()
    return {"ok": True, "system_sha256": sha256(system), "text_sha256": sha256(text),
            "body": {"model": model, "max_tokens": MAX_OUTPUT_TOKENS,
                     "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                     "messages": [{"role": "user", "content": text}], "output_config": {"effort": EFFORT}}}


def parsed(req: Dict[str, Any]) -> Dict[str, Any]:
    """Terms and checks from the API's reply to request(). `response` is the reply as JSON."""
    text, model, why = _validate(req)
    if why:
        return {"ok": False, "error": why}
    msg = req.get("response")
    if not isinstance(msg, dict) or not isinstance(msg.get("content"), list):
        err = (msg or {}).get("error") if isinstance(msg, dict) else None
        detail = err.get("message") if isinstance(err, dict) else None
        return {"ok": False, "error": "The model call failed%s" % (" (%s)." % str(detail)[:300] if detail else ".")}
    u = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
    usage = {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    pin, pout, pread = _PRICES[model]
    cost = (usage["input_tokens"] * pin + usage["cache_creation_input_tokens"] * pin * 1.25
            + usage["cache_read_input_tokens"] * pread + usage["output_tokens"] * pout) / 1e6
    output = "".join(b.get("text") or "" for b in msg["content"] if isinstance(b, dict) and b.get("type") == "text")
    rec = {"ok": msg.get("stop_reason") == "end_turn", "output": output, "usage": usage, "cost_usd": round(cost, 6),
           "latency_s": req.get("latency_s"), "stop_reason": msg.get("stop_reason"), "model_served": msg.get("model")}
    return _finish(rec, text, model, sha256(text), via="browser")


def _finish(rec: Dict[str, Any], text: str, model: str, text_sha: str, via: str) -> Dict[str, Any]:
    """From a completed model call to terms and their checks. Shared by read() and parsed()."""
    system = agent.system_prompt()
    reading = {"model": model, "model_served": rec.get("model_served") or model, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "latency_s": rec.get("latency_s"), "cost_usd": rec.get("cost_usd", 0.0), "usage": rec.get("usage") or {},
               "stop_reason": rec.get("stop_reason"), "system_sha256": sha256(system), "text_sha256": text_sha, "via": via}
    if not rec.get("ok"):
        why = {"refusal": "The model declined to read this text.", "max_tokens": "The model's reply was cut off before it finished."}.get(
            rec.get("stop_reason"), "The model call failed (%s)." % (rec.get("error") or rec.get("stop_reason") or "no reply"))
        return {"ok": False, "error": why, "reading": reading}
    terms, why = agent.parse(rec.get("output") or "")
    if terms is None:
        return {"ok": False, "error": "The model's reply could not be read as terms (%s)." % why, "reading": reading,
                "raw": (rec.get("output") or "")[:RAW_LIMIT]}
    return {"ok": True, "terms": terms, "reading": reading, "check": check({"terms": terms, "text": text})}


def _credentials() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or os.path.isdir(os.path.expanduser("~/.config/anthropic")))


def status() -> Dict[str, Any]:
    """Whether a contract can be read here, and what limits apply."""
    out: Dict[str, Any] = {"available": False, "why": "", "models": MODELS, "default": DEFAULT_MODEL, "max_chars": MAX_TEXT,
                           "limit_usd": CONFIG["limit_usd"], "prompt_sha256": sha256(agent.system_prompt())}
    try:
        import anthropic  # noqa: F401
        from experiments import llm  # noqa: F401
    except ImportError:
        out["why"] = "Reading a contract needs the model client, which is not installed here. Run make setup."
        return out
    if not _credentials():
        out["why"] = "Reading a contract needs an API key. Set ANTHROPIC_API_KEY and start make ui again."
        return out
    out["available"] = True
    if _GUARD is not None:
        out["spent_usd"] = round(_GUARD.used - _GUARD.start, 6)
    return out


def configure(limit_usd: Optional[float] = None) -> None:
    """Set how much this run may spend on reading. Call before the first read."""
    if limit_usd is not None:
        CONFIG["limit_usd"] = max(0.0, float(limit_usd))


def _guard():
    """The spending guard for this run: the experiments' shared cap, or this run's limit if that comes first."""
    global _GUARD
    with _LOCK:
        if _GUARD is None:
            from experiments import budget
            _GUARD = budget.budget(CONFIG["limit_usd"])
            _GUARD.start = _GUARD.used
        return _GUARD


def _call_model(model: str, text: str, meta: Dict[str, Any], guard: Any) -> Dict[str, Any]:
    import anthropic
    from experiments import budget, llm
    return llm.call(anthropic.Anthropic(), model, agent.system_prompt(), text, budget.LOGS["workbench"], meta,
                    max_tokens=MAX_OUTPUT_TOKENS, tries=2, timeout=240.0, budget=guard, keep_text=False)


def read(req: Dict[str, Any], call: Optional[Callable[..., Dict[str, Any]]] = None, guard: Any = None) -> Dict[str, Any]:
    """Read a contract: one model call with the extraction prompt, then the no-model checks.

    `call` and `guard` are for tests; by default the call goes to the model and the guard is this run's."""
    text, model, why = _validate(req)
    if why:
        return {"ok": False, "error": why}
    if call is None:
        st = status()
        if not st["available"]:
            return {"ok": False, "unavailable": True, "error": st["why"]}
    from experiments import llm
    guard = guard if guard is not None else _guard()
    system = agent.system_prompt()
    price_in, price_out, _ = llm.PRICES[model]
    worst = ((len(system) + len(text)) / 3.0 * price_in * 1.25 + MAX_OUTPUT_TOKENS * price_out) / 1e6
    if not guard.allow(worst):
        start = getattr(guard, "start", 0.0)
        return {"ok": False, "error": "Reading has reached its spending limit: $%.2f spent in this run, and this call could cost up to "
                                      "$%.2f more, against a limit of $%.2f. Restart make ui, or raise --read-limit-usd."
                                      % (guard.used - start, worst, guard.cap - start)}
    meta = {"experiment": "workbench", "arm": "read", "text_sha256": sha256(text), "text_chars": len(text)}
    rec = (call or _call_model)(model, text, meta, guard)
    return _finish(rec, text, model, meta["text_sha256"], via="server")


def info() -> Dict[str, Any]:
    return {"ok": True, "reader": status()}


def handle(kind: str, body: str) -> str:
    """One call from the page: kind is "check", "read", "request", "parsed" or "reader"; body and the answer are JSON text."""
    try:
        if kind == "reader":
            return json.dumps(info())
        req = json.loads(body) if body else {}
        if not isinstance(req, dict):
            raise ValueError("The request must be a JSON object.")
        if kind == "check":
            return json.dumps(check(req))
        if kind == "read":
            return json.dumps(read(req))
        if kind == "request":
            return json.dumps(request(req))
        if kind == "parsed":
            return json.dumps(parsed(req))
        return json.dumps({"ok": False, "error": "Unknown call %r." % kind})
    except Exception as exc:  # never let a bad request take the server down
        return json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
