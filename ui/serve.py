"""Serve the demo page and the gate behind its workbench.     .venv/bin/python ui/serve.py [--port 8765]

    GET  /...          the page's files, from ui/
    GET  /engine.json  tells the page a gate is running here, with its versions (the file of that
                       name in ui/ says there is none, which is what a static host serves)
    POST /api/rules    what the library would have to prove for the inputs in the body (nothing is solved)
    POST /api/run      the gate's verdict for the inputs in the body

The two POST calls go straight to gate/api.py. The server listens on this computer only
(127.0.0.1), answers only requests addressed to it by that name, and takes JSON bodies of at
most 2 MB. It keeps nothing: every call is answered from its body alone.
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
from gate import api  # noqa: E402

MAX_BODY = 2 * 1024 * 1024
LOCK = threading.Lock()   # the solver's default context is not safe to share between threads


class Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "ProofGateDemo/1"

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
                return self._json(200, json.dumps(dict(api.info(), local=True)))
        if self.path.startswith("/api/"):
            return self._json(404, '{"ok": false, "error": "No such call."}')
        super().do_GET()

    def do_POST(self) -> None:
        kind = self.path.split("?", 1)[0][len("/api/"):] if self.path.startswith("/api/") else ""
        if not self._local() or kind not in ("rules", "run"):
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
        with LOCK:
            out = api.handle(kind, body)
        self._json(200, out)

    def log_message(self, fmt: str, *args) -> None:
        if self.path.startswith("/api/"):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    handler = functools.partial(Handler, directory=HERE)
    with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as httpd:
        info = api.info()
        print("Proof gate demo at http://localhost:%d  (gate %s, library %s, Z3 %s). Ctrl-C to stop."
              % (args.port, info["gate_version"], info["library_version"], info["z3"] or "not installed"))
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print()


if __name__ == "__main__":
    main()
