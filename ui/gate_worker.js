/* The gate, running in this browser tab.

   Used by the workbench when the page is not served by the local gate server (ui/serve.py), for
   example on a static host. It starts a Python interpreter compiled to WebAssembly (Pyodide),
   installs the Z3 solver's WebAssembly build, writes the gate's own source files (gate_src.json,
   generated from core/, gate/, invariants/ and extract/) into it and imports them unchanged.
   Calls go to gate/api.py (rules, run) and extract/api.py (check: the no-model checks on a
   reading of a contract; request and parsed: the two halves of a read around a model call the
   page makes itself), the same entry points the local server uses. Reading a contract's text
   needs a language model, which this tab does not have: a visitor who enters their own API key
   has their browser call the Anthropic API directly, from the page, not from this worker.

   It runs in a worker so a long proof never freezes the page, and so the page can stop one by
   ending the worker. Nothing typed into the page leaves the browser: the only network requests
   are the downloads of Pyodide and Z3 below. */

"use strict";

const PYODIDE_VERSION = "314.0.8";
const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v" + PYODIDE_VERSION + "/full/";
const Z3_REQUIREMENT = "z3-solver==5.3.3.0";

let handle = null, readerHandle = null;

function progress(text) { postMessage({ type: "progress", text }); }

async function boot() {
  progress("Loading Python");
  const [{ loadPyodide }, source] = await Promise.all([
    import(PYODIDE_URL + "pyodide.mjs"),
    fetch("gate_src.json").then((r) => { if (!r.ok) throw new Error("gate_src.json: " + r.status); return r.json(); }),
  ]);
  const py = await loadPyodide({ indexURL: PYODIDE_URL });
  progress("Loading the Z3 solver");
  await py.loadPackage("micropip");
  const micropip = py.pyimport("micropip");
  await micropip.install(Z3_REQUIREMENT);
  progress("Loading the gate's rules");
  const root = "/gate_app";
  py.FS.mkdirTree(root);
  for (const [path, text] of Object.entries(source.files)) {
    const dir = root + "/" + path.split("/").slice(0, -1).join("/");
    py.FS.mkdirTree(dir);
    py.FS.writeFile(root + "/" + path, text);
  }
  py.runPython("import sys\nsys.path.insert(0, '" + root + "')\nfrom gate import api as _gate_api\nfrom extract import api as _reader_api");
  handle = py.globals.get("_gate_api").handle;
  readerHandle = py.globals.get("_reader_api").handle;
  const info = JSON.parse(handle("info", ""));
  info.source_sha256 = source.sha256;
  info.pyodide = PYODIDE_VERSION;
  return info;
}

const ready = boot().then(
  (info) => { postMessage({ type: "ready", info }); return true; },
  (err) => { postMessage({ type: "failed", error: String((err && err.message) || err) }); return false; }
);

onmessage = async (e) => {
  const { id, kind, body } = e.data || {};
  if (!(await ready)) { postMessage({ type: "result", id, out: JSON.stringify({ ok: false, error: "The gate could not be loaded in this browser." }) }); return; }
  let out;
  try { out = (kind === "check" || kind === "read" || kind === "request" || kind === "parsed" ? readerHandle : handle)(kind, body || ""); }
  catch (err) { out = JSON.stringify({ ok: false, error: String((err && err.message) || err) }); }
  postMessage({ type: "result", id, out });
};
