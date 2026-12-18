"""When are two postings the same in substance?

Two month-end postings are equivalent when they bill the same hours and amounts for the same
timecards at the same rates, the same amounts for the same milestones, fees and true-ups, and
recognise the same revenue for the same things in the same months. How items are grouped into
events, the ids used, and the day of the month are ignored.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, Tuple


def canonical(post: Dict[str, Any]) -> Tuple[Dict[Any, Any], Dict[Any, int]]:
    billing: Dict[Any, Any] = {}
    event_month = {}
    for ev in (post or {}).get("billing_events", []) or []:
        event_month[ev.get("id")] = str(ev.get("date", ""))[:7]
        for it in ev.get("items", []) or []:
            cat = it.get("category")
            if cat == "Timecard":
                key = ("Timecard", it.get("timecard"), it.get("rate"))
            elif cat == "Milestone":
                key = ("Milestone", it.get("milestone"))
            else:
                key = (cat, it.get("component"), str(it.get("month") or it.get("quarter_end") or "")[:7])
            cur = billing.setdefault(key, [0, 0])
            cur[0] += int(it.get("hours_q") or 0)
            cur[1] += int(it.get("amount") or 0)
    rec: Dict[Any, int] = {}
    for ln in (post or {}).get("recognition", []) or []:
        s = ln.get("source") or {}
        t = s.get("type")
        if t == "milestone":
            key = (t, s.get("milestone"), ln.get("period"))
        elif t in ("retainer_fee", "true_up"):
            key = (t, str(s.get("month") or s.get("quarter_end") or "")[:7], ln.get("period"))
        elif t == "reversal":
            key = (t, s.get("reverses"), ln.get("period"))
        else:
            key = (t, ln.get("period"))
        rec[key] = rec.get(key, 0) + int(ln.get("amount") or 0)
    billing = {k: tuple(v) for k, v in billing.items() if v != [0, 0]}
    rec = {k: v for k, v in rec.items() if v}
    return billing, rec


def equivalent(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    return canonical(a) == canonical(b)


def totals(post: Dict[str, Any]) -> Tuple[int, int]:
    """(total billed, total recognised) in a posting."""
    billed = sum(int(i.get("amount") or 0) for e in (post or {}).get("billing_events", []) or [] for i in e.get("items", []) or [])
    rec = sum(int(l.get("amount") or 0) for l in (post or {}).get("recognition", []) or [])
    return billed, rec


def reid(post: Dict[str, Any], prefix: str) -> Dict[str, Any]:
    """A copy with fresh ids, keeping references between lines and events intact."""
    out = copy.deepcopy(post)
    ev_map, line_map = {}, {}
    for n, ev in enumerate(out.get("billing_events", []) or [], 1):
        ev_map[ev.get("id")] = "%s-BE-%d" % (prefix, n)
        ev["id"] = ev_map[ev.get("id")] if ev.get("id") in ev_map else "%s-BE-%d" % (prefix, n)
        for k, it in enumerate(ev.get("items", []) or [], 1):
            it["id"] = "%s/%d" % (ev["id"], k)
    for n, ln in enumerate(out.get("recognition", []) or [], 1):
        line_map[ln.get("id")] = "%s-RT-%d" % (prefix, n)
        ln["id"] = "%s-RT-%d" % (prefix, n)
    for ln in out.get("recognition", []) or []:
        s = ln.get("source") or {}
        if s.get("billing_event") in ev_map:
            s["billing_event"] = ev_map[s["billing_event"]]
        if s.get("reverses") in line_map:
            s["reverses"] = line_map[s["reverses"]]
    return out
