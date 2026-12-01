"""Serve the demo page and the gate behind its workbench.     .venv/bin/python ui/serve.py [--port 8765]

    GET  /...          the page's files, from ui/
    GET  /engine.json  tells the page a gate is running here, with its versions, and whether a
                       contract can be read here (the file of that name in ui/ says there is no
                       gate, which is what a static host serves)
    POST /api/rules    what the library would have to prove for the inputs in the body (nothing is solved)
    POST /api/run      the gate's verdict for the inputs in the body
    POST /api/replay   the months already on the ledger, put to the gate again under the terms in the body
    POST /api/check    the no-model checks on terms against a contract's text
    POST /api/read     one model call that reads a contract's text into terms, then the checks

rules, run and replay go straight to gate/api.py; check and read to extract/api.py. read is the only call
that reaches outside this computer: it sends the text in the body to the Anthropic API, needs an
API key in the environment, and stops at --read-limit-usd for this run of the server.

The server listens on this computer only (127.0.0.1), answers only requests addressed to it by
that name, and takes JSON bodies of at most 2 MB. It keeps no inputs: every call is answered from
its body alone, and the log of read calls records sizes, hashes and cost, not the text.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from extract import api as reader  # noqa: E402
from gate import api  # noqa: E402

MAX_BODY = 2 * 1024 * 1024
LOCK = threading.Lock()   # the solver's default context is not safe to share between threads


class Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "CertificationGateDemo/1"

    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("localhost", "127.0.0.1")

    def _json(self, code: int, text: str) -> None:
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def end_headers(self) -> None:
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")   # always show the page as last built
        super().end_headers()

    def do_GET(self) -> None:
        if not self._local():
            return self._json(403, '{"ok": false, "error": "This server answers only on localhost."}')
        if self.path.split("?", 1)[0] == "/engine.json":
            with LOCK:
                return self._json(200, json.dumps(dict(api.info(), local=True, reader=reader.status())))
        if self.path.startswith("/api/"):
            return self._json(404, '{"ok": false, "error": "No such call."}')
        super().do_GET()

    def do_POST(self) -> None:
        kind = self.path.split("?", 1)[0][len("/api/"):] if self.path.startswith("/api/") else ""
        if not self._local() or kind not in ("rules", "run", "replay", "check", "read", "request", "parsed"):
            return self._json(404, '{"ok": false, "error": "No such call."}')
        # a JSON content type means another site's page cannot send this without asking first
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self._json(415, '{"ok": false, "error": "Send JSON."}')
        try:
            size = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            size = -1
        if size < 0 or size > MAX_BODY:
            return self._json(413, '{"ok": false, "error": "The request is too large."}')
        body = self.rfile.read(size).decode("utf-8", "replace")
        if kind in ("check", "read", "request", "parsed"):       # no solver here, and a read can take a while: do not hold the lock
            out = reader.handle(kind, body)
        else:
            with LOCK:
                out = api.handle(kind, body)
        self._json(200, out)

    def log_message(self, fmt: str, *args) -> None:
        if self.path.startswith("/api/"):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--read-limit-usd", type=float, default=reader.CONFIG["limit_usd"],
                    help="stop reading contracts once this run has spent this much on model calls (default %(default)s)")
    args = ap.parse_args()
    os.chdir(os.path.dirname(HERE))     # the spending cap and the call log are found from the repository root
    reader.configure(limit_usd=args.read_limit_usd)
    handler = functools.partial(Handler, directory=HERE)
    with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as httpd:
        info = api.info()
        print("Certification gate demo at http://localhost:%d  (gate %s, library %s, Z3 %s). Ctrl-C to stop."
              % (args.port, info["gate_version"], info["library_version"], info["z3"] or "not installed"))
        st = reader.status()
        print("Reading contracts from text: %s" % (
            "on. Text you read is sent to the Anthropic API; this run stops at $%.2f." % st["limit_usd"] if st["available"]
            else "off. " + st["why"]), flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print()


if __name__ == "__main__":
    main()
