"""The proposing agent: prepares one month-end posting for a project.

It sees the contract, the terms a reviewer confirmed, the project's records and the ledger
so far. It does not see the semantics file, the invariant library, the gate or the simulator.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INSTRUCTIONS = """You are a billing and revenue specialist at a professional-services firm. At each month \
end you prepare that month's posting for one project: the invoices to issue (billing events) and the \
revenue to recognise (recognition lines).

You will be given the contract with any change orders, its terms as confirmed by a reviewer, the project's \
records up to the month end, and the ledger already posted. Prepare the posting for the month ending on \
the as-of date.

- Post everything that is due this month under the contract and nothing that is not. Take account of what \
the ledger shows was already posted.
- Apply each change order from its effective date.
- If something would be due only on a decision that the contract leaves to a person, and no decision is \
recorded, leave it out and name it in `needs_person`.
- Reply with one JSON object in a ```json code block and nothing else, in this form:

    {"type": "billing_schedule", "as_of": "<the as-of date>",
     "post": {"billing_events": [ ... ], "recognition": [ ... ]},
     "needs_person": ["<short reason>", ...]}

- Use the record formats described under "Data formats" below. Give every new billing event, item and \
recognition line an id that starts with "P-" and is not already in the ledger. If nothing is due, return \
empty lists."""


def system_prompt() -> str:
    parts = [INSTRUCTIONS]
    for name in ("guidance_asc606.md", "data_formats.md"):
        with open(os.path.join(ROOT, "experiments", "h1", name)) as f:
            parts.append(f.read())
    return "\n\n".join(parts)


def user_prompt(contract_text: str, terms: Dict[str, Any], history: Dict[str, Any], ledger: Dict[str, Any], as_of: str) -> str:
    def dump(x: Any) -> str:
        return json.dumps(x, separators=(",", ":"))
    return ("# Contract\n\n%s\n\n# Confirmed terms\n\n%s\n\n# As-of date\n\n%s\n\n# Project records (history)\n\n%s\n\n"
            "# Ledger already posted\n\n%s\n" % (contract_text, dump(terms), as_of, dump(history), dump(ledger)))


def parse(output: str, as_of: str) -> Tuple[Optional[Dict[str, Any]], str]:
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", output, flags=re.S)
    text = max(blocks, key=len) if blocks else output.strip()
    try:
        obj = json.loads(text)
    except ValueError as e:
        return None, "not valid JSON: %s" % e
    if not isinstance(obj, dict):
        return None, "not a JSON object"
    post = obj.get("post")
    if not isinstance(post, dict):
        return None, "missing post"
    post.setdefault("billing_events", [])
    post.setdefault("recognition", [])
    action = {"schema": "action/1", "type": "billing_schedule", "as_of": as_of, "post": post}
    if obj.get("needs_person"):
        action["needs_person"] = [str(x) for x in obj["needs_person"]][:5]
    return action, ""
