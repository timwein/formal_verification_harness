"""Download the real contracts listed in experiments/real/manifest.json.

    SEC_CONTACT="Your Name you@example.com" .venv/bin/python experiments/real_fetch.py

SEC EDGAR refuses automated requests that do not identify themselves with a contact in
the User-Agent header. This script takes that contact from the SEC_CONTACT environment
variable and will not run without it. The contact is sent to sec.gov only; it is not
written to any file here.

Each document is saved untouched as data/real/<slug>/source.htm (or source.pdf), in a folder of its own,
with a provenance.json beside it (URL, date, size, SHA-256). data/real/ is excluded from
git: the documents are public filings, but they are other people's contracts.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIMIT = 5 * 1024 * 1024


def main() -> int:
    contact = os.environ.get("SEC_CONTACT", "").strip()
    if not contact or "@" not in contact:
        print("Set SEC_CONTACT to a name and email, for example:\n"
              '  SEC_CONTACT="Your Name you@example.com" .venv/bin/python experiments/real_fetch.py')
        return 2
    with open(os.path.join(HERE, "real", "manifest.json")) as f:
        entries = json.load(f)
    for e in entries:
        folder = os.path.join(ROOT, "data", "real", e["slug"])
        target = os.path.join(folder, "source.htm")
        if os.path.exists(target) or os.path.exists(os.path.join(folder, "source.pdf")):
            print("already have %s" % e["slug"])
            continue
        os.makedirs(folder, exist_ok=True)
        if os.listdir(folder):
            print("skipping %s: its folder is not empty" % e["slug"])
            continue
        # the contact goes to sec.gov only, which asks for it; other hosts get a generic client name
        agent = contact if urllib.parse.urlparse(e["url"]).hostname.endswith("sec.gov") else "contract-research-harness/0.1"
        req = urllib.request.Request(e["url"], headers={"User-Agent": agent, "Accept-Encoding": "identity"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read(LIMIT + 1)
                status, ctype = resp.status, resp.headers.get("Content-Type", "")
        except Exception as exc:  # noqa: BLE001
            print("FAILED %s: %s" % (e["slug"], exc))
            continue
        if len(body) > LIMIT:
            print("FAILED %s: larger than %d bytes" % (e["slug"], LIMIT))
            continue
        if body[:5] == b"%PDF-":
            target = os.path.join(folder, "source.pdf")
        with open(target, "wb") as f:
            f.write(body)
        with open(os.path.join(folder, "provenance.json"), "w") as f:
            json.dump({"slug": e["slug"], "title": e["title"], "source": e["source"], "url": e["url"],
                       "retrieved": time.strftime("%Y-%m-%d"), "http_status": status, "content_type": ctype,
                       "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}, f, indent=2)
        print("saved %s: %d bytes, %s" % (e["slug"], len(body), ctype))
        time.sleep(1.0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
