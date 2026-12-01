"use strict";
/* The workbench: build the four inputs the gate takes (the contract can be read from its text),
   watch the rules it would have to prove appear as inputs are added, and run it. Loaded after the main script in index.html and uses
   its helpers ($, S, icon, chip, glyph, money, nice, KIND, TITLE, D, app).

   Nothing here decides anything. Rules and verdicts come from gate/api.py: from the local server
   (ui/serve.py) when the page is served by it, otherwise from the same code running in this tab
   (gate_worker.js). The checks on a reading of a contract come from extract/api.py the same way;
   the reading itself needs a language model, which only the local server has. */

ICONS.plus = "M10 4.500v11M4.500 10h11";
ICONS.code = "M7 6l-4 4 4 4M13 6l4 4-4 4";
ICONS.bench = "M3.500 6h7M14 6h2.500M3.500 14h2.500M9.500 14h7M12 3.800v4.400M7.500 11.800v4.400";
ICONS.copy = "M7.500 7.500h9v9h-9zM4 12.500V4h8.500";
ICONS.reset = "M4.500 10a5.500 5.500 0 1 0 1.800-4.100M4.200 3.500v3h3";

/* ---------- the gate behind the workbench ---------- */
var Engine = (function () {
  var st = { kind: null, state: "idle", note: "", info: null }, subs = [], worker = null, pending = {}, seq = 0, starting = null;
  var LIMIT_MS = 45000;
  function set(o) { Object.keys(o).forEach(function (k) { st[k] = o[k]; }); subs.forEach(function (f) { f(st); }); }
  function fail(note) { set({ state: "off", note: note }); return false; }
  function startWorker() {
    return new Promise(function (resolve) {
      try { worker = new Worker("gate_worker.js", { type: "module" }); }
      catch (e) { return resolve(fail("This browser cannot start the gate. Serve the page with make ui instead.")); }
      set({ kind: "browser", state: "loading", note: "Loading Python" });
      worker.onmessage = function (e) {
        var m = e.data || {};
        if (m.type === "progress") set({ note: m.text });
        else if (m.type === "ready") { set({ state: "ready", info: m.info, note: "" }); resolve(true); }
        else if (m.type === "failed") resolve(fail("The gate could not be loaded in this browser (" + m.error + ")."));
        else if (m.type === "result" && pending[m.id]) { var q = pending[m.id]; delete pending[m.id]; clearTimeout(q.timer); try { q.resolve(JSON.parse(m.out)); } catch (err) { q.resolve({ ok: false, error: "The gate's answer could not be read." }); } }
      };
      worker.onerror = function () { resolve(fail("The gate could not be loaded in this browser.")); };
    });
  }
  function start() {
    if (starting) return starting;
    set({ state: "loading", note: "Looking for the gate" });
    var probe = location.protocol === "file:" ? Promise.resolve(null)
      : fetch("engine.json", { cache: "no-store" }).then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; });
    starting = probe.then(function (info) {
      if (info && info.local && info.gate_version) { set({ kind: "local", state: "ready", info: info, note: "" }); return true; }
      if (location.protocol === "file:" || typeof Worker === "undefined") return fail("New runs need the gate. Start it with make ui and open http://localhost:8765.");
      return startWorker();
    });
    return starting;
  }
  function stopWorker(why) {
    if (worker) worker.terminate();
    worker = null; starting = null;
    Object.keys(pending).forEach(function (id) { clearTimeout(pending[id].timer); pending[id].resolve({ ok: false, error: why }); delete pending[id]; });
    set({ state: "idle", note: "" });
  }
  function call(kind, req) {
    return start().then(function (ok) {
      if (!ok) return { ok: false, offline: true, error: st.note || "The gate is not available here." };
      if (st.kind === "local") {
        return fetch("api/" + kind, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(req) })
          .then(function (r) { return r.json(); }).catch(function () { return { ok: false, error: "The gate on this computer did not answer. Is make ui still running?" }; });
      }
      return new Promise(function (resolve) {
        var id = ++seq;
        pending[id] = { resolve: resolve, timer: setTimeout(function () { stopWorker("Stopped after " + LIMIT_MS / 1000 + " seconds without an answer."); }, LIMIT_MS) };
        worker.postMessage({ id: id, kind: kind, body: JSON.stringify(req) });
      });
    });
  }
  function label() {
    if (st.state === "ready") return (st.kind === "local" ? "Gate on this computer" : "Gate in this tab") + " · Z3 " + (st.info.z3 || "not installed");
    if (st.state === "loading") return st.note || "Starting the gate";
    return st.state === "off" ? "Gate not available" : "Gate not started";
  }
  return { start: start, call: call, state: st, label: label, on: function (f) { subs.push(f); f(st); } };
})();

function enginePill() {
  var el = $("span", { class: "eng", role: "status" }), dot = $("i"), t = $("span");
  el.appendChild(dot); el.appendChild(t);
  Engine.on(function (s) { el.className = "eng " + s.state; t.textContent = Engine.label(); el.title = s.state === "off" ? s.note : s.state === "ready" ? (s.kind === "local" ? "New runs are checked by the gate running on this computer." : "New runs are checked by the gate running in this browser tab. Nothing typed here leaves the page.") : ""; });
  return el;
}

/* ---------- menus ---------- */
var openMenu = null;
function closeMenu() { if (openMenu) { openMenu.remove(); openMenu = null; } }
document.addEventListener("click", function (e) { if (openMenu && !openMenu.contains(e.target) && !openMenu._btn.contains(e.target)) closeMenu(); });
document.addEventListener("keydown", function (e) { if (e.key === "Escape" && openMenu) { var b = openMenu._btn; closeMenu(); b.focus(); } });
window.addEventListener("resize", closeMenu);
function menuButton(kids, items, cls, title) {
  var b = $("button", { type: "button", class: cls || "btn sm", "aria-haspopup": "menu" }, kids);
  if (title) { b.title = title; b.setAttribute("aria-label", title); }
  b.addEventListener("click", function () {
    if (openMenu && openMenu._btn === b) return closeMenu();
    closeMenu();
    var list = typeof items === "function" ? items() : items;
    if (list.length === 1 && !list[0].head) return list[0].pick();
    var m = $("div", { class: "menu", role: "menu" }); m._btn = b;
    list.forEach(function (it) {
      if (it.head) return m.appendChild($("div", { class: "mh", text: it.head }));
      m.appendChild($("button", { type: "button", role: "menuitem", onclick: function () { closeMenu(); it.pick(); } }, [$("span", { class: "ml", text: it.label }), it.sub ? $("span", { class: "ms", text: it.sub }) : null]));
    });
    document.body.appendChild(m);
    var r = b.getBoundingClientRect(), left = Math.min(Math.max(8, r.left), window.innerWidth - m.offsetWidth - 8), top = r.bottom + 6;
    if (top + m.offsetHeight > window.innerHeight - 8 && r.top - m.offsetHeight - 6 > 8) top = r.top - m.offsetHeight - 6;
    m.style.left = left + window.scrollX + "px"; m.style.top = top + window.scrollY + "px";
    openMenu = m;
    var first = m.querySelector("button"); if (first) first.focus();
  });
  return b;
}

/* ---------- starting points ---------- */
var SHAPES = { fixed_price: "Fixed price", time_and_materials: "Time and materials", retainer: "Retainer" };
function clone(o) { return JSON.parse(JSON.stringify(o)); }
function blankInputs(shape) {
  var id = "NEW-1", asOf = "2026-01-31";
  var terms = { schema: "terms/1", contract_id: id, shape: shape, currency: "USD", provider: "Provider (made up)", client: "Client (made up)", project_name: "New project",
    agreement_date: "2026-01-05", start_date: "2026-01-12", end_date: "2026-12-18", clauses: [], change_orders: [] };
  if (shape === "fixed_price") terms.clauses = [{ type: "fixed_fee", total: 0 }, { type: "milestones", items: [] }];
  if (shape === "time_and_materials") terms.clauses = [{ type: "rate_card", rates: [] }, { type: "billing_cap", amount: 0 }];
  if (shape === "retainer") terms.clauses = [{ type: "retainer", monthly_fee: 0, included_hours_q: 0, billing_timing: "arrears" }, { type: "rollover", mode: "none", expires_at_quarter_end: false }, { type: "true_up", basis: "monthly_sum", overage_rate: 0 }];
  return { terms: terms,
    history: { schema: "history/1", contract_id: id, approvals: [], claims: [], determinations: [], assignments: [], timecards: [] },
    ledger: { schema: "ledger/1", billing_events: [], recognition: [] },
    action: { schema: "action/1", action_id: id + "@" + asOf, contract_id: id, type: "billing_schedule", as_of: asOf, post: { billing_events: [], recognition: [] } } };
}
function wbStartItems(pick) {
  var out = [{ head: "Start from an example" }];
  ((D.workbench || {}).templates || []).forEach(function (t) { out.push({ label: t.title, sub: t.sub, pick: function () { pick(t.id); } }); });
  if ((D.reader || {}).prompt) { out.push({ head: "Start from a contract's text" }); out.push({ label: "Read a contract", sub: "Paste the text or load a sample; a model reads the terms", pick: function () { pick("read"); } }); }
  out.push({ head: "Start from an empty contract" });
  Object.keys(SHAPES).forEach(function (s) { out.push({ label: SHAPES[s], sub: "No terms, facts or postings yet", pick: function () { pick("blank:" + s); } }); });
  return out;
}

/* ---------- fields ---------- */
var MONEY_KEY = /^(amount|total|rate|monthly_fee|overage_rate|fee_increase|holdback_increase|wip_fee)$/;
var DATE_KEY = /(^|_)date$|^as_of$|^week_start$|^work_from$|^work_to$|^quarter_end$/;
var LABELS = { as_of: "As of", hours_q: "Hours", percent_bp: "Percent", included_hours_q: "Included hours", limit_hours_q: "Rollover limit", weekday_hours_q: "Planned hours, Monday to Sunday",
  week_start: "Week starting (a Monday)", actual_date: "Approved on", target_date: "Target date", claimed_date: "Claimed on", signed_date: "Signed", effective_date: "Takes effect", project_name: "Project",
  contract_id: "Contract ID", agreement_date: "Agreement date", start_date: "Start", end_date: "End", total: "Fee", id: "ID", on: "Fires", kind: "Kind", work_from: "Work from", work_to: "Work to",
  expires_at_quarter_end: "Expires at quarter end", billing_event: "Billing event", quarter_end: "Quarter end", fee_increase: "Fee increase", holdback_increase: "Holdback increase",
  threshold_hours_q: "Threshold", per_week_bp: "Per week", cap_bp: "Cap", discount_bp: "Discount", wip_fee: "Work-in-progress fee" };
var ENUMS = { "schedule.kind": ["billing", "recognition"], "schedule.component": ["milestone", "holdback", "retainer_fee"], "when.on": ["approval", "final_acceptance", "date"],
  "timecards.status": ["Approved", "Submitted", "Rejected"], "clauses.billing_timing": ["arrears", "advance"], "clauses.mode": ["none", "limited"], "clauses.basis": ["monthly_sum", "quarter_net"],
  "clauses.kind": ["substantial_completion", "reasonable_overrun", "discretionary_rollover"] };
var TAG_KEYS = { "clauses.type": 1, "ops.op": 1, "items.category": 1, "items.component": 1 };      // shown in the row's heading, set when the row is added
var FIXED = { "source.type": 1 };
var SUGGEST = { milestone: "ms", role: "role", timecard: "tc", billing_event: "be", assignment: "asg", judgment: "jud", reverses: "line", overrides: "co" };
var OPTIONAL = { milestones: { target_date: "", amount: 0 }, determinations: { amount: 0 }, ops: { locked: true } };
var HIDE = { schema: 1, currency: 1, action_id: 1 };
var cap1 = function (s) { return s.charAt(0).toUpperCase() + s.slice(1); };
var words = function (s) { return String(s).replace(/_(q|bp)$/, "").replace(/_/g, " "); };
var labelOf = function (k) { return LABELS[k] || cap1(words(k)); };
function kindOf(k, v, pk) {
  if (FIXED[pk + "." + k]) return "fixed";
  if (ENUMS[pk + "." + k]) return "enum";
  if (typeof v === "boolean") return "bool";
  if (/_bp$/.test(k)) return "percent";
  if (/_q$/.test(k)) return Array.isArray(v) ? "week" : "hours";
  if (MONEY_KEY.test(k)) return "money";
  if (k === "period" || k === "month") return "month";
  if (DATE_KEY.test(k)) return "date";
  return typeof v === "number" ? "int" : "text";
}
var isRows = function (v) { return Array.isArray(v) && (v.length === 0 || (typeof v[0] === "object" && v[0] !== null)); };
var isObj = function (v) { return v && typeof v === "object" && !Array.isArray(v); };

/* One labelled control bound to obj[k]. edit() is called after a value changes; reshape() after
   a change that adds or removes fields. */
function field(obj, k, pk, prefix, ctx, parent) {
  var kind = kindOf(k, obj[k], pk), wrap = $("label", { class: "fld f-" + kind + " k-" + k }), input;
  wrap.appendChild($("span", { class: "fl", text: prefix ? prefix + ": " + labelOf(k).charAt(0).toLowerCase() + labelOf(k).slice(1) : labelOf(k) }));
  var text = function (type, value, parse, extra) {
    input = $("input", { type: type, value: value == null ? "" : String(value) });
    Object.keys(extra || {}).forEach(function (a) { input.setAttribute(a, extra[a]); });
    input.addEventListener("input", function () { var v = parse(input.value); wrap.classList.toggle("bad", v === undefined); if (v !== undefined) { obj[k] = v; ctx.edit(); } });
    return input;
  };
  var num = function (scale) { return function (s) { var x = parseFloat(String(s).replace(/[$,\s]/g, "")); return isFinite(x) ? Math.round(x * scale) : undefined; }; };
  if (kind === "fixed") wrap.appendChild($("span", { class: "ro", text: words(obj[k]) }));
  else if (kind === "enum") {
    input = $("select");
    var opts = ENUMS[pk + "." + k].slice(); if (opts.indexOf(obj[k]) < 0) opts.push(obj[k]);
    opts.forEach(function (o) { var op = $("option", { value: o, text: words(o) }); if (o === obj[k]) op.selected = true; input.appendChild(op); });
    input.addEventListener("change", function () { obj[k] = input.value; var fix = FIXERS[pk + "." + k]; if (fix) { fix(obj, parent, ctx.inputs()); ctx.reshape(); } else ctx.edit(); });
    wrap.appendChild(input);
  } else if (kind === "bool") {
    input = $("input", { type: "checkbox" }); input.checked = obj[k];
    input.addEventListener("change", function () { obj[k] = input.checked; ctx.edit(); });
    wrap.insertBefore(input, wrap.firstChild);
  } else if (kind === "money") wrap.appendChild($("span", { class: "mw" }, [text("text", (obj[k] / 100).toLocaleString("en-US", { minimumFractionDigits: obj[k] % 100 ? 2 : 0, maximumFractionDigits: 2 }), num(100), { inputmode: "decimal" })]));
  else if (kind === "hours") wrap.appendChild(text("number", obj[k] / 4, num(4), { step: "0.25", min: "0" }));
  else if (kind === "percent") wrap.appendChild(text("number", obj[k] / 100, num(100), { step: "0.01" }));
  else if (kind === "int") wrap.appendChild(text("number", obj[k], num(1), { step: "1" }));
  else if (kind === "date") wrap.appendChild(text("date", obj[k], function (s) { return s; }));
  else if (kind === "month") wrap.appendChild(text("month", obj[k], function (s) { return s; }));
  else if (kind === "week") {
    var days = $("span", { class: "week" });
    obj[k].forEach(function (q, i) {
      var d = $("input", { type: "number", step: "0.25", min: "0", value: String(q / 4), "aria-label": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][i] || "Day " + (i + 1) });
      d.addEventListener("input", function () { var x = parseFloat(d.value); if (isFinite(x)) { obj[k][i] = Math.round(x * 4); ctx.edit(); } });
      days.appendChild(d);
    });
    wrap.appendChild(days);
  } else wrap.appendChild(text("text", obj[k], function (s) { return s; }, SUGGEST[k] ? { list: "wb-dl-" + SUGGEST[k] } : {}));
  return wrap;
}

/* The fields that come and go with a choice. */
var FIXERS = {
  "when.on": function (w, entry, I) {
    if (w.on === "approval") { delete w.date; if (!w.milestone) w.milestone = (entry && entry.milestone) || firstMilestone(I) || "M1"; }
    else if (w.on === "date") { delete w.milestone; if (!w.date) w.date = addDays(I.action.as_of, 30); }
    else { delete w.milestone; delete w.date; }
  },
  "schedule.component": function (e, _, I) {
    if (e.component === "milestone") { delete e.month; if (!e.milestone) e.milestone = firstMilestone(I) || "M1"; }
    else if (e.component === "retainer_fee") { delete e.milestone; if (!e.month) e.month = I.action.as_of.slice(0, 7); }
    else { delete e.milestone; delete e.month; }
  }
};
function addDays(iso, n) { var p = parts(iso); if (!p) return iso; return new Date(Date.UTC(p[0], p[1] - 1, p[2] + n)).toISOString().slice(0, 10); }
function mondayOf(iso) { var p = parts(iso); if (!p) return iso; var d = new Date(Date.UTC(p[0], p[1] - 1, p[2])); return addDays(iso, -((d.getUTCDay() + 6) % 7)); }
function clauseOf(I, type) { return (I.terms.clauses || []).filter(function (c) { return c.type === type; })[0]; }
function milestoneIds(I) {
  var out = ((clauseOf(I, "milestones") || {}).items || []).map(function (m) { return m.id; });
  (I.terms.change_orders || []).concat(I.action.change_order ? [I.action.change_order] : []).forEach(function (co) { (co.ops || []).forEach(function (op) { if (op.op === "add_scope_fixed" && op.milestone) out.push(op.milestone.id); }); });
  return out;
}
function firstMilestone(I) { var done = {}; (I.history.approvals || []).forEach(function (a) { done[a.milestone] = 1; }); var ids = milestoneIds(I); return ids.filter(function (m) { return !done[m]; })[0] || ids[0]; }
function allIds(I) { var out = []; (function walk(o) { if (Array.isArray(o)) o.forEach(walk); else if (isObj(o)) { if (typeof o.id === "string") out.push(o.id); Object.keys(o).forEach(function (k) { walk(o[k]); }); } })(I); return out; }
function nextId(I, prefix) { var n = 0, re = new RegExp("^" + prefix + "(\\d+)$"); allIds(I).forEach(function (x) { var m = re.exec(x); if (m) n = Math.max(n, +m[1]); }); return prefix + (n + 1); }

/* What each "Add" button offers. Every entry builds a row in the form the gate reads. */
var NO_RULE = " (no rule in the library)";
function addChoices(path, I) {
  var shape = I.terms.shape, asOf = I.action.as_of, m1 = firstMilestone(I) || "M1", one = function (label, make, sub) { return { label: label, sub: sub, make: make }; };
  var roles = ((clauseOf(I, "rate_card") || {}).rates || []).map(function (r) { return r.role; }), jud = (I.terms.clauses || []).filter(function (c) { return c.type === "judgment"; });
  var asg = function () { return { id: nextId(I, "A"), resource: "Consultant (made up)", role: roles[0] || "Consultant", start_date: I.terms.start_date, end_date: I.terms.end_date, weekday_hours_q: [32, 32, 32, 32, 32, 0, 0] }; };
  var ops = function () {
    var fp = [one("Move milestone dates or amounts", function () { return { op: "rebaseline", milestones: [{ id: m1, target_date: I.terms.end_date }] }; }),
              one("Add scope as a new milestone", function () { return { op: "add_scope_fixed", milestone: { id: nextId(I, "M"), name: "Added scope", amount: 0, target_date: I.terms.end_date }, fee_increase: 0, holdback_increase: 0 }; }),
              one("Remove a milestone" + NO_RULE, function () { return { op: "remove_milestone", id: m1, wip_fee: 0 }; })];
    var tm = [one("Change a rate", function () { return { op: "set_rate", role: roles[0] || "Consultant", rate: 0 }; }), one("Change the cap", function () { return { op: "set_cap", amount: 0 }; })];
    var rt = [one("Change the fee or included hours", function () { return { op: "set_retainer", monthly_fee: 0 }; }), one("Change the rollover limit", function () { return { op: "set_rollover_limit", limit_hours_q: 0 }; }), one("Change the overage rate", function () { return { op: "set_overage_rate", overage_rate: 0 }; })];
    return (shape === "fixed_price" ? fp : shape === "time_and_materials" ? tm : shape === "retainer" ? rt : fp.concat(tm, rt)).concat([one("Extend the term", function () { return { op: "extend_term", end_date: I.terms.end_date }; })]);
  };
  var items = function () {
    var all = { fixed_price: [one("Milestone", function () { return { id: nextId(I, "BEI-"), category: "Milestone", milestone: m1, amount: 0 }; }),
                              one("Holdback release", function () { return { id: nextId(I, "BEI-"), category: "Miscellaneous Adjustment", component: "holdback_release", amount: 0 }; })],
      time_and_materials: [one("Timecard hours", function () { var tc = (I.history.timecards || [])[0]; return { id: nextId(I, "BEI-"), category: "Timecard", timecard: tc ? tc.id : "TC-1", work_from: tc ? tc.week_start : asOf, work_to: tc ? addDays(tc.week_start, 4) : asOf, hours_q: 0, rate: 0, amount: 0 }; }, "Enter hours, the rate and the amount: the gate checks that they agree")],
      retainer: [one("Monthly fee", function () { return { id: nextId(I, "BEI-"), category: "Miscellaneous Adjustment", component: "retainer_fee", amount: 0, month: asOf.slice(0, 7) }; }),
                 one("True-up for a quarter", function () { return { id: nextId(I, "BEI-"), category: "Miscellaneous Adjustment", component: "true_up", amount: 0, quarter_end: asOf, hours_q: 0, rate: 0 }; })] };
    var mine = all[shape] || [], rest = []; Object.keys(all).forEach(function (s) { if (s !== shape) rest = rest.concat(all[s]); });
    return mine.concat(rest.length && mine.length ? [{ head: "Not valid on this kind of contract" }] : [], rest);
  };
  var lines = function () {
    var L = function (source) { return function () { return { id: nextId(I, "RT-"), period: asOf.slice(0, 7), amount: 0, source: source() }; }; };
    var lastEvent = ((I.action.post || {}).billing_events || []).concat(I.ledger.billing_events || []).slice(-1)[0], firstLine = (I.ledger.recognition || [])[0];
    var all = { fixed_price: [one("For a milestone", L(function () { return { type: "milestone", milestone: m1 }; })), one("For the holdback", L(function () { return { type: "holdback" }; }))],
      time_and_materials: [one("For billed timecards", L(function () { return { type: "timecard", billing_event: lastEvent ? lastEvent.id : "BE-1" }; }))],
      retainer: [one("For a month's fee", L(function () { return { type: "retainer_fee", month: asOf.slice(0, 7) }; })), one("For a quarter's true-up", L(function () { return { type: "true_up", quarter_end: asOf }; }))] };
    var mine = all[shape] || [], rest = []; Object.keys(all).forEach(function (s) { if (s !== shape) rest = rest.concat(all[s]); });
    return mine.concat([one("Reversal of an earlier line", L(function () { return { type: "reversal", reverses: firstLine ? firstLine.id : "RT-1", reason: "" }; }))], rest.length && mine.length ? [{ head: "Not valid on this kind of contract" }] : [], rest);
  };
  var clauses = function () {
    var have = {}; (I.terms.clauses || []).forEach(function (c) { have[c.type] = 1; });
    var core = { fixed_price: [["fixed_fee", "Fixed fee", { total: 0 }], ["milestones", "Milestones", { items: [] }], ["holdback", "Holdback", { percent_bp: 1000, amount: 0 }]],
      time_and_materials: [["rate_card", "Rate card", { rates: [] }], ["billing_cap", "Not-to-exceed cap", { amount: 0 }]],
      retainer: [["retainer", "Monthly retainer", { monthly_fee: 0, included_hours_q: 0, billing_timing: "arrears" }], ["rollover", "Rollover of unused hours", { mode: "limited", limit_hours_q: 0, expires_at_quarter_end: false }], ["true_up", "True-up for extra hours", { basis: "monthly_sum", overage_rate: 0 }]] };
    var held = { fixed_price: [["upfront_deposit", "Upfront deposit", { amount: 0 }], ["late_delivery_credit", "Late-delivery credit", { per_week_bp: 100, cap_bp: 1000, grace_days: 7 }]],
      time_and_materials: [["volume_discount", "Volume discount", { threshold_hours_q: 4000, discount_bp: 500 }], ["monthly_minimum", "Monthly minimum", { amount: 0 }]], retainer: [["annual_escalator", "Annual escalator", { percent_bp: 400 }]] };
    var jk = { fixed_price: ["substantial_completion", "Substantial completion: a person confirms a milestone"], time_and_materials: ["reasonable_overrun", "Reasonable overrun: a person allows billing above the cap"], retainer: ["discretionary_rollover", "Discretionary rollover: the client allows hours to carry over"] }[shape];
    var mk = function (row, suffix) { return one(row[1] + (suffix || ""), function () { var c = clone(row[2]); c.type = row[0]; return c; }); };
    var out = (core[shape] || []).filter(function (r) { return !have[r[0]]; }).map(function (r) { return mk(r); });
    if (jk) out.push(one("Judgment clause", function () { var c = { type: "judgment", id: nextId(I, "J"), kind: jk[0] }; if (jk[0] === "substantial_completion") c.milestone = m1; return c; }, jk[1]));
    var extra = (held[shape] || []).filter(function (r) { return !have[r[0]]; });
    if (extra.length) out.push({ head: "Terms the library has no rule for" });
    return out.concat(extra.map(function (r) { return mk(r); }));
  };
  var schedule = function () {
    var E = function (kind, component, when, extra) { return function () { var e = { id: nextId(I, "S"), kind: kind, component: component, amount: 0, when: when() }; Object.keys(extra || {}).forEach(function (k) { e[k] = extra[k]; }); if (component === "milestone") { e.milestone = m1; var mm = ((clauseOf(I, "milestones") || {}).items || []).filter(function (x) { return x.id === m1; })[0]; if (mm) e.amount = mm.amount; } return e; }; };
    var onAppr = function () { return { on: "approval", milestone: m1 }; }, onDate = function () { return { on: "date", date: addDays(asOf, 30) }; }, onFinal = function () { return { on: "final_acceptance" }; };
    if (shape === "retainer") return [one("Bill a month's fee on a date", E("billing", "retainer_fee", onDate, { month: asOf.slice(0, 7) })), one("Recognise a month's fee on a date", E("recognition", "retainer_fee", onDate, { month: asOf.slice(0, 7) }))];
    return [one("Bill a milestone when it is approved", E("billing", "milestone", onAppr)), one("Recognise a milestone when it is approved", E("recognition", "milestone", onAppr)),
            one("Recognise a milestone on a fixed date", E("recognition", "milestone", onDate), "Whatever has happened by then"),
            one("Bill the holdback at final acceptance", E("billing", "holdback", onFinal)), one("Recognise the holdback at final acceptance", E("recognition", "holdback", onFinal))];
  };
  var key = path.replace(/^(terms|history|ledger|action)\./, "").replace(/^post\./, "").replace(/^change_orders?\./, "co.").replace(/^plan\./, "");
  var table = {
    "clauses": clauses,
    "clauses.items": function () { return [one("Milestone", function () { return { id: nextId(I, "M"), name: "", amount: 0, target_date: I.terms.end_date }; })]; },
    "clauses.rates": function () { return [one("Role", function () { return { role: "", rate: 0 }; })]; },
    "change_orders": function () { return [one("Signed change order", function () { return { id: nextId(I, "CO-"), signed_date: asOf, effective_date: asOf, ops: [] }; })]; },
    "co.ops": ops,
    "co.ops.milestones": function () { return [one("Milestone", function () { return { id: m1, target_date: I.terms.end_date }; })]; },
    "approvals": function () { return [one("Approval", function () { return { milestone: m1, actual_date: asOf }; })]; },
    "claims": function () { return [one("Claim", function () { return { milestone: m1, claimed_date: asOf, judgment: jud[0] ? jud[0].id : "J1" }; })]; },
    "determinations": function () { return [one("Decision", function () { var j = jud[0] || { id: "J1" }, d = { judgment: j.id, date: asOf, granted: true }; if (j.kind === "reasonable_overrun") d.amount = 0; return d; })]; },
    "assignments": function () { return [one("Assignment", asg)]; },
    "timecards": function () { return [one("Timecard", function () { var a = (I.history.assignments || [])[0]; return { id: nextId(I, "TC-"), assignment: a ? a.id : "A1", week_start: mondayOf(asOf), hours_q: [32, 32, 32, 32, 32, 0, 0], status: "Approved", billable: true }; })]; },
    "billing_events": function () { return [one("Billing event", function () { return { id: nextId(I, "BE-"), date: asOf, items: [] }; })]; },
    "billing_events.items": items,
    "recognition": lines,
    "schedule": schedule
  };
  return (table[key] || function () { return []; })();
}
var LIST_NAMES = { "clauses": ["Clauses", "clause"], "clauses.items": ["Milestones", "milestone"], "clauses.rates": ["Rates", "role"], "change_orders": ["Signed change orders", "change order"], "co.ops": ["Changes", "change"],
  "co.ops.milestones": ["Milestones changed", "milestone"], "approvals": ["Milestone approvals", "approval"], "claims": ["Completion claims", "claim"], "determinations": ["Decisions by a person", "decision"],
  "assignments": ["Assignments", "assignment"], "timecards": ["Timecards", "timecard"], "billing_events": ["Billing events", "billing event"], "billing_events.items": ["Items", "item"], "recognition": ["Revenue lines", "revenue line"], "schedule": ["Forward schedule", "schedule entry"] };
var listKey = function (path) { return path.replace(/^(terms|history|ledger|action)\./, "").replace(/^post\./, "").replace(/^change_orders?\./, "co.").replace(/^plan\./, ""); };
function rowTitle(row, key, i) {
  if (key === "clauses") return ({ fixed_fee: "Fixed fee", billing_cap: "Not-to-exceed cap", true_up: "True-up" })[row.type] || cap1(words(row.type));
  if (key === "ops") return ({ rebaseline: "Move milestones", add_scope_fixed: "Add scope", extend_term: "Extend the term", set_rate: "Change a rate", set_cap: "Change the cap", set_retainer: "Change the retainer", set_rollover_limit: "Change the rollover limit", set_overage_rate: "Change the overage rate", remove_milestone: "Remove a milestone" })[row.op] || words(row.op);
  if (key === "items" && row.category) return (row.component ? cap1(words(row.component)) : row.category) + " item";
  if (key === "recognition") return "Revenue for " + (row.source && row.source.type === "timecard" ? "billed timecards" : row.source && row.source.type === "reversal" ? "a reversal" : words((row.source || {}).type || "?"));
  if (key === "schedule") return cap1(row.kind || "entry");
  return row.id || row.milestone || row.role || row.judgment || "#" + (i + 1);
}

/* An object as fields, with its lists underneath. Nested objects sit in the same grid. */
function objForm(obj, pk, path, ctx, onlyKeys) {
  var el = $("div", { class: "ofm" }), grid = $("div", { class: "flds" }), lists = [];
  (function put(o, opk, prefix, parent) {
    Object.keys(o).forEach(function (k) {
      var v = o[k];
      if (HIDE[k] || TAG_KEYS[opk + "." + k] || (onlyKeys && o === obj && onlyKeys.indexOf(k) < 0)) return;
      if (isRows(v)) lists.push([k, v]);
      else if (isObj(v)) put(v, k, labelOf(k), o);
      else grid.appendChild(field(o, k, opk, prefix, ctx, parent));
    });
  })(obj, pk, "", null);
  if (grid.childNodes.length) el.appendChild(grid);
  var opt = OPTIONAL[pk], missing = opt ? Object.keys(opt).filter(function (k) { return !(k in obj); }) : [];
  if (missing.length) el.appendChild($("div", { class: "optk" }, missing.map(function (k) { return $("button", { type: "button", class: "addk", text: "+ " + labelOf(k).toLowerCase(), onclick: function () { obj[k] = opt[k]; ctx.reshape(); } }); })));
  lists.forEach(function (l) { el.appendChild(listForm(l[1], l[0], path + "." + l[0], ctx)); });
  return el;
}
function listForm(arr, key, path, ctx, removeList) {
  var names = LIST_NAMES[listKey(path)] || [labelOf(key), "row"], box = $("div", { class: "lst" });
  var add = menuButton([icon("plus", 12), "Add " + names[1]], function () { return addChoices(path, ctx.inputs()).map(function (c) { return c.head ? c : { label: c.label, sub: c.sub, pick: function () { arr.push(c.make()); ctx.reshape("Added " + names[1]); } }; }); }, "btn sm");
  box.appendChild($("div", { class: "lsth" }, [$("span", { class: "ln" }, [names[0] + " ", $("span", { class: "n", text: String(arr.length) })]), $("span", { class: "lsta" }, [add, removeList ? $("button", { type: "button", class: "xbtn", title: "Remove " + names[0].toLowerCase(), "aria-label": "Remove " + names[0].toLowerCase(), onclick: removeList }, [icon("cross", 12)]) : null])]));
  arr.forEach(function (row, i) {
    var r = $("div", { class: "rowc" });
    if (key === "clauses") r.setAttribute("data-unc", "clause '" + row.type + "'");
    if (key === "ops") r.setAttribute("data-unc", "change-order operation '" + row.op + "'");
    r.appendChild($("div", { class: "rt" }, [$("span", { class: "rtag", text: rowTitle(row, key, i) }), $("span", { class: "norule-pill pill", text: "no rule" }),
      $("button", { type: "button", class: "xbtn", title: "Remove", "aria-label": "Remove " + rowTitle(row, key, i), onclick: function () { arr.splice(i, 1); ctx.reshape("Removed " + names[1]); } }, [icon("cross", 12)])]));
    r.appendChild(objForm(row, key, path, ctx));
    box.appendChild(r);
  });
  return box;
}

/* ---------- SMT-LIB display ---------- */
var SMT_WORDS = { and: 1, or: 1, not: 1, ite: 1, "=>": 1, "<=": 1, "<": 1, "=": 1, "+": 1, "-": 1, "*": 1, "true": 1, "false": 1, assert: 1, "declare-const": 1, "define-fun": 1, "check-sat": 1, "set-logic": 1, Int: 1, Bool: 1, ALL: 1 };
function parseSexp(s) {
  var toks = s.match(/\(|\)|[^\s()]+/g) || [], i = 0, bad = false;
  function read() { var t = toks[i++]; if (t === undefined || t === ")") { bad = true; return ""; } if (t !== "(") return t; var out = []; while (i < toks.length && toks[i] !== ")") out.push(read()); if (toks[i++] !== ")") bad = true; return out; }
  var tree = read(); return bad || i !== toks.length ? null : tree;
}
function layoutSexp(tree, width) {
  var flat = function (t) { return typeof t === "string" ? t : "(" + t.map(flat).join(" ") + ")"; };
  var sp = function (n) { return new Array(n + 1).join(" "); };
  /* The text of t when its first character sits at column ind: as many arguments on a line as fit. */
  return (function pp(t, ind) {
    var f = flat(t);
    if (typeof t === "string" || ind + f.length <= width) return f;
    var head = flat(t[0]), hang = head.length <= 3 ? ind + head.length + 2 : ind + 2, out = "(" + head, col = ind + 1 + head.length, first = true;
    t.slice(1).forEach(function (a) {
      var one = flat(a), r;
      if (col + 1 + one.length <= width) { out += " " + one; col += 1 + one.length; }
      else {
        r = pp(a, hang);
        if (first && hang === ind + head.length + 2) out += " " + r; else out += "\n" + sp(hang) + r;
        col = r.indexOf("\n") < 0 ? hang + r.length : width;      // after a broken argument, the next starts a line
      }
      first = false;
    });
    return out + ")";
  })(tree, 0);
}
function numberNote(n) {
  var out = [];
  if (n >= 100) out.push(money(n) + " if it is an amount in cents");
  if (n >= 693596 && n <= 766644) out.push(nice(new Date(Date.UTC(2000, 0, 1) + (n - 730120) * 864e5).toISOString().slice(0, 10)) + " if it is a day number");
  if (n >= 22800 && n <= 25211) out.push(MONTHS[n % 12] + " " + Math.floor(n / 12) + " if it is a month number");
  return out.join("; ");
}
function smtBlock(text, pretty) {
  var pre = $("pre", { class: "smt" }), shown = text;
  if (pretty) { var tree = parseSexp(text); if (tree) shown = layoutSexp(tree, 64); }
  var re = /(\(|\))|(;[^\n]*)|(-?\d+)|([^\s()]+)|(\s+)/g, m;
  while ((m = re.exec(shown))) {
    if (m[1]) pre.appendChild($("span", { class: "p", text: m[1] }));
    else if (m[2]) pre.appendChild($("span", { class: "p", text: m[2] }));
    else if (m[3]) { var n = $("span", { class: "n", text: m[3] }), note = numberNote(+m[3]); if (note) n.title = note; pre.appendChild(n); }
    else if (m[4]) pre.appendChild($("span", { class: SMT_WORDS[m[4]] ? "k" : "v", text: m[4] }));
    else pre.appendChild(document.createTextNode(m[5]));
  }
  return pre;
}

/* ---------- reading a contract's text ---------- */
/* The page never reads a contract itself. A reading comes from the local server's model call
   (extract/api.py) or, where there is no model, from a reading of the same sample text saved when
   the page's data was built. The checks on a reading come from the same Python code in both places. */
var RD = D.reader || { samples: [], models: [], prompt: "", default_model: "" };
Engine.reader = function () { var s = Engine.state; return s.kind === "local" && s.info && s.info.reader ? s.info.reader : { available: false, why: "" }; };
function canon(o) { return JSON.stringify(o, function (k, v) { if (!isObj(v)) return v; var out = {}; Object.keys(v).sort().forEach(function (x) { out[x] = v[x]; }); return out; }); }
function sampleById(id) { return (RD.samples || []).filter(function (s) { return s.id === id; })[0] || null; }
function modelLabel(id) { var m = (RD.models || []).filter(function (x) { return x.id === id; })[0]; return m ? m.label : String(id || "a model"); }
function showVal(k, v, pk) {
  if (v === null || v === undefined || v === "") return "not stated";
  var kind = kindOf(k, v, pk);
  if (kind === "bool") return v ? "yes" : "no";
  if (typeof v === "number") return kind === "money" ? money(v) : kind === "percent" ? (v / 100) + "%" : kind === "hours" ? (v / 4) + " hours" : String(v);
  if (kind === "date") return nice(v);
  return kind === "enum" || kind === "fixed" ? words(v) : String(v);
}
/* The terms as groups of lines a person can read down. Each value carries the path the checks
   use for it (extract/checks.py, term_values), so the page can look up where the text states it. */
function termGroups(t) {
  var lab = function (v, i) { return String(v.id || v.role || v.type || v.op || i); };
  var own = function (node, path, pk, skip) {
    var out = [];
    Object.keys(node).forEach(function (k) {
      var v = node[k];
      if (HIDE[k] || k === "contract_id" || k === "type" || k === "op" || k === skip || Array.isArray(v) || isObj(v)) return;
      out.push({ cap: labelOf(k), show: showVal(k, v, pk), path: path ? path + "." + k : k });
    });
    return out;
  };
  var lines = function (node, path, pk, title, skip, depth, out) {
    var vals = own(node, path, pk, skip);
    if (vals.length || title) out.push({ title: title, vals: vals, depth: depth });
    Object.keys(node).forEach(function (k) {
      var v = node[k];
      if (isObj(v)) lines(v, path + "." + k, k, labelOf(k), null, depth + 1, out);
      else if (isRows(v)) v.forEach(function (row, i) {
        if (!isObj(row)) return;
        var key = row.id ? "id" : row.role ? "role" : null, p = path + "." + k + "[" + lab(row, i) + "]";
        if (k === "ops") lines(row, p, k, rowTitle(row, "ops", i), null, depth, out);
        else lines(row, p, k, key ? String(row[key]) : "#" + (i + 1), key, depth + 1, out);
      });
    });
    return out;
  };
  var head = [{ cap: "Billing type", show: SHAPES[t.shape] || words(t.shape || "not stated"), path: "shape" }].concat(own(t, "", "terms", "shape"));
  var groups = [{ title: "Contract", lines: [{ title: "", vals: head, depth: 0 }] }];
  (t.clauses || []).forEach(function (c, i) { if (isObj(c)) groups.push({ title: rowTitle(c, "clauses", i), lines: lines(c, "clauses[" + lab(c, i) + "]", "clauses", "", null, 0, []) }); });
  (t.change_orders || []).forEach(function (co, i) { if (isObj(co)) groups.push({ title: "Change order " + (co.id || i + 1), lines: lines(co, "change_orders[" + lab(co, i) + "]", "change_orders", "", null, 0, []) }); });
  return groups;
}
/* The contract text with every figure the checks found marked: used by a term, or used by none. */
function docView(text, check, onPick) {
  var el = $("div", { class: "doc" }), marks = [], spans = [], pos = 0;
  (check.figures || []).forEach(function (f) { spans.push({ a: f.start, b: f.end, cls: f.used ? "us" : "un", show: f.show }); });
  (check.values || []).forEach(function (v) { if (v.kind === "name") v.spans.forEach(function (s) { spans.push({ a: s[0], b: s[1], cls: "nm", show: v.show }); }); });
  spans.sort(function (x, y) { return x.a - y.a || y.b - x.b; });
  spans.forEach(function (s) {
    if (s.a < pos || s.b > text.length) return;        // overlaps a mark already placed
    if (s.a > pos) el.appendChild(document.createTextNode(text.slice(pos, s.a)));
    var users = (check.values || []).filter(function (v) { return v.spans.some(function (x) { return x[0] === s.a && x[1] === s.b; }); });
    var m = $("button", { type: "button", class: "mk " + s.cls, text: text.slice(s.a, s.b), title: users.length ? "Used by: " + users.map(function (u) { return u.label; }).join("; ") : "No term uses this figure" });
    m._a = s.a; m._b = s.b;
    m.addEventListener("click", function () { onPick(m, users); });
    el.appendChild(m); marks.push(m); pos = s.b;
  });
  if (pos < text.length) el.appendChild(document.createTextNode(text.slice(pos)));
  return { el: el, marks: marks, show: function (list, scroll) {
    var first = null;
    marks.forEach(function (m) { var on = (list || []).some(function (x) { return x[0] === m._a && x[1] === m._b; }); m.classList.toggle("on", on); if (on && !first) first = m; });
    if (first && scroll !== false) first.scrollIntoView({ block: "center", behavior: "smooth" });
    return !!first;
  } };
}

/* ---------- the workbench ---------- */
var RUNS_KEY = "proof-gate-runs";
function viewWorkbench() {
  var tpls = (D.workbench || {}).templates || [];
  var I = null, origin = "", edited = false, level = "curated", rules = null, known = null, verdict = null, stale = false, running = false, runNo = 0, timer = null, askNo = 0, flashNote = "";
  var runs = []; try { runs = JSON.parse(localStorage.getItem(RUNS_KEY) || "[]"); runNo = runs.reduce(function (a, r) { return Math.max(a, r.n || 0); }, 0); } catch (e) { runs = []; }
  var p = $("div"), titleEl = $("h1"), subEl = $("p", { class: "phs" }), cols = $("div", { class: "wb", "data-tab": "inputs" });
  var cIn = $("div", { class: "wbcol c-inputs" }), cRules = $("div", { class: "wbcol c-rules scrolls" }), cOut = $("div", { class: "wbcol c-result scrolls" });
  var lists = {}; Object.keys(SUGGEST).forEach(function (k) { var dl = $("datalist", { id: "wb-dl-" + SUGGEST[k] }); lists[SUGGEST[k]] = dl; p.appendChild(dl); });
  var resetBtn = $("button", { type: "button", class: "btn", title: "Put the inputs back to where this run started", onclick: function () { restore(); } }, [icon("reset", 14), "Reset"]);
  p.appendChild($("div", { class: "ph" }, [$("div", { style: "min-width:0" }, [titleEl, subEl]), $("div", { class: "toolbar" }, [resetBtn])]));
  var tabN = $("span", { class: "n" }), tabV = $("span"), pill = enginePill();
  var tabs = segmented([["Inputs"], ["Z3 rules ", tabN], ["Result ", tabV]], function (i) { cols.setAttribute("data-tab", ["inputs", "rules", "result"][i]); window.scrollTo(0, 0); }, "Workbench panes");
  tabs.set(0);
  var runTop = $("button", { type: "button", class: "btn primary", onclick: run }, [icon("play", 12), "Run gate"]);
  p.appendChild($("div", { class: "wbtabs" }, [tabs.el, runTop]));
  cols.appendChild(cIn); cols.appendChild(cRules); cols.appendChild(cOut); p.appendChild(cols);
  var start = null, cards = {}, ctxFor = {}, whereNote = $("p", { class: "note" });
  function sayWhere() { var k = Engine.state.kind; whereNote.textContent = "Use made-up figures. " + (k === "local" ? "What you type goes only to the gate running on this computer" + (Engine.reader().available ? ". A contract you read from its text is also sent to the Anthropic API." : ".") : k === "browser" ? "What you type stays in this browser tab." : "What you type is not sent anywhere."); }

  /* the contract's text and the reading of it */
  var byoKey = "";      // a visitor's own API key, for a page with no server to read for it. Held in this variable only: never stored, never sent to this page's host
  var src = blankSrc(), strip = $("div", { class: "srcs" }), provEl = $("span", { class: "prov" }), checkNo = 0, checkTimer = null, dlg = null;
  function blankSrc() { return { text: "", sample: null, linked: false, reading: null, readText: null, edited: false, confirmed: null, check: null, replay: null }; }
  function slimSrc() { var keep = src.text.length <= 60000; return { text: keep ? src.text : "", sample: keep ? src.sample : null, linked: keep && src.linked, reading: src.reading, edited: src.edited, confirmed: src.confirmed }; }
  /* A reading counts as confirmed only with a name, and only for the exact terms that were confirmed
     (the gate checks the hash again). Editing a term afterwards clears the confirmation. */
  function isConfirmed() { return !!(src.confirmed && src.confirmed.by && src.confirmed.terms_sha256); }
  function unconfirmed() { return !!(src.reading && !isConfirmed()); }
  /* Where the terms came from and who confirmed them: sent with every call, and written into the certificate. */
  function provenance() {
    var r = src.reading, c = src.confirmed;
    if (!r) return { source: "typed" };
    var out = { source: "model_read", model: r.model, model_served: r.model_served, read_at: r.at, text_sha256: r.text_sha256, prompt_sha256: r.system_sha256, edited_after_read: !!src.edited, saved_reading: !!r.saved };
    if (isConfirmed()) out.confirmed = { by: c.by, at: new Date(c.at).toISOString(), terms_sha256: c.terms_sha256, open_findings: c.open };
    return out;
  }
  function hhmm(ms) { var t = new Date(ms); return ("0" + t.getHours()).slice(-2) + ":" + ("0" + t.getMinutes()).slice(-2); }
  function checkLine(c) {
    if (!c) return "Checking the terms against the text";
    if (!c.ok) return "The terms could not be checked against the text";
    var back = src.replay && src.replay.ok && src.replay.rejected ? "; " + src.replay.rejected + " month" + (src.replay.rejected === 1 ? "" : "s") + " already posted would be rejected under them" : "";
    return (c.open ? c.open + " finding" + (c.open === 1 ? "" : "s") + " when the terms are checked against the text" : "The terms agree with the text") + back;
  }
  function openCount() { var c = src.linked ? src.check : null; return (c && c.ok ? c.open : 0) + (src.replay && src.replay.ok ? src.replay.rejected : 0); }
  function posted() { return ((I.ledger.billing_events || []).length + (I.ledger.recognition || []).length) > 0; }
  /* The no-model checks on the terms as they stand against the text. Runs after every change to either. */
  function recheck() {
    clearTimeout(checkTimer);
    if (!src.text.trim() || !src.linked) { checkNo++; src.check = null; src.replay = null; drawStrip(); if (dlg) dlg.draw(); return; }
    checkTimer = setTimeout(function () {
      var mine = ++checkNo;
      Engine.call("check", { terms: I.terms, text: src.text }).then(function (res) { if (mine !== checkNo) return; src.check = res; drawStrip(); if (dlg) dlg.draw(); });
      /* the fourth check needs the gate: every month already posted, put to it again under these terms */
      if (!posted()) { src.replay = { ok: true, has_postings: false, months: [], rejected: 0, findings: [] }; return; }
      src.replay = null;
      Engine.call("replay", { terms: I.terms, history: I.history, ledger: I.ledger, level: level }).then(function (res) { if (mine !== checkNo) return; src.replay = res; drawStrip(); if (dlg) dlg.draw(); });
    }, 220);
  }
  function drawStrip() {
    var has = !!src.text.trim(), r = src.reading, c = src.linked ? src.check : null, un = unconfirmed(), title, sub, label;
    var open = !!(c && (!c.ok || openCount()));
    if (r) {
      title = "Read from the contract text by " + modelLabel(r.model) + (src.edited ? ", then edited" : "");
      sub = (un ? (src.edited && !src.confirmed ? "Edited since it was read: not confirmed by a person. " : "Not confirmed by a person. ") : "Confirmed by " + src.confirmed.by + " at " + hhmm(src.confirmed.at) + ". ") + (src.linked ? checkLine(c) + "." : "");
      label = un ? "Review and confirm" : "Open";
    } else if (has && src.linked) { title = "Contract text attached"; sub = "These terms were typed in. " + checkLine(c) + "."; label = "Open the text"; }
    else { title = has ? "Contract text not read yet" : "No contract text"; sub = "These terms were typed in."; label = "Read from contract text"; }
    strip.className = "srcs" + (un || open ? " hold" : r ? " pass" : "");
    strip.textContent = "";
    strip.appendChild($("span", { class: "sti" }, [icon("doc", 15)]));
    strip.appendChild($("div", { class: "stt" }, [$("b", { text: title }), $("span", { text: sub })]));
    strip.appendChild($("button", { type: "button", class: "btn sm" + (un ? " primary" : ""), onclick: function () { openReader(); } }, [label]));
    provEl.textContent = ""; if (un) provEl.appendChild(chip("hold", "Unconfirmed"));
  }

  /* The reader: contract text on the left, what was read on the right. */
  function openReader() {
    if (dlg) return;
    var el = $("dialog", { class: "rd", "aria-labelledby": "rd-title", "data-pane": "text" });
    var model = RD.default_model; try { model = localStorage.getItem("proof-gate-model") || model; } catch (e) {}
    if (!(RD.models || []).some(function (m) { return m.id === model; })) model = RD.default_model;
    var busy = false, err = null, editing = !src.text.trim() || !src.linked, doc = null, hot = { spans: [], paths: [] }, confirming = false;
    var confirmer = ""; try { confirmer = localStorage.getItem("proof-gate-confirmer") || ""; } catch (e) {}
    var bar = $("div", { class: "rdbar" }), thead = $("div", { class: "colh" }), tpane = $("div", { class: "rdsc" }), rpane = $("div", { class: "rdsc" }), foot = $("div", { class: "rdfoot" });
    var tabs2 = segmented(["Contract text", "What was read"], function (i) { el.setAttribute("data-pane", i ? "read" : "text"); }, "Reader panes");
    function pane(i) { tabs2.set(i); el.setAttribute("data-pane", i ? "read" : "text"); }
    function close() { el.close(); }
    function savedFor() { var s = sampleById(src.sample); return s && s.text === src.text && s.readings ? s.readings[model] || null : null; }

    function loadText(text, sample) {
      src.text = text; src.sample = sample || null; src.linked = false; src.check = null; editing = false; err = null; hot = { spans: [], paths: [] };
      recheck(); draw(true); tpane.scrollTop = 0;
    }
    function read() {
      var text = src.text, live = Engine.reader().available, saved = savedFor();
      if (busy || !text.trim() || !(live || saved || byoKey)) return;
      err = null;
      if (!live && byoKey) return readHere(text);
      if (!live) return adopt(clone(saved.terms), clone(saved.reading), null, text);
      busy = true; editing = false; draw(true);
      Engine.call("read", { text: text, model: model }).then(function (res) {
        busy = false;
        if (!res.ok) { err = res; draw(true); return; }
        adopt(res.terms, res.reading, res.check, text);
      });
    }
    /* No server holds a key here, so this browser makes the model call itself with the visitor's own key.
       The request comes from extract/api.py (the same prompt and limits as the server's read) and the
       reply goes back to it to be parsed and checked. Key and text go to the Anthropic API and nowhere else. */
    function readHere(text) {
      var t0 = Date.now(), key = byoKey, fail = function (res) { busy = false; err = res; draw(true); };
      busy = true; editing = false; draw(true);
      Engine.call("request", { text: text, model: model }).then(function (q) {
        if (!q.ok) return fail(q);
        fetch("https://api.anthropic.com/v1/messages", { method: "POST", headers: { "content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01", "anthropic-dangerous-direct-browser-access": "true" }, body: JSON.stringify(q.body) })
          .then(function (r) { return r.json(); })
          .catch(function () { return { error: { message: "the Anthropic API could not be reached from this browser" } }; })
          .then(function (resp) { return Engine.call("parsed", { text: text, model: model, response: resp, latency_s: Math.round((Date.now() - t0) / 100) / 10 }); })
          .then(function (res) { if (!res.ok) return fail(res); busy = false; adopt(res.terms, res.reading, res.check, text); });
      });
    }
    function keyBox() {
      var inp = $("input", { type: "password", class: "rdwho rdkey", placeholder: "sk-ant-…", autocomplete: "off", spellcheck: "false", "aria-label": "Your Anthropic API key", value: byoKey });
      inp.addEventListener("input", function () { byoKey = inp.value.trim(); drawBar(); });
      return $("div", { class: "banner info rdbyo" }, [$("b", { text: "Read your own text with your own API key. " }),
        "The key and the contract text go from this browser straight to the Anthropic API, and the call is billed to that key. This page's host sees neither. The key is kept only while this tab is open.",
        $("div", { class: "addrow" }, [inp, byoKey ? $("button", { type: "button", class: "btn sm", text: "Forget the key", onclick: function () { byoKey = ""; draw(true); } }) : null])]);
    }
    /* Put a reading in as the contract. It stays unconfirmed until a person confirms it. */
    function adopt(terms, reading, check, text) {
      var before = canon(I.terms), out = { schema: "terms/1", contract_id: I.terms.contract_id || "NEW-1" };
      Object.keys(terms).forEach(function (k) { if (k !== "schema" && k !== "contract_id") out[k] = terms[k]; });
      if (!out.currency) out.currency = "USD";
      if (!Array.isArray(out.clauses)) out.clauses = [];
      if (!Array.isArray(out.change_orders)) out.change_orders = [];
      I.terms = out;
      reading.same = canon(out) === before;
      src.reading = reading; src.readText = text; src.confirmed = null; src.linked = true; src.check = check && check.ok ? check : null;
      editing = false; hot = { spans: [], paths: [] };
      buildCards(); changed("terms", "Terms read from the contract text"); src.edited = false; drawResult();
      draw(true); pane(1);
    }
    /* Confirming binds a name to these exact terms: the hash comes from the gate, which checks it again on every run. */
    function confirmTerms() {
      var name = confirmer.trim();
      if (!name || confirming) return;
      confirming = true; drawFoot();
      Engine.call("rules", request()).then(function (res) {
        confirming = false;
        if (!res.ok || !res.hashes) { err = { error: "These terms could not be confirmed: " + (res.error || "the gate did not answer.") }; draw(true); return; }
        try { localStorage.setItem("proof-gate-confirmer", name); } catch (e) {}
        src.confirmed = { by: name, at: Date.now(), terms_sha256: res.hashes.terms, open: src.check && src.check.ok ? openCount() : null };
        close();
      });
    }

    function drawBar() {
      bar.textContent = "";
      var live = Engine.reader().available, saved = savedFor(), has = !!src.text.trim(), s = sampleById(src.sample);
      var pick = $("select", { "aria-label": "Load a sample contract" });
      pick.appendChild($("option", { value: "", text: "Load a sample contract" }));
      [["example", "This page's examples"], ["long", "Long-form contracts (made up)"]].forEach(function (g) {
        var og = $("optgroup", { label: g[1] });
        (RD.samples || []).forEach(function (x) { if (x.kind === g[0]) og.appendChild($("option", { value: x.id, text: x.title + " (" + (SHAPES[x.shape] || words(x.shape)).toLowerCase() + (x.hint ? ", " + x.hint : "") + ")" })); });
        if (og.childNodes.length) pick.appendChild(og);
      });
      pick.value = s && s.text === src.text ? s.id : "";
      pick.addEventListener("change", function () { var x = sampleById(pick.value); if (x) loadText(x.text, x.id); });
      var msel = $("select", { "aria-label": "Model that reads the contract" });
      (RD.models || []).forEach(function (m) { var o = $("option", { value: m.id, text: m.label }); if (m.id === model) o.selected = true; msel.appendChild(o); });
      msel.addEventListener("change", function () { model = msel.value; try { localStorage.setItem("proof-gate-model", model); } catch (e) {} drawBar(); drawRead(); });
      var again = src.reading && src.readText === src.text && src.reading.model === model;
      var go = $("button", { type: "button", class: "btn primary", onclick: read }, busy ? [$("span", { class: "spin" }), "Reading"] : [icon("doc", 14), !live && !byoKey && saved ? "Show saved reading" : again ? "Read again" : "Read contract"]);
      go.disabled = busy || !has || !(live || saved || byoKey);
      bar.appendChild(pick); bar.appendChild($("span", { class: "sp" })); bar.appendChild($("span", { class: "small", text: "Read with" })); bar.appendChild(msel); bar.appendChild(go);
    }
    function drawText() {
      var keep = tpane.scrollTop, show = src.linked && src.check && src.check.ok && !editing, n = src.text.length;
      thead.textContent = ""; tpane.textContent = ""; doc = null;
      thead.appendChild($("span", { class: "eyebrow", text: "Contract text" }));
      thead.appendChild($("span", { class: "rdtools" }, [$("span", { class: "small", text: n ? n.toLocaleString("en-US") + " characters" : "" }),
        n && !busy ? $("button", { type: "button", class: "btn link", text: editing ? "Done" : "Edit text", onclick: function () { editing = !editing; draw(true); if (editing) { var t = tpane.querySelector("textarea"); if (t) t.focus(); } } }) : null]));
      if (editing || !n) {
        var ta = $("textarea", { class: "rdta", spellcheck: "false", "aria-label": "Contract text", placeholder: "Paste a contract here: the agreement and any change orders to it. Or load a sample above." });
        ta.value = src.text;
        ta.addEventListener("input", function () {
          src.text = ta.value; if (src.text.length > (RD.max_chars || 150000)) src.text = src.text.slice(0, RD.max_chars || 150000);
          var s = sampleById(src.sample); if (s && s.text !== src.text) src.sample = null;
          drawBar(); drawFoot(); if (!src.linked) drawRead(); recheck();
        });
        tpane.appendChild(ta); editing = true;
        return;
      }
      if (show) {
        doc = docView(src.text, src.check, function (m, users) {
          hot = { spans: [[m._a, m._b]], paths: users.map(function (u) { return u.path; }) };
          doc.show(hot.spans, false); markRows(true); if (users.length) pane(1);
        });
        tpane.appendChild(doc.el);
        var unused = src.check.figures.filter(function (f) { return !f.used; }).length;
        tpane.appendChild($("div", { class: "legend rdleg" }, [$("span", null, [$("i", { class: "us" }), "used by a term"]), unused ? $("span", null, [$("i", { class: "un" }), "in the text, used by no term"]) : null, $("span", { class: "small", text: "Click a figure to see which term uses it." })]));
        doc.show(hot.spans, false);
      } else tpane.appendChild($("div", { class: "doc", text: src.text }));
      tpane.scrollTop = keep;
    }
    function markRows(scroll) {
      var first = null;
      Array.prototype.forEach.call(rpane.querySelectorAll("[data-path]"), function (b) { var on = hot.paths.indexOf(b.getAttribute("data-path")) >= 0; b.classList.toggle("on", on); if (on && !first) first = b; });
      if (first && scroll) first.scrollIntoView({ block: "center", behavior: "smooth" });
    }
    function locate(v) {       // show where the text states this value
      hot = { spans: v.spans, paths: [v.path] }; markRows(false);
      if (doc && doc.show(v.spans)) pane(0);
    }
    function drawRead() {
      var keep = rpane.scrollTop, r = src.reading, c = src.linked ? src.check : null, live = Engine.reader().available, T = RD.tested || {};
      rpane.textContent = "";
      var prompt = $("details", null, [$("summary", { text: "What the model is told" }), $("p", { class: "small", text: "This prompt and the contract text are all the model sees. It holds the terms format and nothing about how terms are billed or checked." }),
        $("pre", { class: "smt open rdprompt", text: RD.prompt || "" }), $("div", { class: "small mono", text: "sha256 " + (RD.prompt_sha256 || "") })]);
      if (busy) {
        rpane.appendChild($("div", { class: "banner info" }, [$("span", { class: "spin" }), "Reading the contract with " + modelLabel(model), $("div", { class: "small", text: (Engine.reader().available ? "One model call on this computer's API key." : "One model call from this browser on your own API key.") + " Then four checks that use no model." })]));
        rpane.appendChild(prompt); return;
      }
      if (err) rpane.appendChild($("div", { class: "banner fail" }, [$("b", { text: "No reading. " }), err.error || "The reader did not answer.", err.raw ? $("details", null, [$("summary", { text: "What the model replied" }), $("pre", { class: "smt open", text: err.raw })]) : null]));
      if (!src.linked) {
        var has = !!src.text.trim(), saved = savedFor();
        rpane.appendChild($("div", { class: "rdintro" }, [$("div", { class: "ot", text: has ? "Not read yet" : "No contract text yet" }),
          $("ol", null, [$("li", { text: "Paste a contract on the left, or load a sample." }), $("li", { text: "A model reads it into the terms the gate uses: amounts, dates, rates, milestones, change orders." }),
            $("li", { text: "Three checks that use no model compare the terms with the text, and a fourth replays what is already posted against them. You confirm the terms before the gate runs on them." })])]));
        if (!live && Engine.state.kind === null && Engine.state.state !== "off") rpane.appendChild($("div", { class: "banner info" }, [$("span", { class: "spin" }), "Looking for a reader"]));
        else if (!live) rpane.appendChild($("div", { class: "banner " + (has && !saved ? "hold" : "info") }, [$("b", { text: "This page has no language model. " }),
          Engine.state.kind === "local" ? (Engine.reader().why || "Reading is off on this server.") + " Saved readings of the samples still work." : "It can show the saved reading of a sample, made earlier from exactly that text. To read your own text, use your own API key below, or run the page on your computer with make ui."]));
        if (!live && Engine.state.state !== "off" && Engine.state.kind !== null) rpane.appendChild(keyBox());
        else rpane.appendChild($("div", { class: "banner info" }, [$("b", { text: "Reading sends the text to the Anthropic API. " }), "This demo is for made-up contracts: do not paste a confidential one. The server keeps no copy of the text."]));
        rpane.appendChild(prompt); return;
      }
      if (!live && !savedFor() && (!r || src.readText !== src.text)) rpane.appendChild($("div", { class: "banner info" }, [$("b", { text: "This page has no language model, so it cannot read this text. " }),
        Engine.state.kind === "local" ? (Engine.reader().why || "Reading is off on this server.") : "It shows saved readings of the samples as they are. The checks below still run on whatever you change."]));
      if (!live && Engine.state.state !== "off" && (!r || src.readText !== src.text || byoKey)) rpane.appendChild(keyBox());
      /* how these terms got here */
      if (r) {
        var u = r.usage || {}, tin = (u.input_tokens || 0) + (u.cache_read_input_tokens || 0) + (u.cache_creation_input_tokens || 0);
        var how = r.saved ? "Saved reading by " + modelLabel(r.model) + ", " + r.saved + (r.at ? " on " + nice(String(r.at).slice(0, 10)) : "") + ". This page has no model, so it shows a reading made earlier of exactly this text."
          : "Read by " + modelLabel(r.model) + (r.latency_s != null ? " in " + r.latency_s + " seconds" : "") + (tin ? " · " + tin.toLocaleString("en-US") + " tokens in, " + (u.output_tokens || 0).toLocaleString("en-US") + " out" : "") + (r.cost_usd != null ? " · $" + (+r.cost_usd).toFixed(4) : "") + (r.via === "browser" ? ", called from this browser with your own key" : "") + ".";
        rpane.appendChild($("p", { class: "rvmeta" }, [how, r.same && !src.edited ? " The reading gives the same terms that were here before." : "", src.edited ? " The terms have been edited by hand since." : "", src.readText !== null && src.readText !== src.text ? " The text has been edited since it was read." : ""]));
      } else rpane.appendChild($("p", { class: "rvmeta", text: "These terms were typed in, not read from this text. The checks below compare them with it." }));
      /* the checks */
      if (!c) rpane.appendChild($("div", { class: "banner info" }, [$("span", { class: "spin" }), "Checking the terms against the text"]));
      else if (!c.ok) rpane.appendChild($("div", { class: "banner hold" }, [$("b", { text: "The checks could not run. " }), c.error]));
      else {
        c.checks.forEach(function (k) {
          var n = k.findings.length, box = $("div", { class: "rdchk" + (n ? " hold" : "") });
          box.appendChild($("div", { class: "rdck" }, [k.skipped ? glyph("hold") : glyph(n ? "hold" : "pass"), $("span", { class: "rdct", text: k.title }), $("span", { class: "rdcn", text: k.skipped ? "no text" : n ? n + " finding" + (n === 1 ? "" : "s") : "holds" })]));
          if (n) box.appendChild($("ul", null, k.findings.map(function (f) {
            var li = $("li"), jump = null;
            if (k.id === "grounding") jump = function () { hot = { spans: [], paths: [f.path] }; if (doc) doc.show([], false); markRows(true); };
            if (k.id === "coverage") jump = function () { var sp = c.figures.filter(function (g) { return !g.used && g.show === f.show && g.kind === f.kind; }).map(function (g) { return [g.start, g.end]; }); hot = { spans: sp, paths: [] }; markRows(false); if (doc && doc.show(sp)) pane(0); };
            li.appendChild(jump ? $("button", { type: "button", class: "rdfind", text: nice(f.text), onclick: jump }) : $("span", { text: nice(f.text) }));
            if (f.detail) li.appendChild($("div", { class: "small", text: nice(f.detail) }));
            return li;
          })));
          rpane.appendChild(box);
        });
        var rp = src.replay, rbox = $("div", { class: "rdchk" + (rp && rp.ok && rp.rejected ? " hold" : "") }), rn = rp && rp.ok ? rp.months.length : 0;
        rbox.appendChild($("div", { class: "rdck" }, [!rp ? $("span", { class: "spin" }) : !rp.ok || !rp.has_postings ? glyph("hold") : glyph(rp.rejected ? "hold" : "pass"), $("span", { class: "rdct", text: "Entries already posted still pass the gate under these terms" }),
          $("span", { class: "rdcn", text: !rp ? "checking" : !rp.ok ? "could not run" : !rp.has_postings ? "nothing posted" : rp.rejected ? rp.rejected + " of " + rn + " month" + (rn === 1 ? "" : "s") + " rejected" : rn + " month" + (rn === 1 ? "" : "s") + " hold" })]));
        if (rp && rp.ok && rp.rejected) rbox.appendChild($("ul", null, rp.findings.map(function (f) { return $("li", null, [$("span", { text: f.text }), f.detail ? $("div", { class: "small", text: nice(f.detail) }) : null]); })));
        if (rp && !rp.ok) rbox.appendChild($("div", { class: "small", style: "padding:0 12px 10px", text: rp.error || "" }));
        rpane.appendChild(rbox);
        rpane.appendChild($("p", { class: "small rdnote", text: "The fourth check uses the gate, not the text: it replays each month under Already posted against these terms (" + level + " rules). A month that would now be rejected means a term was misread or the posting was wrong. " }));
        rpane.appendChild($("p", { class: "small rdnote", text: "The checks use no model and no answer key. " + (T.misreadings ? "In this project's test they caught " + T.caught + " of " + T.misreadings + " planted misreadings and raised " + (T.false_alarms ? T.false_alarms : "no") + " false alarm on " + T.correct_readings + " correct readings, all of made-up contracts. " : "") + "They do not catch a wrong choice between two readings the text supports. A real contract also states figures that are not billing terms, and the third check will list those." }));
      }
      /* the terms, value by value */
      var by = {}; if (c && c.ok) c.values.forEach(function (v) { by[v.path] = v; });
      rpane.appendChild($("div", { class: "colh rdth" }, [$("span", { class: "eyebrow", text: "The terms" }), $("span", { class: "small", text: c && c.ok ? "Click a value to see where the text states it." : "" })]));
      termGroups(I.terms).forEach(function (g) {
        var box = $("div", { class: "rvg" }, [$("div", { class: "rvgh", text: g.title })]);
        (g.lines.length ? g.lines : [{ title: "", vals: [], depth: 0 }]).forEach(function (ln) {
          var row = $("div", { class: "rvl" + (ln.depth ? " sub" : "") });
          if (ln.title) row.appendChild($("span", { class: "rvlt", text: ln.title }));
          if (!ln.vals.length && !ln.title) row.appendChild($("span", { class: "small", text: "No values." }));
          ln.vals.forEach(function (v) {
            var hit = by[v.path], can = hit && hit.spans.length, bad = hit && !hit.grounded;
            var b = $(can ? "button" : "span", { class: "rvv" + (can ? " loc" : "") + (bad ? " bad" : ""), "data-path": v.path }, [$("span", { class: "rvc", text: v.cap + (bad ? " · not in the text" : can && hit.spans.length > 1 ? " · stated " + hit.spans.length + " times" : "") }), $("span", { class: "rvval", text: v.show })]);
            if (can) { b.setAttribute("type", "button"); b.title = "Show where the text states this"; b.addEventListener("click", function () { locate(hit); }); }
            row.appendChild(b);
          });
          box.appendChild(row);
        });
        rpane.appendChild(box);
      });
      rpane.appendChild(prompt);
      markRows(false); rpane.scrollTop = keep;
    }
    function drawFoot() {
      foot.textContent = "";
      var un = unconfirmed(), n = openCount();
      foot.appendChild($("span", { class: "small", text: un ? "A proof is only as good as the terms it is given. Until you confirm these, the gate will not run on them. Your name goes on every certificate made from them, as you type it: it is not verified." + (n ? " " + n + " finding" + (n === 1 ? " is" : "s are") + " still open." : "")
        : src.reading ? "Confirmed by " + src.confirmed.by + " at " + hhmm(src.confirmed.at) + ". Changing a term afterwards means confirming again." : "Reading replaces the contract's terms. Facts, postings and the proposed action are left as they are." }));
      var btns = $("span", { class: "rdbtns" }, [$("button", { type: "button", class: "btn", text: un ? "Close without confirming" : "Close", onclick: close })]);
      if (un) {
        var who = $("input", { type: "text", class: "rdwho", placeholder: "Your name", "aria-label": "Your name, recorded on the certificate", maxlength: "120", value: confirmer });
        var ok = $("button", { type: "button", class: "btn primary", onclick: confirmTerms }, confirming ? [$("span", { class: "spin" }), "Confirming"] : [icon("check", 14), "Confirm terms"]);
        ok.disabled = !confirmer.trim() || confirming;
        who.addEventListener("input", function () { confirmer = who.value; ok.disabled = !confirmer.trim() || confirming; });
        who.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); confirmTerms(); } });
        btns.insertBefore(who, btns.firstChild); btns.appendChild(ok);
      }
      foot.appendChild(btns);
    }
    function draw(all) { drawBar(); if (all || !editing) drawText(); drawRead(); drawFoot(); }

    el.appendChild($("div", { class: "rdh" }, [$("div", null, [$("h2", { id: "rd-title", text: "Read a contract" }), $("p", { text: "Contract text in, terms out: one model call, four checks with no model, then your confirmation." })]),
      $("button", { type: "button", class: "xbtn", title: "Close", "aria-label": "Close", onclick: close }, [icon("cross", 14)])]));
    el.appendChild(bar); el.appendChild($("div", { class: "rdtabs" }, [tabs2.el]));
    el.appendChild($("div", { class: "rdbody" }, [$("section", { class: "rdp t" }, [thead, tpane]), $("section", { class: "rdp r" }, [$("div", { class: "colh" }, [$("span", { class: "eyebrow", text: "What was read" })]), rpane])]));
    el.appendChild(foot);
    el.addEventListener("close", function () { el.remove(); dlg = null; drawStrip(); refreshHeads(); drawResult(); preview(); });
    el.addEventListener("click", function (e) { if (e.target === el) close(); });
    document.body.appendChild(el);
    dlg = { el: el, draw: function () { draw(false); } };
    tabs2.set(0); draw(true);
    if (typeof el.showModal === "function") el.showModal(); else el.setAttribute("open", "");
    if (src.linked) pane(src.reading && !src.confirmed ? 1 : 0);
  }


  var CARDS = [
    ["terms", "Contract", "doc", function () { var t = I.terms, c = function (x) { return clauseOf(I, x); }, n;
      if (t.shape === "fixed_price") { n = ((c("milestones") || {}).items || []).length; return "Fixed price · " + money((c("fixed_fee") || {}).total || 0) + " · " + n + " milestone" + (n === 1 ? "" : "s"); }
      if (t.shape === "time_and_materials") { n = ((c("rate_card") || {}).rates || []).length; return "Time and materials · " + (c("billing_cap") ? "cap " + money(c("billing_cap").amount || 0) : "no cap") + " · " + n + " role" + (n === 1 ? "" : "s"); }
      if (t.shape === "retainer") return "Retainer · " + money((c("retainer") || {}).monthly_fee || 0) + " a month";
      return words(t.shape); }],
    ["history", "Facts so far", "clock", function () { var h = I.history, out = []; [["approvals", "approval"], ["claims", "claim"], ["determinations", "decision"], ["assignments", "assignment"], ["timecards", "timecard"]].forEach(function (x) { var n = (h[x[0]] || []).length; if (n) out.push(n + " " + x[1] + (n === 1 ? "" : "s")); }); return out.join(" · ") || "Nothing recorded yet"; }],
    ["ledger", "Already posted", "ledger", function () { var t = totals(I.ledger); return t.events + t.lines ? money(t.billed) + " billed · " + money(t.recognised) + " recognised" : "Nothing posted yet"; }],
    ["action", "Proposed action", "bolt", function () { var a = I.action, t = totals(a.post || {}), out = []; if (a.change_order) out.push("Change order " + a.change_order.id); if (t.events) out.push("bills " + money(t.billed)); if (t.lines) out.push("recognises " + money(t.recognised)); if (a.schedule) out.push(a.schedule.length + " schedule entr" + (a.schedule.length === 1 ? "y" : "ies")); return (out.join(" · ") || "Nothing proposed yet") + " · as of " + shortDate(a.as_of); }]
  ];
  function totals(l) { var ev = l.billing_events || [], ln = l.recognition || []; return { events: ev.length, lines: ln.length, billed: ev.reduce(function (a, e) { return a + (e.items || []).reduce(function (b, i) { return b + (+i.amount || 0); }, 0); }, 0), recognised: ln.reduce(function (a, x) { return a + (+x.amount || 0); }, 0) }; }
  function reach(a) { var t = totals(a.post || {}), later = (a.schedule || []).length > 0; (a.schedule || []).forEach(function (e) { if (e.kind === "billing") t.billed += +e.amount || 0; else if (e.kind === "recognition") t.recognised += +e.amount || 0; }); t.later = later; return t; }

  /* inputs */
  function buildCards() {
    cIn.textContent = "";
    cIn.appendChild($("div", { class: "colh" }, [$("span", { class: "eyebrow", text: "Inputs" }), $("span", { class: "small", text: "What the gate is given" })]));
    CARDS.forEach(function (c, n) {
      var key = c[0], el = $("section", { class: "inp" + (cards[key] && cards[key].closed ? " closed" : "") }), sum = $("span", { class: "is" }), hash = $("span", { class: "phash" }), body = $("div", { class: "ib" });
      var raw = $("button", { type: "button", class: "xbtn", title: "Edit as JSON", "aria-label": "Edit " + c[1].toLowerCase() + " as JSON", "aria-pressed": "false", onclick: function (e) { e.stopPropagation(); cards[key].json = !cards[key].json; cards[key].closed = false; el.classList.remove("closed"); raw.setAttribute("aria-pressed", String(cards[key].json)); drawBody(key); } }, [icon("code", 13)]);
      var head = $("div", { class: "ih" }, [$("button", { type: "button", class: "iht", "aria-expanded": String(!(cards[key] && cards[key].closed)), onclick: function () { cards[key].closed = !cards[key].closed; el.classList.toggle("closed", cards[key].closed); head.firstChild.setAttribute("aria-expanded", String(!cards[key].closed)); } },
        [$("span", { class: "pi" }, [icon(c[2], 15)]), $("span", { style: "min-width:0;flex:1" }, [$("span", { class: "it", text: c[1] }), sum])]), key === "terms" ? provEl : null, hash, raw]);
      el.appendChild(head); el.appendChild(body); cIn.appendChild(el);
      cards[key] = { el: el, sum: sum, hash: hash, body: body, summary: c[3], closed: cards[key] ? cards[key].closed : false, json: false };
      ctxFor[key] = { inputs: function () { return I; }, edit: function () { changed(key); }, reshape: function (note) { drawBody(key); changed(key, note); } };
      drawBody(key);
    });
    cIn.appendChild(whereNote); sayWhere();
  }
  function drawBody(key) {
    var b = cards[key].body, ctx = ctxFor[key], o = I[key]; b.textContent = "";
    if (key === "terms") { b.appendChild(strip); drawStrip(); }
    if (cards[key].json) {
      var ta = $("textarea", { class: "jsonta", spellcheck: "false", rows: "14", "aria-label": key + " as JSON" }), msg = $("div", { class: "small jmsg" });
      ta.value = JSON.stringify(o, null, 2);
      ta.addEventListener("input", function () { try { var v = JSON.parse(ta.value); if (!isObj(v)) throw new Error("It must be an object."); I[key] = v; ta.classList.remove("bad"); msg.textContent = ""; changed(key); } catch (e) { ta.classList.add("bad"); msg.textContent = "Not valid JSON yet: " + e.message; } });
      b.appendChild(ta); b.appendChild(msg); return;
    }
    if (key === "terms") {
      var shape = $("label", { class: "fld f-enum" }, [$("span", { class: "fl", text: "Billing type" })]), sel = $("select");
      Object.keys(SHAPES).concat(SHAPES[o.shape] ? [] : [o.shape]).forEach(function (s) { var op = $("option", { value: s, text: SHAPES[s] || words(s) }); if (s === o.shape) op.selected = true; sel.appendChild(op); });
      sel.addEventListener("change", function () { var keep = { project_name: o.project_name, client: o.client, provider: o.provider, contract_id: o.contract_id }, fresh = blankInputs(sel.value); Object.keys(keep).forEach(function (k) { fresh.terms[k] = keep[k]; }); I = fresh; known = null; buildCards(); changed("terms", "Billing type changed: the other inputs were cleared"); });
      shape.appendChild(sel);
      var top = objForm(o, "terms", "terms", ctx, ["project_name", "client", "contract_id", "start_date", "end_date"]);
      top.firstChild.insertBefore(shape, top.firstChild.childNodes[3] || null);
      b.appendChild(top);
      b.appendChild(listForm(o.clauses, "clauses", "terms.clauses", ctx));
      b.appendChild(listForm(o.change_orders || (o.change_orders = []), "change_orders", "terms.change_orders", ctx));
    } else if (key === "history") {
      var empty = [];
      ["approvals", "claims", "determinations", "assignments", "timecards"].forEach(function (k) { if (!o[k]) o[k] = []; if (o[k].length) b.appendChild(listForm(o[k], k, "history." + k, ctx)); else empty.push(k); });
      if (empty.length) b.appendChild($("div", { class: "addrow" }, [$("span", { class: "small", text: "Record:" })].concat(empty.map(function (k) { var nm = LIST_NAMES[k]; return $("button", { type: "button", class: "btn sm", onclick: function () { var c = addChoices("history." + k, I)[0]; o[k].push(c.make()); ctx.reshape("Added " + nm[1]); } }, [icon("plus", 12), cap1(nm[1])]); }))));
    } else if (key === "ledger") {
      b.appendChild(listForm(o.billing_events || (o.billing_events = []), "billing_events", "ledger.billing_events", ctx));
      b.appendChild(listForm(o.recognition || (o.recognition = []), "recognition", "ledger.recognition", ctx));
    } else {
      var kind = $("label", { class: "fld f-enum" }, [$("span", { class: "fl", text: "Kind of action" })]), ksel = $("select");
      [["billing_schedule", "Post billing and revenue"], ["change_request", "Change order"], ["replan", "Re-plan"]].forEach(function (x) { var op = $("option", { value: x[0], text: x[1] }); if (x[0] === o.type) op.selected = true; ksel.appendChild(op); });
      ksel.addEventListener("change", function () { o.type = ksel.value; ctx.edit(); }); kind.appendChild(ksel);
      var head = objForm(o, "action", "action", ctx, ["as_of"]); head.firstChild.insertBefore(kind, head.firstChild.firstChild); b.appendChild(head);
      if (!o.post) o.post = { billing_events: [], recognition: [] };
      b.appendChild($("div", { class: "grp", text: "To post now" }));
      b.appendChild(listForm(o.post.billing_events || (o.post.billing_events = []), "billing_events", "action.post.billing_events", ctx));
      b.appendChild(listForm(o.post.recognition || (o.post.recognition = []), "recognition", "action.post.recognition", ctx));
      var more = [];
      if (o.schedule) { b.appendChild($("div", { class: "grp", text: "To happen later" })); b.appendChild(listForm(o.schedule, "schedule", "action.schedule", ctx, function () { delete o.schedule; ctx.reshape("Removed the forward schedule"); })); }
      else more.push(["Forward schedule", function () { o.schedule = []; ctx.reshape("Added a forward schedule"); }]);
      if (o.change_order) {
        b.appendChild($("div", { class: "grp" }, ["Proposed change order", $("button", { type: "button", class: "xbtn", title: "Remove the change order", "aria-label": "Remove the change order", onclick: function () { delete o.change_order; if (o.type === "change_request") o.type = "billing_schedule"; ctx.reshape("Removed the change order"); } }, [icon("cross", 12)])]));
        b.appendChild(objForm(o.change_order, "change_order", "action.change_order", ctx));
      } else more.push(["Change order", function () { o.change_order = { id: nextId(I, "CO-"), signed_date: o.as_of, effective_date: o.as_of, ops: [] }; o.type = "change_request"; ctx.reshape("Added a change order"); }]);
      if (o.plan) { b.appendChild($("div", { class: "grp" }, ["Revised delivery plan", $("button", { type: "button", class: "xbtn", title: "Remove the plan", "aria-label": "Remove the plan", onclick: function () { delete o.plan; ctx.reshape("Removed the plan"); } }, [icon("cross", 12)])])); b.appendChild(listForm(o.plan.assignments || (o.plan.assignments = []), "assignments", "action.plan.assignments", ctx)); }
      else more.push(["Delivery plan", function () { o.plan = { assignments: clone(I.history.assignments || []) }; ctx.reshape("Added a delivery plan"); }]);
      if (more.length) b.appendChild($("div", { class: "addrow" }, [$("span", { class: "small", text: "Also propose:" })].concat(more.map(function (m) { return $("button", { type: "button", class: "btn sm", onclick: m[1] }, [icon("plus", 12), m[0]]); }))));
    }
  }
  function refreshHeads() {
    CARDS.forEach(function (c) { var k = c[0]; try { cards[k].sum.textContent = cards[k].summary(); } catch (e) { cards[k].sum.textContent = "Cannot be summarised"; } cards[k].hash.textContent = rules && rules.hashes ? rules.hashes[k].slice(0, 8) : ""; cards[k].hash.title = rules && rules.hashes ? "SHA-256 of this input: " + rules.hashes[k] : ""; });
    var fill = function (name, vals) { var dl = lists[name]; dl.textContent = ""; vals.forEach(function (v) { if (v) dl.appendChild($("option", { value: v })); }); };
    try {
      fill("ms", milestoneIds(I)); fill("role", ((clauseOf(I, "rate_card") || {}).rates || []).map(function (r) { return r.role; }));
      fill("tc", (I.history.timecards || []).map(function (t) { return t.id; })); fill("asg", (I.history.assignments || []).map(function (a) { return a.id; }));
      fill("be", (I.ledger.billing_events || []).concat((I.action.post || {}).billing_events || []).map(function (e) { return e.id; }));
      fill("line", (I.ledger.recognition || []).map(function (l) { return l.id; })); fill("jud", (I.terms.clauses || []).filter(function (c) { return c.type === "judgment"; }).map(function (c) { return c.id; }));
      fill("co", (I.terms.change_orders || []).map(function (c) { return c.id; }));
    } catch (e) {}
    titleEl.textContent = I.terms.project_name || "New run";
    subEl.textContent = origin + (edited ? " · edited" : "") + " · " + (SHAPES[I.terms.shape] || words(I.terms.shape)) + " · as of " + nice(I.action.as_of);
    resetBtn.disabled = !edited;
  }
  function changed(key, note) {
    var was = stale; edited = true; if (verdict && verdict.res) stale = true; flashNote = note || "";
    try { var id = I.terms.contract_id; I.history.contract_id = id; I.action.contract_id = id; I.action.action_id = id + "@" + I.action.as_of; } catch (e) {}
    refreshHeads(); if (stale !== was) { drawResult(); drawRules(false); }
    if (key === "terms") { if (src.reading) { src.edited = true; if (src.confirmed) { src.confirmed = null; drawResult(); } } recheck(); }
    else if (key !== "action") recheck();       // the replay check also depends on the facts and the ledger
    clearTimeout(timer); timer = setTimeout(preview, 180);
  }
  function request() { return { terms: I.terms, history: I.history, ledger: I.ledger, action: I.action, level: level, provenance: provenance() }; }

  /* rules */
  function preview() {
    var mine = ++askNo;
    Engine.call("rules", request()).then(function (res) { if (mine !== askNo) return; rules = res; drawRules(true); refreshHeads(); });
  }
  var levelPick = segmented(["Brief", "Curated", "Exact"], function (i) { level = ["brief", "curated", "exact"][i]; if (verdict && verdict.res) stale = true; drawResult(); preview(); recheck(); }, "Rule set");
  levelPick.set(1);
  levelPick.el.title = "Brief: only the rules in the build brief. Curated: plus guards such as no double billing. Exact: plus rules that what is due is posted in full when due.";
  function drawRules(fresh) {
    var el = cRules, st = Engine.state; el.textContent = "";
    var count = rules && rules.ok ? rules.obligations.length : 0;
    el.appendChild($("div", { class: "colh" }, [$("span", { class: "eyebrow", text: "Z3 rules for these inputs" }), levelPick.el]));
    tabN.textContent = rules && rules.ok ? String(count) : "";
    if (!rules) {
      el.appendChild($("div", { class: "banner " + (st.state === "off" ? "hold" : "info") }, st.state === "off" ? [$("b", { text: "The gate is not running here. " }), st.note] : [$("span", { class: "spin" }), st.note || "Starting the gate", st.kind === "browser" ? $("div", { class: "small", text: "The gate and the Z3 solver are loading into this tab (about 20 MB, once)." }) : null]));
      return;
    }
    if (!rules.ok) { el.appendChild($("div", { class: "banner " + (rules.offline ? "hold" : "fail") }, [$("b", { text: rules.offline ? "The gate is not running here. " : "These inputs cannot be read. " }), rules.error])); return; }
    var now = {}, added = 0, changedN = 0, gone = 0;
    rules.obligations.forEach(function (o) { now[o.id] = o.formula; });
    if (known) { Object.keys(now).forEach(function (id) { if (!(id in known)) added++; else if (known[id] !== now[id]) changedN++; }); Object.keys(known).forEach(function (id) { if (!(id in now)) gone++; }); }
    var status = {}, cx = {};
    if (verdict && verdict.res && !stale) { verdict.res.verdict.obligations.forEach(function (o) { status[o.id] = o.status; }); verdict.res.verdict.counterexamples.forEach(function (c) { cx[c.obligation] = c.text; }); }
    var bits = [count + " rule" + (count === 1 ? "" : "s") + " to prove"];
    if (rules.n_unknowns) bits.push(rules.n_unknowns + " unknown" + (rules.n_unknowns === 1 ? "" : "s") + " the solver ranges over");
    var delta = []; if (added) delta.push("+" + added + " new"); if (changedN) delta.push(changedN + " changed"); if (gone) delta.push(gone + " removed");
    el.appendChild($("div", { class: "rsum" }, [$("span", { text: bits.join(" · ") }), delta.length ? $("span", { class: "delta", text: delta.join(" · ") + (flashNote ? " · " + flashNote.toLowerCase() : "") }) : null]));
    if (rules.stage === "malformed") el.appendChild($("div", { class: "banner fail" }, [$("b", { text: "The gate would reject this action before proving anything." }), $("ul", null, rules.problems.map(function (x) { return $("li", { text: nice(x) }); }))]));
    if (rules.stage === "uncovered") el.appendChild($("div", { class: "banner hold" }, [$("b", { text: "The library has no rule for part of this contract, so the gate would answer that it needs a person." }), $("ul", null, rules.uncovered.map(function (x) { return $("li", { text: x }); })), count ? $("div", { class: "small", text: "The rules below are the ones it has for the rest. It does not run them: a proof of part of a contract is not a proof." }) : null]));
    if ((rules.unconfirmed || []).length) el.appendChild($("div", { class: "banner hold" }, [$("b", { text: "The gate would send this to a person before proving anything: the terms are not confirmed." }), $("ul", null, rules.unconfirmed.map(function (x) { return $("li", { text: x }); }))]));
    if ((rules.unsigned || []).length) el.appendChild($("div", { class: "banner hold" }, [$("b", { text: "The gate would send this action to a person: it posts under a change order nobody has signed." }), $("ul", null, rules.unsigned.map(function (x) { return $("li", { text: x }); })), count ? $("div", { class: "small", text: "The rules below are what the contract as amended would have to satisfy. The gate does not run them for this action. Remove the entries to post, and it will prove the change order on its own." }) : null]));
    (rules.conditions || []).forEach(function (x) { el.appendChild($("div", { class: "banner info" }, [$("b", { text: "A certificate here would be conditional. " }), x])); });
    (rules.judgments || []).forEach(function (j) { el.appendChild($("div", { class: "banner hold" }, [$("b", { text: "Open question for a person: " }), j.question])); });
    (rules.assumptions || []).forEach(function (a) { el.appendChild($("div", { class: "banner info" }, [$("b", { text: "Assumed about the future: " }), a])); });
    if (!count && rules.stage === "ready") el.appendChild($("div", { class: "banner info", text: "No rules yet. Add contract terms and an action on the left." }));
    rules.obligations.forEach(function (o) {
      var isNew = known && !(o.id in known), isChg = known && !isNew && known[o.id] !== o.formula, s = status[o.id];
      var target = (/\[(.*)\]$/.exec(o.id) || [])[1];
      var card = $("div", { class: "rule" + (isNew && fresh ? " new" : "") + (isChg && fresh ? " chg" : "") + (s ? " s-" + s : "") + (rules.stage === "uncovered" || rules.stage === "unsigned" || rules.stage === "unconfirmed" ? " dim" : "") });
      var mark = s === "proved" ? glyph("pass") : s === "violated" ? glyph("fail") : s ? glyph("hold") : null;
      card.appendChild($("div", { class: "rh" }, [$("span", { class: "rid", text: o.invariant }), $("span", { class: "rst", text: o.statement }), isNew ? $("span", { class: "tagn", text: "new" }) : isChg ? $("span", { class: "tagn chg", text: "changed" }) : null, mark]));
      var meta = [];
      if (target) meta.push($("span", { text: "for " + nice(target) }));
      meta.push($("span", { text: o.mode === "forward" ? "must hold in every future" : "about the ledger with this action applied" }));
      meta.push($("span", { text: o.tier === "brief" ? "from the brief" : o.tier === "added" ? "guard added by the library author" : "exactness rule" }));
      card.appendChild($("div", { class: "rm" }, meta));
      if (o.unknowns.length) card.appendChild($("div", { class: "rm" }, [$("span", { text: "unknowns:" })].concat(o.unknowns.map(function (u) { return $("code", { text: u }); }))));
      var pre = smtBlock(o.formula, true); card.appendChild(pre);
      if (cx[o.id]) card.appendChild($("div", { class: "rcx" }, [$("b", { text: "Counterexample: " }), cx[o.id]]));
      var script = null, long = pre.textContent.split("\n").length > 5 || pre.textContent.length > 420;
      var acts = $("div", { class: "ra" });
      if (long) acts.appendChild($("button", { type: "button", text: "Show all of it", onclick: function () { var on = pre.classList.toggle("open"); this.textContent = on ? "Show less" : "Show all of it"; } }));
      acts.appendChild($("button", { type: "button", text: "Whole script", title: "The self-contained SMT-LIB script for this rule: any SMT solver can re-run it. It is unsatisfiable exactly when the rule holds.", onclick: function () {
        if (script) { script.remove(); script = null; this.textContent = "Whole script"; return; }
        script = $("div", { class: "script" }, [smtBlock(o.smt2, false), $("div", { class: "small mono", text: "sha256 " + o.smt2_sha256 })]); script.firstChild.classList.add("open");
        card.appendChild(script); this.textContent = "Hide script";
      } }));
      acts.appendChild($("button", { type: "button", text: "Copy", onclick: function () { var b = this; try { navigator.clipboard.writeText(o.smt2).then(function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = "Copy"; }, 1200); }); } catch (e) {} } }));
      card.appendChild(acts);
      el.appendChild(card);
    });
    if (fresh) { known = now; }
    /* which clauses and changes the library has no rule for */
    Array.prototype.forEach.call(cIn.querySelectorAll("[data-unc]"), function (r) { var u = r.getAttribute("data-unc"); r.classList.toggle("norule", (rules.uncovered || []).some(function (x) { return x.indexOf(u) === 0; })); });
  }

  /* result */
  function run() {
    if (running || unconfirmed()) return;
    running = true; drawResult();
    var snapshot = clone(request()), t0 = Date.now();
    Engine.call("run", snapshot).then(function (res) {
      running = false;
      if (!res.ok) { verdict = { error: res.error, offline: res.offline }; stale = false; drawResult(); return; }
      runNo++;
      verdict = { n: runNo, at: Date.now(), took: Date.now() - t0, res: res, inputs: snapshot, title: I.terms.project_name, engine: Engine.label(), post: reach(snapshot.action), source: slimSrc() };
      stale = false;
      var slim = clone(verdict); if (slim.res.verdict.certificate) slim.res.verdict.certificate.obligations.forEach(function (o) { delete o.smt2; });
      runs.unshift(slim); runs = runs.slice(0, 12); try { localStorage.setItem(RUNS_KEY, JSON.stringify(runs)); } catch (e) {}
      drawRules(false); drawResult();
      if (cols.getAttribute("data-tab") !== "result") { tabs.set(2); cols.setAttribute("data-tab", "result"); if (window.innerWidth <= 1100) window.scrollTo(0, 0); }
    });
  }
  var WORD = { PASS: "CERTIFIED", FAIL: "BLOCKED", UNKNOWN: "NEEDS A PERSON" };
  function headline(v) {
    var n = v.counterexamples.length;
    if (v.result === "PASS" && !v.obligations.length) return ["Nothing to prove", "These inputs gave the gate no rule to check, so its pass says nothing yet. Add terms and an action."];
    if (conditional(v)) return ["Every rule proved, if the change order is signed", "A conditional certificate was issued. It clears nothing to be posted."];
    if (v.result === "PASS") return ["Every rule proved", "A certificate was issued."];
    if (v.reason === "unsigned") return ["The change order is not signed", "Nothing can be posted under a change order the action itself proposes. Nothing was proved."];
    if (v.reason === "unconfirmed") return ["The terms are not confirmed", "A person has to confirm the contract terms before anything is proved against them."];
    if (v.reason === "malformed") return ["The action cannot be read", "It was rejected before any rule was tried."];
    if (v.result === "FAIL") return [n + " rule" + (n === 1 ? "" : "s") + " broken", "The gate found a case where the action breaks the contract."];
    if (v.reason === "uncovered") return ["No rule for part of this contract", "The gate does not guess: it sends the action to a person."];
    if (v.reason === "judgment") return ["A person has to decide", "The answer depends on a judgment the contract leaves to people."];
    return ["The solver could not decide", "The action goes to a person."];
  }
  function drawResult() {
    var el = cOut, st = Engine.state; el.textContent = "";
    el.appendChild($("div", { class: "colh" }, [$("span", { class: "eyebrow", text: "Result" }), pill]));
    var un = unconfirmed(), can = st.state !== "off" && !running && !un;
    if (un) el.appendChild($("div", { class: "banner hold" }, [$("b", { text: "The contract terms are not confirmed. " }), src.edited ? "A model read them from the contract text and they have been edited since. The gate proves an action against the terms it is given, so confirm them as they stand now." : "A model read them from the contract text. The gate proves an action against the terms it is given, so check them first.",
      $("div", { class: "addrow" }, [$("button", { type: "button", class: "btn sm primary", onclick: function () { openReader(); } }, ["Review and confirm"])])]));
    var btn = $("button", { type: "button", class: "btn primary wide runbtn", onclick: run }, running ? [$("span", { class: "spin" }), "Proving"] : [icon("play", 13), verdict && verdict.res && !stale ? "Run again" : "Run gate"]);
    btn.disabled = !can; runTop.disabled = !can; el.appendChild(btn);
    tabV.textContent = "";
    if (!verdict || verdict.error) {
      el.appendChild($("div", { class: "pout" }, verdict && verdict.error ? [$("div", { class: "ot", text: "No answer" }), $("div", { class: "os", text: verdict.error })] : [$("div", { class: "ot", text: "Not run yet" }), $("div", { class: "os", text: "Add or change inputs, watch the rules, then run the gate." })]));
    } else {
      var v = verdict.res.verdict, kind = KIND[v.result], h = headline(v), proved = v.obligations.filter(function (o) { return o.status === "proved"; }).length;
      var cond = conditional(v), cleared = v.result === "PASS" && !cond ? "cleared" : cond ? "not cleared: needs a signature" : "held back";
      tabV.appendChild(chip(stale ? "" : kind, stale ? "Out of date" : titleFor(v)));
      var box = $("div", { class: "pout " + kind + (stale ? " stale" : "") }, [$("div", { class: "oh" }, [glyph(kind, true), $("div", null, [$("div", { class: "ow", text: cond ? "CERTIFIED IF SIGNED" : WORD[v.result] }), $("div", { class: "ot", text: h[0] })])]), $("div", { class: "os", text: h[1] })]);
      el.appendChild(box);
      if (stale) el.appendChild($("div", { class: "banner hold" }, [$("b", { text: "The inputs have changed since this run. " }), "Run the gate again for an answer about what is on the left now."]));
      el.appendChild($("div", { class: "imp three" + (stale ? " stale" : "") }, [
        $("div", { class: kind }, [$("div", { class: "iv", text: v.obligations.length ? proved + " of " + v.obligations.length : "0" }), $("div", { class: "il", text: "rules proved" })]),
        $("div", null, [$("div", { class: "iv", text: money(verdict.post.billed) }), $("div", { class: "il", text: (verdict.post.later ? "billing in this plan, " : "billing, ") + cleared })]),
        $("div", null, [$("div", { class: "iv", text: money(verdict.post.recognised) }), $("div", { class: "il", text: (verdict.post.later ? "revenue in this plan, " : "revenue, ") + cleared })])]));
      var d = $("div", { class: "vd" + (stale ? " stale" : "") });
      v.counterexamples.forEach(function (c) { d.appendChild($("div", { class: "cx" }, [$("div", { class: "cxh" }, [$("span", { class: "eyebrow", text: c.invariant === "WF" ? "Problem" : "Counterexample" }), $("span", { class: "pill mono", text: c.obligation })]), $("p", { class: "cxt", text: c.text }), $("p", { class: "small", text: "Rule broken: " + c.statement })])); });
      var u = v.unknown || {};
      (u.unconfirmed || []).forEach(function (x) { d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: "Terms not confirmed" }), $("p", { class: "cxt", text: x })])); });
      (u.unsigned || []).forEach(function (x) { d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: "Change order not signed" }), $("p", { class: "cxt", text: x.text })])); });
      (u.uncovered || []).forEach(function (x) { d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: "No rule in the library" }), $("p", { class: "cxt", text: x })])); });
      (u.judgment || []).forEach(function (j) { d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: "Question for a person" }), $("p", { class: "cxt", text: j.question }), $("p", { class: "small", text: "Record the decision under Facts so far, then run again. Rules waiting on it: " + j.obligations.join(", ") })])); });
      (u.solver || []).forEach(function (x) { d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: "Undecided" }), $("p", { class: "cxt", text: x.obligation + ": " + x.why })])); });
      var cert = v.certificate;
      if (cert) {
        (cert.conditions || []).forEach(function (x) { d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: "Condition" }), $("p", { class: "cxt", text: x })])); });
        d.appendChild($("div", { class: "cx" }, [$("span", { class: "eyebrow", text: cond ? "Conditional certificate" : "Certificate" }), $("div", { class: "id", text: cert.certificate_id }), cert.terms ? $("p", { class: "small", text: "Terms: " + termsLine(cert.terms) + "." }) : null, $("p", { class: "small", text: "Prover: " + cert.prover.name + (cert.prover.version ? " " + cert.prover.version : "") + ". Rule library " + cert.library.version + " (" + cert.library.level + "), fingerprint " + cert.library.fingerprint.slice(0, 12) + "." })]));
        if (cert.assumptions.length) d.appendChild($("details", null, [$("summary", { text: "What the proof assumes" })].concat(cert.assumptions.map(function (a) { return $("p", { class: "small", text: a }); }))));
      }
      var hs = verdict.res.hashes;
      d.appendChild($("details", null, [$("summary", { text: "Hashes of the four inputs" }), $("div", { class: "hashes" }, [].concat.apply([], ["terms", "history", "ledger", "action"].map(function (k) { return [$("span", { text: k }), $("span", { text: hs[k] })]; })))]));
      el.appendChild(d);
      el.appendChild($("div", { class: "facts" }, [$("span", { class: "fact" }, [$("b", { text: String(v.stats.elapsed_ms) + " ms" }), " in the solver"]), $("span", { class: "fact", text: verdict.engine }), $("span", { class: "fact", text: "run " + verdict.n })]));
    }
    if (runs.length) {
      var list = $("div", { class: "runs" });
      runs.forEach(function (r) {
        var rv = r.res.verdict, t = new Date(r.at);
        list.appendChild($("button", { type: "button", class: "runrow" + (verdict && verdict.n === r.n && !stale ? " on" : ""), title: "Open this run: its inputs and its answer", onclick: function () { open(r); } },
          [$("span", { class: "rn", text: String(r.n) }), $("span", { style: "min-width:0;flex:1" }, [$("span", { class: "rtt", text: r.title || "Run" }), $("span", { class: "rts", text: (r.inputs.action.change_order ? "change order" : words(r.inputs.action.type)) + " · as of " + shortDate(r.inputs.action.as_of) + " · " + ("0" + t.getHours()).slice(-2) + ":" + ("0" + t.getMinutes()).slice(-2) })]), chip(KIND[rv.result], titleFor(rv))]));
      });
      el.appendChild($("div", { class: "colh runsh" }, [$("span", { class: "eyebrow", text: "Runs in this browser" }), $("button", { type: "button", class: "btn link", text: "Clear", onclick: function () { runs = []; try { localStorage.removeItem(RUNS_KEY); } catch (e) {} drawResult(); } })]));
      el.appendChild(list);
    }
  }

  /* loading a starting point or an earlier run */
  function show(inputs, label, run, closeAll, source) {
    start = { inputs: clone(inputs), label: label, run: run || null, closeAll: closeAll, source: source ? clone(source) : null };
    src = blankSrc(); if (source) { var given = clone(source); Object.keys(given).forEach(function (k) { src[k] = given[k]; }); }
    src.check = null; src.readText = src.reading ? src.text : null;
    I = clone(inputs); origin = label; edited = false; rules = null; known = null; verdict = run || null; stale = false; flashNote = "";
    cards = { terms: { closed: closeAll }, history: { closed: closeAll }, ledger: { closed: closeAll } };
    buildCards(); refreshHeads(); drawRules(false); drawResult(); preview(); recheck();
  }
  function restore() { if (start) show(start.inputs, start.label, start.run, start.closeAll, start.source); }
  function load(id) {
    var t = tpls.filter(function (x) { return x.id === id; })[0], shape = /^blank:/.test(id || "") ? id.slice(6) : null;
    if (!t && !SHAPES[shape]) { t = tpls[0]; shape = "fixed_price"; }
    level = "curated"; levelPick.set(1);
    var sample = t ? sampleById(t.sample) : null;       // the example's contract as text
    if (id === "read") show(blankInputs("fixed_price"), "Contract read from its text", null, false, null);
    else if (t) show({ terms: t.terms, history: t.history, ledger: t.ledger, action: t.action }, "Example: " + t.title.charAt(0).toLowerCase() + t.title.slice(1), null, true, sample ? { text: sample.text, sample: sample.id, linked: true } : null);
    else show(blankInputs(shape), "Empty " + SHAPES[shape].toLowerCase() + " contract", null, false);
    tabs.set(0); cols.setAttribute("data-tab", "inputs");
    if (id === "read") openReader();
  }
  function open(r) {
    level = r.inputs.level || "curated"; levelPick.set(["brief", "curated", "exact"].indexOf(level));
    show({ terms: r.inputs.terms, history: r.inputs.history, ledger: r.inputs.ledger, action: r.inputs.action }, "Run " + r.n, r, true, r.source || null);
  }
  Engine.on(function () { sayWhere(); if (I && !rules) drawRules(false); if (I) drawResult(); if (dlg) dlg.draw(); });
  load(tpls[0] ? tpls[0].id : "blank:fixed_price");
  return { el: p, load: load, open: function (sub) { if (sub) load(sub); } };
}
