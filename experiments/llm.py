"""Logged model calls for the experiments.

Needs the `anthropic` package (in requirements.txt; the experiments were run under the
system python3). Every call is appended to a JSONL log with the prompt, the
model id, the output, latency, token usage and cost, as the build brief requires.
The one exception is the demo page's contract reader, which passes keep_text=False:
its log lines carry hashes and sizes in place of the text and the reply, because what
a person pastes into the page should not end up in a file in a public repository.

Requests are not streamed: on a slow link a streamed reply costs many times the
bytes of the final message. Refusal fallbacks are deliberately off, because a
fallback would silently replace the model under test with another one.
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from typing import Any, Dict, Optional

from core import io

# USD per million tokens, cached 2026-11-03 from the Claude API reference.
# (input, output, cache read). Cache writes are billed at 1.25 x input.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01),      # cache-read price assumed at 10% of input
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-fable-5-2": (8.00, 40.00, 0.20),
}
TIERS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
_LOCK = threading.Lock()


def cost_usd(model: str, usage: Dict[str, int]) -> float:
    pin, pout, pread = PRICES[model]
    return (usage.get("input_tokens", 0) * pin
            + usage.get("cache_creation_input_tokens", 0) * pin * 1.25
            + usage.get("cache_read_input_tokens", 0) * pread
            + usage.get("output_tokens", 0) * pout) / 1e6


def spent(log_path: str) -> float:
    if not os.path.exists(log_path):
        return 0.0
    total = 0.0
    with open(log_path) as f:
        for line in f:
            if line.strip():
                total += json.loads(line).get("cost_usd", 0.0)
    return total


class Budget:
    """A hard spending cap shared by concurrent workers."""

    def __init__(self, cap_usd: float, already: float = 0.0) -> None:
        self.cap, self.used = cap_usd, already

    def allow(self, worst_case: float) -> bool:
        with _LOCK:
            return self.used + worst_case <= self.cap

    def add(self, amount: float) -> None:
        with _LOCK:
            self.used += amount


def call(client: Any, model: str, system: str, user: str, log_path: str, meta: Dict[str, Any],
         max_tokens: int = 40000, effort: str = "medium", tries: int = 5, timeout: float = 1500.0,
         budget: Optional[Budget] = None, keep_text: bool = True) -> Dict[str, Any]:
    """One request, with backoff for a poor connection. Returns and logs a record.

    With keep_text=False the returned record is complete but the logged one has hashes and
    lengths in place of the prompt text and the reply."""
    import anthropic
    delay, err = 5.0, ""
    for attempt in range(1, tries + 1):
        t0 = time.time()
        try:
            msg = client.with_options(timeout=timeout, max_retries=0).messages.create(
                model=model, max_tokens=max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config={"effort": effort},
            )
            usage = {k: getattr(msg.usage, k, 0) or 0 for k in
                     ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
            text = "".join(b.text for b in msg.content if b.type == "text")
            rec = dict(meta, model=model, model_served=msg.model, effort=effort, stop_reason=msg.stop_reason,
                       ok=msg.stop_reason == "end_turn", output=text, usage=usage, cost_usd=round(cost_usd(model, usage), 6),
                       latency_s=round(time.time() - t0, 2), http_attempts=attempt,
                       request_id=getattr(msg, "_request_id", None), system_sha256=io.sha256(system), user=user,
                       logged_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
            break
        except anthropic.RateLimitError as e:
            err = "rate limited: %s" % str(e)[:120]
        except anthropic.APIConnectionError as e:
            err = "connection: %s" % str(e)[:120]
        except anthropic.APIStatusError as e:
            if e.status_code < 500:
                rec = dict(meta, model=model, effort=effort, ok=False, stop_reason="http_%s" % e.status_code,
                           output="", usage={}, cost_usd=0.0, latency_s=round(time.time() - t0, 2),
                           http_attempts=attempt, error=str(e)[:300], system_sha256=io.sha256(system), user=user,
                           logged_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
                break
            err = "server %s" % e.status_code
        if attempt == tries:
            rec = dict(meta, model=model, effort=effort, ok=False, stop_reason="error", output="", usage={},
                       cost_usd=0.0, latency_s=round(time.time() - t0, 2), http_attempts=attempt, error=err,
                       system_sha256=io.sha256(system), user=user, logged_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
            break
        time.sleep(delay + random.random())
        delay = min(delay * 2, 90.0)
    logged = rec
    if not keep_text:
        logged = {k: v for k, v in rec.items() if k not in ("user", "output")}
        logged.update(user_sha256=io.sha256(user), user_chars=len(user),
                      output_sha256=io.sha256(rec.get("output") or ""), output_chars=len(rec.get("output") or ""))
    with _LOCK:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "a") as f:
            f.write(json.dumps(logged, sort_keys=True) + "\n")
    if budget is not None:
        budget.add(rec["cost_usd"])
    return rec
