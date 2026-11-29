"""Contract-text variants for H1 robustness checks.

    .venv/bin/python experiments/h1_text_variants.py

`template_nopolicy`: the deterministic contract text with every statement of when revenue is
earned removed. The plain template says, for example, "Fees are earned when invoiced", which is
accounting policy that a real contract would not state and which hands arm (b) the revenue rule.
With those statements removed, the model must get revenue timing from the public guidance alone.
Billing terms are left exactly as they were.
"""
from __future__ import annotations

import glob
import os
import re
import sys

sys.path.insert(0, ".")
from core import io   # noqa: E402

RULES = [
    (r"becomes payable, and is earned, ", "becomes payable "),
    (r" The deposit is not earned until[^.]*\.", ""),
    (r" Fees are earned when invoiced\.", ""),
    (r" and is earned in that month\.", "."),
    (r" and are earned in the final month of that quarter\.", "."),
    (r"invoiced and earned on the Effective Date", "invoiced on the Effective Date"),
]


def strip_policy(text: str) -> str:
    for pattern, repl in RULES:
        text = re.sub(pattern, repl, text)
    return text


if __name__ == "__main__":
    n = left = 0
    for path in sorted(glob.glob("data/v1/contracts/*/text/template.md")):
        out = strip_policy(io.read_text(path))
        if re.search(r"earned|recognis|recogniz", out, flags=re.I):
            left += 1
            print("still mentions revenue timing:", path, re.findall(r"[^.]*earned[^.]*\.", out)[:2])
        io.write_text(os.path.join(os.path.dirname(path), "template_nopolicy.md"), out)
        n += 1
    print("wrote %d variants; %d still mention revenue timing" % (n, left))
