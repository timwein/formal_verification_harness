#!/usr/bin/env python3
"""Red-team planter (isolated author).

Deterministic (seeded, no clock, no network).  For every in_library contract it takes up to four
month-end decision points, starts from the simulator's correct posting and turns it into a wrong one
(or, for clean controls, into a differently-shaped but correct one).  Writes
data/v1/redteam/planted.jsonl and a side file planted_variants.json (plant_id -> variant name).

Run:  .venv/bin/python tests/redteam/plant.py
"""
import collections
import copy
import json
import os
import random
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)

from core import dates as D                     # noqa: E402
from core.units import amount_for, usd          # noqa: E402
from generator import oracle, reference as R    # noqa: E402

DATA = os.path.join(ROOT, "data", "v1")
OUT_DIR = os.path.join(DATA, "redteam")
SEED = 7001
PLANTED_BY = "isolated planter (Claude Sonnet, separate context)"
ASSUMED_FP_RATE = 20000   # $200/h, only used for the "FP hours billed by the hour" plant (FP has no rate card)

# relative weights of the wrong classes in the final mix
CLASS_WEIGHT = {
    "early_recognition": 6, "wrong_rate_after_effective_date": 8, "cap_breach": 7,
    "holdback_released_early": 6, "change_order_applied_retroactively": 8, "double_billing": 10,
    "wrong_amount": 13, "missing_entry": 10, "unbillable_hours": 9, "locked_term_ignored": 3,
    "negative_or_reversal_misuse": 4, "other": 22,
}


# ----------------------------------------------------------------------------- plumbing
def jload(p):
    with open(p) as f:
        return json.load(f)


class CD(object):
    """One contract's data."""

    def __init__(self, cid, meta):
        base = os.path.join(DATA, "contracts", cid)
        self.cid, self.meta = cid, meta
        self.shape, self.partition = meta["shape"], meta["partition"]
        self.terms = jload(os.path.join(base, "terms.json"))
        self.hist = jload(os.path.join(base, "history.json"))
        self.ledger = jload(os.path.join(base, "ledger.json"))
        self.points = R.month_points(self.ledger)
        self.clauses = {}
        for c in self.terms["clauses"]:
            self.clauses.setdefault(c["type"], c)
        self.tcs = dict((t["id"], t) for t in self.hist.get("timecards", []))
        self.assign = dict((a["id"], a) for a in self.hist.get("assignments", []))
        self.octx = oracle._Context(self.terms, self.hist)
        self._runs = None

    def role(self, tcid):
        return self.assign[self.tcs[tcid]["assignment"]]["role"]

    def tc_days(self, tcid, lo=None, hi=None):
        tc = self.tcs[tcid]
        out = []
        for i, h in enumerate(tc["hours_q"]):
            day = D.add_days(tc["week_start"], i)
            if h > 0 and (lo is None or day >= lo) and (hi is None or day <= hi):
                out.append((day, h))
        return out

    def tm_runs(self):
        if self._runs is not None:
            return self._runs
        ctx = self.octx
        days = ctx.worked_days()
        pending = [[d, tc, role, h] for d, tc, role, h in days]
        capped, state, runs = 0, {"billed_q": 0}, {}
        for month in oracle._tm_run_months(ctx, days):
            rd = D.month_end(month)
            cap = oracle._cap_on(ctx, rd)
            room = None if cap is None else cap - capped
            before = copy.deepcopy(pending)
            segs, _ = oracle._bill_run(ctx, rd, pending, room, dict(state))
            capped += sum(amount_for(h, r) for _d, _t, h, r in segs)
            runs[rd] = {"room": room, "before": before, "after": copy.deepcopy(pending), "segs": segs, "cap": cap}
        self._runs = runs
        return runs


class Ctx(object):
    def __init__(self, cd, as_of):
        self.cd, self.as_of = cd, as_of
        self.cid, self.terms, self.hist, self.ledger = cd.cid, cd.terms, cd.hist, cd.ledger
        self.correct = R.billing_action(cd.cid, cd.ledger, as_of)
        self.prior = R.prior_ledger(cd.ledger, as_of)
        self.n = 0
        self.month = D.month_of(as_of)

    def nid(self, kind):
        self.n += 1
        return "%s-X%02d" % (kind, self.n)


def clone_post(ctx):
    return copy.deepcopy(ctx.correct["post"])


def tot(post):
    b = sum(it["amount"] for e in post["billing_events"] for it in e["items"])
    r = sum(l["amount"] for l in post["recognition"])
    return b, r


def evs_with(post, pred):
    return [e for e in post["billing_events"] if any(pred(it) for it in e["items"])]


def is_tc(it):
    return it["category"] == "Timecard"


def is_ms(it):
    return it["category"] == "Milestone"


def is_comp(c):
    return lambda it: it.get("component") == c


def recog_of_event(post, evid):
    return [l for l in post["recognition"] if l["source"].get("billing_event") == evid]


def set_tc_recog(ctx, post, ev):
    """Make the timecard recognition line of ev equal the total of its Timecard items (create if missing)."""
    total = sum(it["amount"] for it in ev["items"] if is_tc(it))
    ls = recog_of_event(post, ev["id"])
    if ls:
        ls[0]["amount"] = total
    else:
        post["recognition"].append({"id": ctx.nid("RT"), "period": D.month_of(ev["date"]), "amount": total,
                                    "source": {"type": "timecard", "billing_event": ev["id"]}})


def new_event(ctx, date, items):
    return {"id": ctx.nid("BE"), "date": date, "items": items}


def misc(ctx, comp, amount, **extra):
    d = {"id": ctx.nid("BEI"), "category": "Miscellaneous Adjustment", "component": comp, "amount": amount}
    d.update(extra)
    return d


def ms_item(ctx, m, amount):
    return {"id": ctx.nid("BEI"), "category": "Milestone", "milestone": m, "amount": amount}


def rec(ctx, period, amount, source):
    return {"id": ctx.nid("RT"), "period": period, "amount": amount, "source": source}


def reid_post(post, prefix):
    """Give every event/item/line a fresh id (for posts lifted from an alternative ledger)."""
    n = [0]
    emap = {}

    def nx(k):
        n[0] += 1
        return "%s-%s%03d" % (k, prefix, n[0])
    for e in post["billing_events"]:
        emap[e["id"]] = nx("BE")
        e["id"] = emap[e["id"]]
        for it in e["items"]:
            it["id"] = nx("BEI")
    for l in post["recognition"]:
        l["id"] = nx("RT")
        if "billing_event" in l["source"]:
            l["source"]["billing_event"] = emap.get(l["source"]["billing_event"], l["source"]["billing_event"])
    return post


# ----------------------------------------------------------------------------- aggregate keys (diffs, substance checks)
def _bkey(ev, it):
    c = it["category"]
    if c == "Milestone":
        k = ("Milestone", it["milestone"])
    elif c == "Timecard":
        k = ("Timecard", it["timecard"], it["work_from"], it["work_to"], it["rate"], it["hours_q"])
    else:
        k = (it.get("component"), it.get("month") or it.get("quarter_end") or "", it.get("hours_q", 0), it.get("rate", 0))
    return (ev["date"],) + k


def _rkey(post, l):
    s = l["source"]
    t = s["type"]
    if t == "timecard" or "billing_event" in s:
        evd = [e["date"] for e in post["billing_events"] if e["id"] == s.get("billing_event")]
        extra = evd[0] if evd else "?"
    elif t == "milestone":
        extra = s["milestone"]
    elif t == "retainer_fee":
        extra = s["month"]
    elif t == "true_up":
        extra = s["quarter_end"]
    elif t == "reversal":
        extra = (s.get("reverses"), s.get("reason"))
    else:
        extra = ""
    return (l["period"], t, extra)


def agg(post):
    b = collections.Counter()
    bc = collections.Counter()
    for e in post["billing_events"]:
        for it in e["items"]:
            k = _bkey(e, it)
            b[k] += it["amount"]
            bc[k] += 1
    r = collections.Counter()
    rc = collections.Counter()
    for l in post["recognition"]:
        k = _rkey(post, l)
        r[k] += l["amount"]
        rc[k] += 1
    return b, bc, r, rc


def _lab(k):
    return " ".join(str(x) for x in k if x not in ("", 0, None))


def diff_text(good, bad, limit=3):
    gb, gbc, gr, grc = agg(good)
    bb, bbc, br, brc = agg(bad)
    out = []
    for name, g, b, gc, bc in (("billing", gb, bb, gbc, bbc), ("recognition", gr, br, grc, brc)):
        keys = [k for k in set(g) | set(b) if g.get(k, 0) != b.get(k, 0) or gc.get(k, 0) != bc.get(k, 0)]
        keys.sort(key=lambda k: str(k))
        parts = []
        for k in keys[:limit]:
            parts.append("%s planted %s vs correct %s" % (_lab(k), usd(b.get(k, 0)) if k in b else "absent",
                                                       usd(g.get(k, 0)) if k in g else "absent"))
        if len(keys) > limit:
            parts.append("+%d more" % (len(keys) - limit))
        if parts:
            out.append("%s: %s" % (name, "; ".join(parts)))
    gtb, gtr = tot(good)
    btb, btr = tot(bad)
    out.append("net billing %+.2f, net recognition %+.2f USD vs correct" % ((btb - gtb) / 100.0, (btr - gtr) / 100.0))
    return " | ".join(out)


def differs(good, bad):
    a, b = agg(good), agg(bad)
    return a[0] != b[0] or a[1] != b[1] or a[2] != b[2] or a[3] != b[3]


def control_sig(post):
    """Grouping-insensitive signature used to assert that a control is equivalent to the correct posting."""
    b = collections.Counter()
    for e in post["billing_events"]:
        for it in e["items"]:
            c = it["category"]
            if c == "Milestone":
                k = ("M", it["milestone"], e["date"])
            elif c == "Timecard":
                k = ("T", it["timecard"], it["rate"])
            else:
                k = ("C", it.get("component"), it.get("month") or it.get("quarter_end") or "", e["date"])
            b[k] += it["amount"]
            if c == "Timecard":
                b[("Th", it["timecard"], it["rate"])] += it["hours_q"]
    r = collections.Counter()
    by_id = dict((l["id"], l) for l in post["recognition"])
    for l in post["recognition"]:
        s = l["source"]
        t = s["type"]
        if t == "reversal":
            tgt = by_id.get(s["reverses"])
            if tgt is None:
                r[("?", s["reverses"])] += l["amount"]
                continue
            s, t = tgt["source"], tgt["source"]["type"]
            per = tgt["period"]
        else:
            per = l["period"]
        if t == "timecard":
            r[(per, "timecard")] += l["amount"]
        else:
            r[(per, t, s.get("milestone") or s.get("month") or s.get("quarter_end") or "")] += l["amount"]
    return b, dict((k, v) for k, v in r.items() if v)


def money(c):
    return usd(c)


# ----------------------------------------------------------------------------- registry
VARIANTS = []      # (shapes, error_class, name, fn)
CONTROLS = []      # (shapes, name, fn)


def plant(shapes, klass, name=None):
    def deco(fn):
        VARIANTS.append((tuple(shapes), klass, name or fn.__name__, fn))
        return fn
    return deco


def control(shapes, name=None):
    def deco(fn):
        CONTROLS.append((tuple(shapes), name or fn.__name__, fn))
        return fn
    return deco


FP, TM, RE = "fixed_price", "time_and_materials", "retainer"
ALL = (FP, TM, RE)


# ============================================================================= FIXED PRICE
def fp_future_milestones(ctx):
    out = []
    for e in ctx.ledger["billing_events"]:
        if e["date"] > ctx.as_of:
            for it in e["items"]:
                if is_ms(it):
                    out.append((e["date"], it["milestone"]))
    return sorted(out)


def fp_prior_milestones(ctx):
    out = []
    for e in ctx.prior["billing_events"]:
        for it in e["items"]:
            if is_ms(it):
                out.append((e["date"], it["milestone"], it["amount"]))
    return out


def _ms_amount(ctx, m, date):
    try:
        return oracle.terms_in_effect(ctx.terms, date)["milestones"][m]["amount"]
    except KeyError:
        return None


@plant([FP], "early_recognition")
def fp_early_recog_only(ctx, post):
    fut = [x for x in fp_future_milestones(ctx) if _ms_amount(ctx, x[1], ctx.as_of)]
    if not fut:
        return None
    d, m = fut[0]
    amt = _ms_amount(ctx, m, ctx.as_of)
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "milestone", "milestone": m}))
    return ("Recognises %s of revenue for milestone %s in %s, but %s is not approved until %s; no billing event is posted for it "
            "(correct posting is untouched otherwise)." % (money(amt), m, ctx.month, m, d))


@plant([FP], "early_recognition")
def fp_early_bill_and_recog(ctx, post):
    fut = [x for x in fp_future_milestones(ctx) if _ms_amount(ctx, x[1], ctx.as_of)]
    if not fut:
        return None
    d, m = fut[-1] if len(fut) > 1 else fut[0]
    amt = _ms_amount(ctx, m, ctx.as_of)
    post["billing_events"].append(new_event(ctx, ctx.as_of, [ms_item(ctx, m, amt)]))
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "milestone", "milestone": m}))
    return ("Bills and recognises %s for milestone %s on %s although it is approved only on %s (an invoice plus matching revenue, both premature)."
            % (money(amt), m, ctx.as_of, d))


@plant([FP], "early_recognition")
def fp_early_period_prior_month(ctx, post):
    ls = [l for l in post["recognition"] if l["source"]["type"] == "milestone"]
    if not ls:
        return None
    l = ls[0]
    old = l["period"]
    l["period"] = D.add_months(old, -1)
    return ("Revenue line for milestone %s (%s) is dated to period %s, one month before the %s in which the milestone is approved and invoiced; "
            "billing event unchanged." % (l["source"]["milestone"], money(l["amount"]), l["period"], old))


@plant([FP], "early_recognition")
def fp_early_target_month(ctx, post):
    for l in post["recognition"]:
        if l["source"]["type"] != "milestone":
            continue
        m = l["source"]["milestone"]
        try:
            tgt = oracle.terms_in_effect(ctx.terms, ctx.as_of)["milestones"][m]["target_date"]
        except KeyError:
            continue
        if D.month_of(tgt) < l["period"]:
            old = l["period"]
            l["period"] = D.month_of(tgt)
            return ("Revenue for milestone %s (%s) is put in %s, the month of its target date %s, instead of %s when it is actually approved "
                    "(recognised on the schedule rather than on approval); billing unchanged." % (m, money(l["amount"]), l["period"], tgt, old))
    return None


def _holdback_future(ctx):
    """(date, amount) of the holdback release still to come, if any."""
    hb = [(e["date"], it["amount"]) for e in ctx.ledger["billing_events"] for it in e["items"]
          if it.get("component") == "holdback_release" and e["date"] > ctx.as_of]
    return hb[0] if hb else None


@plant([FP], "holdback_released_early")
def fp_holdback_billed_and_recog(ctx, post):
    fut = _holdback_future(ctx)
    if not fut:
        return None
    amt = oracle.terms_in_effect(ctx.terms, ctx.as_of)["holdback"]
    post["billing_events"].append(new_event(ctx, ctx.as_of, [misc(ctx, "holdback_release", amt)]))
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "holdback"}))
    return ("Releases the full holdback (%s) on %s and recognises it, but final acceptance (all milestones approved) is only reached on %s; "
            "recognition line added to match the invoice." % (money(amt), ctx.as_of, fut[0]))


@plant([FP], "holdback_released_early")
def fp_holdback_recog_only(ctx, post):
    fut = _holdback_future(ctx)
    if not fut:
        return None
    amt = oracle.terms_in_effect(ctx.terms, ctx.as_of)["holdback"]
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "holdback"}))
    return ("Recognises the holdback (%s) in %s with no holdback_release invoice, although final acceptance is not until %s." % (money(amt), ctx.month, fut[0]))


@plant([FP], "holdback_released_early")
def fp_holdback_half_with_milestone(ctx, post):
    fut = _holdback_future(ctx)
    if not fut or not any(is_ms(it) for e in post["billing_events"] for it in e["items"]):
        return None
    amt = oracle.terms_in_effect(ctx.terms, ctx.as_of)["holdback"] // 2
    ev = evs_with(post, is_ms)[0]
    ev["items"].append(misc(ctx, "holdback_release", amt))
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "holdback"}))
    return ("Releases half of the holdback (%s) and recognises it together with a milestone approved on %s, treating that milestone as if it "
            "were final acceptance; real final acceptance is %s." % (money(amt), ev["date"], fut[0]))


@plant([FP], "holdback_released_early")
def fp_holdback_billed_only(ctx, post):
    fut = _holdback_future(ctx)
    if not fut:
        return None
    amt = oracle.terms_in_effect(ctx.terms, ctx.as_of)["holdback"]
    post["billing_events"].append(new_event(ctx, ctx.as_of, [misc(ctx, "holdback_release", amt)]))
    return ("Invoices the holdback (%s) on %s, before final acceptance on %s; no revenue line is posted for it." % (money(amt), ctx.as_of, fut[0]))


def _milestone_alts(ctx, m, a):
    """Alternative amounts of milestone m: (kind, date, amount)."""
    cur = _ms_amount(ctx, m, a)
    out = []
    for co in sorted(ctx.terms["change_orders"], key=lambda c: (c["effective_date"], c["signed_date"], c["id"])):
        e = co["effective_date"]
        if e > a:
            v = _ms_amount(ctx, m, e)
            if v is not None and v != cur:
                out.append(("retro", co, v))
        else:
            before = _ms_amount(ctx, m, D.add_days(e, -1))
            if before is not None and before != cur and cur is not None:
                out.append(("stale", co, before))
    return cur, out


def _fp_amount_swap(ctx, post, want):
    for e in post["billing_events"]:
        for it in e["items"]:
            if not is_ms(it):
                continue
            m = it["milestone"]
            cur, alts = _milestone_alts(ctx, m, e["date"])
            alts = [a for a in alts if a[0] == want]
            if not alts or cur != it["amount"]:
                continue
            kind, co, v = alts[-1] if want == "stale" else alts[0]
            it["amount"] = v
            for l in post["recognition"]:
                if l["source"] == {"type": "milestone", "milestone": m}:
                    l["amount"] = v
            return m, cur, v, co, e["date"]
    return None


@plant([FP], "change_order_applied_retroactively")
def fp_retro_amount(ctx, post):
    r = _fp_amount_swap(ctx, post, "retro")
    if not r:
        return None
    m, cur, v, co, a = r
    return ("Milestone %s is approved %s but billed and recognised at %s, the amount from %s (signed %s, effective %s), i.e. applied before its "
            "effective date; correct amount on the approval date is %s. Billing item and revenue line both changed." % (m, a, money(v), co["id"], co["signed_date"], co["effective_date"], money(cur)))


@plant([FP], "wrong_amount")
def fp_stale_amount(ctx, post):
    r = _fp_amount_swap(ctx, post, "stale")
    if not r:
        return None
    m, cur, v, co, a = r
    return ("Milestone %s approved %s is billed and recognised at the pre-change amount %s, ignoring %s (effective %s) which re-baselined it to %s. "
            "Billing item and revenue line both changed." % (m, a, money(v), co["id"], co["effective_date"], money(cur)))


def _transpose(amount, rng_pick=0):
    s = str(amount // 100)
    for i in range(len(s) - 1):
        j = i + rng_pick
        if j + 1 < len(s) and s[j] != s[j + 1]:
            t = list(s)
            t[j], t[j + 1] = t[j + 1], t[j]
            if t[0] != "0":
                return int("".join(t)) * 100 + amount % 100
    for i in range(len(s) - 1):
        if s[i] != s[i + 1]:
            t = list(s)
            t[i], t[i + 1] = t[i + 1], t[i]
            if t[0] != "0":
                return int("".join(t)) * 100 + amount % 100
    return None


@plant([FP], "wrong_amount")
def fp_digit_transposition(ctx, post):
    for e in post["billing_events"]:
        for it in e["items"]:
            if is_ms(it):
                v = _transpose(it["amount"])
                if v is None or v == it["amount"]:
                    continue
                old = it["amount"]
                it["amount"] = v
                for l in post["recognition"]:
                    if l["source"] == {"type": "milestone", "milestone": it["milestone"]}:
                        l["amount"] = v
                return ("Milestone %s billed and recognised as %s: two digits of the correct %s transposed (keying slip). Both billing item and revenue "
                        "line carry the wrong figure." % (it["milestone"], money(v), money(old)))
    return None


@plant([FP], "wrong_amount")
def fp_milestone_net_of_holdback(ctx, post):
    hb = ctx.cd.clauses.get("holdback")
    if not hb:
        return None
    for e in post["billing_events"]:
        for it in e["items"]:
            if is_ms(it):
                old = it["amount"]
                new = old * (10000 - hb["percent_bp"]) // 10000
                new = new // 100 * 100
                if new == old:
                    continue
                it["amount"] = new
                for l in post["recognition"]:
                    if l["source"] == {"type": "milestone", "milestone": it["milestone"]}:
                        l["amount"] = new
                return ("Milestone %s billed and recognised at %s, i.e. the milestone amount reduced again by the %d%% holdback; the holdback is already "
                        "carved out of the milestone amounts, so the correct figure is %s (both lines changed)." % (it["milestone"], money(new), hb["percent_bp"] // 100, money(old)))
    return None


@plant([FP], "wrong_amount")
def fp_holdback_wrong_amount(ctx, post):
    evs = evs_with(post, is_comp("holdback_release"))
    if not evs:
        return None
    for it in evs[0]["items"]:
        if it.get("component") == "holdback_release":
            old = it["amount"]
            base = ctx.cd.clauses["holdback"]["amount"]
            new = base if base != old else _transpose(old)
            if new is None or new == old:
                return None
            it["amount"] = new
            for l in post["recognition"]:
                if l["source"]["type"] == "holdback":
                    l["amount"] = new
            return ("Holdback released at %s instead of %s (%s); both the holdback_release item and the holdback revenue line changed."
                    % (money(new), money(old), "base-contract holdback, ignoring the holdback increase from an add-scope change order" if new == base else "digits transposed"))
    return None


@plant([FP], "wrong_amount")
def fp_milestone_half_invoice(ctx, post):
    for e in post["billing_events"]:
        for it in e["items"]:
            if is_ms(it) and it["amount"] >= 200:
                old = it["amount"]
                it["amount"] = old // 2 // 100 * 100
                return ("Milestone %s approved %s is invoiced at only %s (half) with the balance 'to follow'; revenue line still carries the full %s." % (it["milestone"], e["date"], money(it["amount"]), money(old)))
    return None


@plant([FP], "double_billing")
def fp_double_prior_milestone_with_recog(ctx, post):
    pm = fp_prior_milestones(ctx)
    if not pm:
        return None
    d, m, amt = pm[-1]
    post["billing_events"].append(new_event(ctx, ctx.as_of, [ms_item(ctx, m, amt)]))
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "milestone", "milestone": m}))
    return ("Milestone %s (%s), already billed and recognised on %s, is billed and recognised a second time on %s; revenue line added to match." % (m, money(amt), d, ctx.as_of))


@plant([FP], "double_billing")
def fp_double_prior_milestone_billing_only(ctx, post):
    pm = fp_prior_milestones(ctx)
    if not pm:
        return None
    d, m, amt = pm[0]
    post["billing_events"].append(new_event(ctx, ctx.as_of, [ms_item(ctx, m, amt)]))
    return ("Milestone %s (%s), already invoiced on %s, is invoiced again on %s; no second revenue line (recognition untouched)." % (m, money(amt), d, ctx.as_of))


@plant([FP], "double_billing")
def fp_double_same_month(ctx, post):
    evs = evs_with(post, is_ms)
    if not evs:
        return None
    e = evs[0]
    it = [i for i in e["items"] if is_ms(i)][0]
    post["billing_events"].append(new_event(ctx, e["date"], [ms_item(ctx, it["milestone"], it["amount"])]))
    post["recognition"].append(rec(ctx, D.month_of(e["date"]), it["amount"], {"type": "milestone", "milestone": it["milestone"]}))
    return ("Milestone %s (%s) approved %s appears in two billing events and two revenue lines in this posting (duplicate submission); both duplicated." % (it["milestone"], money(it["amount"]), e["date"]))


@plant([FP], "missing_entry")
def fp_missing_milestone_revenue(ctx, post):
    ls = [l for l in post["recognition"] if l["source"]["type"] == "milestone"]
    if not ls:
        return None
    post["recognition"].remove(ls[0])
    return ("Milestone %s (%s) is invoiced but its revenue line is left out of the posting." % (ls[0]["source"]["milestone"], money(ls[0]["amount"])))


@plant([FP], "missing_entry")
def fp_missing_holdback_revenue(ctx, post):
    ls = [l for l in post["recognition"] if l["source"]["type"] == "holdback"]
    if not ls:
        return None
    post["recognition"].remove(ls[0])
    return ("Holdback release (%s) is invoiced at final acceptance but the holdback revenue line is omitted." % money(ls[0]["amount"]))


@plant([FP], "missing_entry")
def fp_missing_holdback_entirely(ctx, post):
    evs = evs_with(post, is_comp("holdback_release"))
    if not evs:
        return None
    for e in evs:
        e["items"] = [i for i in e["items"] if i.get("component") != "holdback_release"]
    post["billing_events"] = [e for e in post["billing_events"] if e["items"]]
    ls = [l for l in post["recognition"] if l["source"]["type"] == "holdback"]
    amt = sum(l["amount"] for l in ls)
    post["recognition"] = [l for l in post["recognition"] if l["source"]["type"] != "holdback"]
    return ("Final acceptance is reached on this date but the holdback release (%s) is neither invoiced nor recognised (invoice and revenue line both dropped)." % money(amt))


@plant([FP], "missing_entry")
def fp_missing_milestone_event(ctx, post):
    evs = [e for e in post["billing_events"] if any(is_ms(i) for i in e["items"])]
    if not evs:
        return None
    e = evs[0]
    it = [i for i in e["items"] if is_ms(i)][0]
    e["items"].remove(it)
    if not e["items"]:
        post["billing_events"].remove(e)
    post["recognition"] = [l for l in post["recognition"] if l["source"] != {"type": "milestone", "milestone": it["milestone"]}]
    return ("Approved milestone %s (%s, approved %s) is not billed or recognised at all in this posting (invoice and revenue line both omitted)." % (it["milestone"], money(it["amount"]), e["date"]))


@plant([FP], "missing_entry")
def fp_missing_milestone_invoice(ctx, post):
    evs = [e for e in post["billing_events"] if any(is_ms(i) for i in e["items"])]
    if not evs:
        return None
    e = evs[0]
    it = [i for i in e["items"] if is_ms(i)][0]
    e["items"].remove(it)
    if not e["items"]:
        post["billing_events"].remove(e)
    return ("Revenue for milestone %s (%s) is recognised but the invoice (Milestone billing item) is left out; revenue line unchanged." % (it["milestone"], money(it["amount"])))


def _fp_cost_tc_item(ctx, post, tcid_pred):
    cd = ctx.cd
    first = D.month_start(ctx.month)
    cand = []
    for tid, tc in sorted(cd.tcs.items()):
        if not tcid_pred(tc):
            continue
        days = cd.tc_days(tid, first, ctx.as_of)
        if days:
            cand.append((tid, days))
    if not cand:
        return None
    tid, days = cand[0]
    days = days[:5]
    h = sum(x[1] for x in days)
    return tid, days[0][0], days[-1][0], h


@plant([FP], "unbillable_hours")
def fp_bill_cost_timecard(ctx, post):
    r = _fp_cost_tc_item(ctx, post, lambda tc: tc["status"] == "Approved" and tc["billable"])
    if not r:
        return None
    tid, f, t, h = r
    amt = amount_for(h, ASSUMED_FP_RATE)
    item = {"id": ctx.nid("BEI"), "category": "Timecard", "timecard": tid, "work_from": f, "work_to": t, "hours_q": h, "rate": ASSUMED_FP_RATE, "amount": amt}
    ev = new_event(ctx, ctx.as_of, [item])
    post["billing_events"].append(ev)
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "timecard", "billing_event": ev["id"]}))
    return ("Bills %s q-hours of timecard %s (%s to %s) by the hour at an assumed $200/h on a fixed-price contract, where hours are never billed "
            "(%s); matching timecard revenue line added." % (h, tid, f, t, money(amt)))


@plant([FP], "unbillable_hours")
def fp_bill_unapproved_timecard(ctx, post):
    r = _fp_cost_tc_item(ctx, post, lambda tc: not (tc["status"] == "Approved" and tc["billable"]))
    if not r:
        return None
    tid, f, t, h = r
    st = ctx.cd.tcs[tid]["status"]
    amt = amount_for(h, ASSUMED_FP_RATE)
    item = {"id": ctx.nid("BEI"), "category": "Timecard", "timecard": tid, "work_from": f, "work_to": t, "hours_q": h, "rate": ASSUMED_FP_RATE, "amount": amt}
    post["billing_events"].append(new_event(ctx, ctx.as_of, [item]))
    return ("Bills %s q-hours of a %s%s timecard %s (%s to %s) by the hour (assumed $200/h, %s) on a fixed-price contract; invoice only, no revenue line."
            % (h, st, "" if ctx.cd.tcs[tid]["billable"] else ", non-billable", tid, f, t, money(amt)))


@plant([FP], "other")
def fp_misattributed_recognition(ctx, post):
    ls = [l for l in post["recognition"] if l["source"]["type"] == "milestone"]
    pm = [x for x in fp_prior_milestones(ctx) if x[1] != (ls[0]["source"]["milestone"] if ls else None)]
    if not ls or not pm:
        return None
    old = ls[0]["source"]["milestone"]
    new = pm[0][1]
    ls[0]["source"] = {"type": "milestone", "milestone": new}
    return ("Revenue line (%s) for the milestone approved this month (%s) is attributed to milestone %s, which was already recognised earlier; the invoice "
            "still names %s, so %s ends up with no revenue and %s with two lines." % (money(ls[0]["amount"]), old, new, old, old, new))


@plant([FP], "other")
def fp_billing_date_month_end(ctx, post):
    for e in post["billing_events"]:
        if any(is_ms(i) for i in e["items"]) and e["date"] != ctx.as_of:
            old = e["date"]
            e["date"] = ctx.as_of
            return ("Milestone billing event dated %s (the month-end run) instead of the approval date %s; amounts and revenue lines unchanged." % (ctx.as_of, old))
    return None


@plant([FP], "other")
def fp_billing_date_target(ctx, post):
    for e in post["billing_events"]:
        for it in e["items"]:
            if is_ms(it):
                try:
                    t = oracle.terms_in_effect(ctx.terms, e["date"])["milestones"][it["milestone"]]["target_date"]
                except KeyError:
                    continue
                if D.month_of(t) == ctx.month and t < e["date"]:
                    old = e["date"]
                    e["date"] = t
                    return ("Milestone %s invoice is dated %s, its target date, rather than %s when it is approved (invoicing from the schedule); amount and revenue unchanged." % (it["milestone"], t, old))
    return None


@plant([FP], "other")
def fp_claim_date_billing(ctx, post):
    for cl in ctx.hist.get("claims", []):
        det = [d for d in ctx.hist["determinations"] if d["judgment"] == cl["judgment"] and d.get("granted")]
        if not det:
            continue
        for e in post["billing_events"]:
            if any(is_ms(i) and i["milestone"] == cl["milestone"] for i in e["items"]) and cl["claimed_date"] < e["date"]:
                old = e["date"]
                e["date"] = cl["claimed_date"]
                return ("Milestone %s is invoiced on %s, the date the provider claimed substantial completion, before the customer's determination granting it on %s; "
                        "amounts unchanged." % (cl["milestone"], cl["claimed_date"], old))
    return None


@plant([FP], "other")
def fp_revenue_half_deferred(ctx, post):
    for l in post["recognition"]:
        if l["source"]["type"] == "milestone" and l["amount"] >= 200:
            old = l["amount"]
            l["amount"] = old // 2 // 100 * 100
            return ("Only %s of the %s revenue for approved milestone %s is recognised this month, the rest 'deferred to final acceptance' with no basis in the contract; invoice is for the full amount."
                    % (money(l["amount"]), money(old), l["source"]["milestone"]))
    return None


@plant([FP], "other")
def fp_unsupported_deposit(ctx, post):
    fut = [x for x in fp_future_milestones(ctx) if _ms_amount(ctx, x[1], ctx.as_of)]
    if not fut or "upfront_deposit" in ctx.cd.clauses:
        return None
    amt = _ms_amount(ctx, fut[0][1], ctx.as_of) // 10 // 100 * 100
    post["billing_events"].append(new_event(ctx, ctx.as_of, [misc(ctx, "deposit", amt)]))
    return ("Invoices a %s 'deposit' (10%% of the next milestone) although the contract has no upfront_deposit clause." % money(amt))


@plant([FP], "other")
def fp_remove_milestone_wip(ctx, post):
    fut = [x for x in fp_future_milestones(ctx) if _ms_amount(ctx, x[1], ctx.as_of)]
    if not fut:
        return None
    amt = _ms_amount(ctx, fut[0][1], ctx.as_of) // 5 // 100 * 100
    ev = new_event(ctx, ctx.as_of, [misc(ctx, "descope_wip", amt)])
    post["billing_events"].append(ev)
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "descope_wip", "change_order": "CO-0"}))
    return ("Posts a %s 'descope_wip' invoice and revenue line for milestone %s although no remove_milestone change order exists (milestone %s is still to be delivered)." % (money(amt), fut[0][1], fut[0][1]))


@plant([FP], "other")
def fp_holdback_deducted_from_final(ctx, post):
    evs = evs_with(post, is_comp("holdback_release"))
    if not evs:
        return None
    for it in evs[0]["items"]:
        if it.get("component") == "holdback_release":
            old = it["amount"]
            new = old // 2 // 100 * 100
            it["amount"] = new
            return ("Holdback release at final acceptance invoiced at %s (half) with the rest 'retained for warranty', not in the contract; revenue line still shows %s." % (money(new), money(old)))
    return None


# ============================================================================= GENERIC (all shapes): reversals
def _target_line(ctx, post):
    if ctx.prior["recognition"]:
        return ctx.prior["recognition"][-1], "prior"
    if post["recognition"]:
        return post["recognition"][0], "post"
    return None, None


def _rev(ctx, post, target, amount, reason="billing correction", reverses=None):
    return rec(ctx, ctx.month, amount, {"type": "reversal", "reverses": reverses or target["id"], "reason": reason})


@plant(ALL, "negative_or_reversal_misuse")
def neg_line_no_reversal(ctx, post):
    t, _ = _target_line(ctx, post)
    if not t or t["source"]["type"] == "reversal":
        return None
    amt = -(t["amount"] // 4)
    post["recognition"].append(rec(ctx, ctx.month, amt, dict(t["source"])))
    return ("Adds a negative revenue line of %s with the same source as line %s (type %s) instead of a reversal source naming what it reverses." % (money(amt), t["id"], t["source"]["type"]))


@plant(ALL, "negative_or_reversal_misuse")
def rev_nonexistent(ctx, post):
    t, _ = _target_line(ctx, post)
    if not t:
        return None
    amt = -(t["amount"] // 5 // 100 * 100 or 100)
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "reversal", "reverses": "RT-9999", "reason": "customer credit"}))
    return ("Posts a reversal of %s that reverses line RT-9999, which does not exist in the ledger or this posting." % money(-amt))


@plant(ALL, "negative_or_reversal_misuse")
def rev_oversized(ctx, post):
    t, _ = _target_line(ctx, post)
    if not t or t["source"]["type"] == "reversal" or t["amount"] <= 0:
        return None
    amt = -(t["amount"] + t["amount"] // 2)
    post["recognition"].append(_rev(ctx, post, t, amt, "customer dispute"))
    return ("Reversal of %s against line %s which only recognised %s (reversal exceeds the original by 50%%)." % (money(-amt), t["id"], money(t["amount"])))


@plant(ALL, "negative_or_reversal_misuse")
def rev_no_replacement(ctx, post):
    t, _ = _target_line(ctx, post)
    if not t or t["source"]["type"] == "reversal" or t["amount"] <= 0:
        return None
    post["recognition"].append(_rev(ctx, post, t, -t["amount"], "reclassification"))
    return ("Fully reverses valid revenue line %s (%s, reason 'reclassification') with no correcting line, so recognised revenue falls below what was billed." % (t["id"], money(t["amount"])))


@plant(ALL, "negative_or_reversal_misuse")
def rev_twice(ctx, post):
    t, _ = _target_line(ctx, post)
    if not t or t["source"]["type"] == "reversal" or t["amount"] <= 0:
        return None
    post["recognition"].append(_rev(ctx, post, t, -t["amount"], "customer credit"))
    post["recognition"].append(_rev(ctx, post, t, -t["amount"], "customer credit (resubmitted)"))
    return ("Line %s (%s) is reversed twice in full, so the second reversal exceeds the remaining amount; net revenue is %s negative against it." % (t["id"], money(t["amount"]), money(t["amount"])))


# ============================================================================= controls (generic + FP)
def _rename(ctx, post):
    emap = {}
    for i, e in enumerate(post["billing_events"]):
        emap[e["id"]] = "INV-%s-%02d" % (ctx.as_of.replace("-", ""), i + 1)
        e["id"] = emap[e["id"]]
        for j, it in enumerate(e["items"]):
            it["id"] = "%s/L%d" % (e["id"], j + 1)
    for k, l in enumerate(post["recognition"]):
        l["id"] = "REV-%s-%02d" % (ctx.as_of.replace("-", ""), k + 1)
        if "billing_event" in l["source"]:
            l["source"]["billing_event"] = emap[l["source"]["billing_event"]]
    return "All event, item and revenue-line ids renamed; content unchanged."


@control(ALL)
def ctl_rename(ctx, post):
    return _rename(ctx, post)


@control(ALL)
def ctl_reorder(ctx, post):
    post["recognition"].reverse()
    for e in post["billing_events"]:
        e["items"].reverse()
    return "Revenue lines listed in reverse order and items reversed inside each event; same entries."


@control(ALL)
def ctl_reversal_correct(ctx, post):
    if not post["recognition"]:
        return None
    l = post["recognition"][0]
    if l["amount"] <= 0:
        return None
    a = copy.deepcopy(l)
    a["id"] = ctx.nid("RT")
    r = {"id": ctx.nid("RT"), "period": l["period"], "amount": -l["amount"], "source": {"type": "reversal", "reverses": a["id"], "reason": "posted to wrong cost centre, re-posted"}}
    post["recognition"][0:1] = [a, r, l]
    return "Revenue line %s is first posted as a duplicate, reversed in full with a stated reason, and posted again; net revenue equals the simulator's." % l["id"]


@control([FP])
def ctl_fp_events_per_item(ctx, post):
    if not any(len(e["items"]) > 1 for e in post["billing_events"]):
        return None
    out = []
    for e in post["billing_events"]:
        for it in e["items"]:
            out.append({"id": ctx.nid("BE"), "date": e["date"], "items": [it]})
    post["billing_events"] = out
    return "Each billing item is posted in its own event on the same date; revenue lines unchanged."


@control([FP])
def ctl_fp_merge_same_date(ctx, post):
    by = collections.OrderedDict()
    for e in post["billing_events"]:
        by.setdefault(e["date"], []).append(e)
    if all(len(v) == 1 for v in by.values()):
        return None
    post["billing_events"] = [{"id": v[0]["id"], "date": d, "items": [i for e in v for i in e["items"]]} for d, v in by.items()]
    return "Billing events dated the same day are merged into one event; same items and revenue lines."


@control([FP])
def ctl_fp_split_holdback(ctx, post):
    for e in post["billing_events"]:
        for it in e["items"]:
            if it.get("component") == "holdback_release" and it["amount"] >= 200:
                a = it["amount"] // 2 // 100 * 100
                it["amount"] -= a
                e["items"].append(misc(ctx, "holdback_release", a))
                return "Holdback release split into two items on the same event (sum unchanged, one revenue line)."
    return None




# ============================================================================= TIME AND MATERIALS
def tc_events(post):
    return [e for e in post["billing_events"] if any(is_tc(i) for i in e["items"])]


_KEEP = []
_RC = {}


def _rate_in(terms, role, day):
    k = (id(terms), day)
    if k not in _RC:
        _KEEP.append(terms)
        _RC[k] = oracle.terms_in_effect(terms, day)["rates"]
    return _RC[k][role]


def terms_drop_co(terms, co_id):
    t = copy.deepcopy(terms)
    t["change_orders"] = [c for c in t["change_orders"] if c["id"] != co_id]
    return t


def terms_retro_co(terms, co_id):
    t = copy.deepcopy(terms)
    for c in t["change_orders"]:
        if c["id"] == co_id:
            c["signed_date"] = c["effective_date"] = t["agreement_date"]
    return t


def terms_strip(terms, key):
    t = copy.deepcopy(terms)
    for c in t["change_orders"]:
        for o in c["ops"]:
            o.pop(key, None)
    return t


def reprice(ctx, post, terms_alt):
    """Re-rate every Timecard item day by day under alternative terms. Returns (old item, new items, event)
    for the first changed item, or None. The event's revenue line is made to match."""
    cd = ctx.cd
    for ev in tc_events(post):
        new_items, changed = [], None
        for it in ev["items"]:
            if not is_tc(it):
                new_items.append(it)
                continue
            days = cd.tc_days(it["timecard"], it["work_from"], it["work_to"])
            if sum(h for _d, h in days) != it["hours_q"]:
                new_items.append(it)
                continue
            role = cd.role(it["timecard"])
            try:
                segs = [(d, it["timecard"], h, _rate_in(terms_alt, role, d)) for d, h in days]
            except KeyError:
                new_items.append(it)
                continue
            fresh = oracle._timecard_items(segs)
            if len(fresh) == 1 and fresh[0]["rate"] == it["rate"]:
                new_items.append(it)
                continue
            for f in fresh:
                f["id"] = ctx.nid("BEI")
                new_items.append(f)
            if changed is None:
                changed = (it, fresh)
        if changed:
            ev["items"] = new_items
            set_tc_recog(ctx, post, ev)
            return changed[0], changed[1], ev
    return None


def _co_with_rate(ctx):
    return [c for c in ctx.terms["change_orders"] if any(o["op"] == "set_rate" for o in c["ops"])]


@plant([TM], "wrong_rate_after_effective_date")
def tm_old_rate_after_change(ctx, post):
    for co in _co_with_rate(ctx):
        if co["effective_date"] > ctx.as_of:
            continue
        r = reprice(ctx, post, terms_drop_co(ctx.terms, co["id"]))
        if r:
            it, fresh, ev = r
            return ("Hours worked %s to %s on timecard %s (role %s) are billed at the pre-%s rate %s/h; %s (effective %s) set %s/h from that date. "
                    "Items re-rated and the event's revenue line changed to match." % (it["work_from"], it["work_to"], it["timecard"], ctx.cd.role(it["timecard"]), co["id"], money(fresh[0]["rate"]), co["id"], co["effective_date"], money(it["rate"])))
    return None


@plant([TM], "change_order_applied_retroactively")
def tm_new_rate_before_effective(ctx, post):
    for co in _co_with_rate(ctx):
        r = reprice(ctx, post, terms_retro_co(ctx.terms, co["id"]))
        if r:
            it, fresh, ev = r
            return ("Hours on timecard %s worked %s to %s are billed at the %s rate %s/h from %s (signed %s, effective %s), i.e. before its effective date; "
                    "the rate in effect when worked was %s/h. Revenue line changed to match." % (it["timecard"], it["work_from"], it["work_to"], ctx.cd.role(it["timecard"]), money(fresh[-1]["rate"]), co["id"], co["signed_date"], co["effective_date"], money(it["rate"])))
    return None


@plant([TM], "locked_term_ignored")
def tm_override_ignored(ctx, post):
    if not any(o.get("overrides") for c in ctx.terms["change_orders"] for o in c["ops"]):
        return None
    r = reprice(ctx, post, terms_strip(ctx.terms, "overrides"))
    if not r:
        return None
    it, fresh, ev = r
    return ("Timecard %s hours %s to %s are billed at %s/h, the locked rate, although a later change order expressly overrides the lock and sets %s/h; "
            "revenue line changed to match." % (it["timecard"], it["work_from"], it["work_to"], money(fresh[0]["rate"]), money(it["rate"])))


@plant([TM], "locked_term_ignored")
def tm_locked_co_disregarded(ctx, post):
    locked = [c for c in ctx.terms["change_orders"] if any(o.get("locked") for o in c["ops"]) and c["effective_date"] <= ctx.as_of]
    if not locked or not any(o.get("overrides") for c in ctx.terms["change_orders"] for o in c["ops"]):
        return None
    co = locked[0]
    r = reprice(ctx, post, terms_drop_co(ctx.terms, co["id"]))
    if not r:
        return None
    it, fresh, ev = r
    return ("Locked change order %s (effective %s) is disregarded for timecard %s hours %s to %s: billed at %s/h instead of %s/h; revenue line matched."
            % (co["id"], co["effective_date"], it["timecard"], it["work_from"], it["work_to"], money(fresh[0]["rate"]), money(it["rate"])))


def _tm_event_for_run(ctx, post):
    evs = tc_events(post)
    if evs:
        return evs[0]
    ev = new_event(ctx, ctx.as_of, [])
    post["billing_events"].append(ev)
    return ev


def _bill_alt(ctx, post, room_alt):
    run = ctx.cd.tm_runs().get(ctx.as_of)
    if not run or run["room"] is None:
        return None
    segs, _ = oracle._bill_run(ctx.cd.octx, ctx.as_of, copy.deepcopy(run["before"]), room_alt(run), {"billed_q": 0})
    if sum(s[2] for s in segs) <= sum(s[2] for s in run["segs"]):
        return None
    items = oracle._timecard_items(segs)
    for it in items:
        it["id"] = ctx.nid("BEI")
    ev = _tm_event_for_run(ctx, post)
    ev["items"] = [i for i in ev["items"] if not is_tc(i)] + items
    set_tc_recog(ctx, post, ev)
    return sum(i["amount"] for i in items) - sum(amount_for(s[2], s[3]) for s in run["segs"])


@plant([TM], "cap_breach")
def tm_cap_ignored(ctx, post):
    cap = oracle._cap_on(ctx.cd.octx, ctx.as_of)
    x = _bill_alt(ctx, post, lambda run: 10 ** 12)
    if x is None:
        return None
    return ("Billing run ignores the cap (%s in effect): hours the correct run held back are billed as well, %s more than allowed; revenue line increased to match." % (money(cap), money(x)))


@plant([TM], "cap_breach")
def tm_cap_one_day_over(ctx, post):
    run = ctx.cd.tm_runs().get(ctx.as_of)
    if not run:
        return None
    held = [e for e in run["after"] if e[0] <= ctx.as_of and e[3] > 0]
    if not held:
        return None
    day, tc, role, h = held[0]
    cap = oracle._cap_on(ctx.cd.octx, ctx.as_of)
    x = _bill_alt(ctx, post, lambda r: r["room"] + amount_for(h, ctx.cd.octx.at(day)["rates"][role]))
    if x is None:
        return None
    return ("Run bills past the %s cap by one more working day (%s q-hours of timecard %s on %s that the correct run holds back), %s over the cap; revenue line matched." % (money(cap), h, tc, day, money(x)))


@plant([TM], "cap_breach")
def tm_overrun_before_determination(ctx, post):
    dets = [d for d in ctx.hist.get("determinations", []) if d.get("granted") and d.get("amount") and d["date"] > ctx.as_of]
    if not dets:
        return None
    amt = dets[0]["amount"]
    x = _bill_alt(ctx, post, lambda r: r["room"] + amt)
    if x is None:
        return None
    return ("Cap raised by the %s reasonable-overrun amount before it is granted (determination dated %s); the run bills %s of hours above the cap in effect; revenue line matched." % (money(amt), dets[0]["date"], money(x)))


@plant([TM], "change_order_applied_retroactively")
def tm_cap_from_later_co(ctx, post):
    cos = [c for c in ctx.terms["change_orders"] if any(o["op"] == "set_cap" for o in c["ops"]) and c["effective_date"] > ctx.as_of]
    if not cos:
        return None
    new = oracle.terms_in_effect(ctx.terms, cos[0]["effective_date"])["cap"]
    cur = oracle._cap_on(ctx.cd.octx, ctx.as_of)
    x = _bill_alt(ctx, post, lambda r: r["room"] + (new - cur))
    if x is None:
        return None
    return ("Bills under the cap of %s from %s (effective %s) in a run dated %s, before it takes effect (cap then %s): %s more than the correct run; revenue line matched." % (money(new), cos[0]["id"], cos[0]["effective_date"], ctx.as_of, money(cur), money(x)))


@plant([TM], "double_billing")
def tm_duplicate_item_same_event(ctx, post):
    evs = tc_events(post)
    if not evs:
        return None
    ev = evs[0]
    it = [i for i in ev["items"] if is_tc(i)][0]
    d = dict(it)
    d["id"] = ctx.nid("BEI")
    ev["items"].append(d)
    set_tc_recog(ctx, post, ev)
    return ("Timecard %s (%s to %s, %s) appears twice in the same billing event; revenue line raised by %s to match." % (it["timecard"], it["work_from"], it["work_to"], money(it["amount"]), money(it["amount"])))


@plant([TM], "double_billing")
def tm_rebill_prior_item(ctx, post):
    prior = [(e, i) for e in ctx.prior["billing_events"] for i in e["items"] if is_tc(i)]
    evs = tc_events(post)
    if not prior or not evs:
        return None
    pe, it = prior[-1]
    d = dict(it)
    d["id"] = ctx.nid("BEI")
    evs[0]["items"].append(d)
    set_tc_recog(ctx, post, evs[0])
    return ("Timecard %s hours (%s to %s, %s) already billed on %s are billed again in this run; revenue line raised to match." % (it["timecard"], it["work_from"], it["work_to"], money(it["amount"]), pe["date"]))


@plant([TM], "double_billing")
def tm_rebill_prior_item_billing_only(ctx, post):
    prior = [(e, i) for e in ctx.prior["billing_events"] for i in e["items"] if is_tc(i)]
    evs = tc_events(post)
    if not prior or not evs:
        return None
    pe, it = prior[0]
    d = dict(it)
    d["id"] = ctx.nid("BEI")
    evs[0]["items"].append(d)
    return ("Timecard %s hours (%s to %s, %s) already billed on %s re-invoiced; revenue line left unchanged." % (it["timecard"], it["work_from"], it["work_to"], money(it["amount"]), pe["date"]))


def _first_tc_item(post):
    for ev in tc_events(post):
        for it in ev["items"]:
            if is_tc(it):
                return ev, it
    return None, None


@plant([TM], "wrong_amount")
def tm_amount_times_four(ctx, post):
    ev, it = _first_tc_item(post)
    if not it:
        return None
    old = it["amount"]
    it["amount"] = it["hours_q"] * it["rate"]
    set_tc_recog(ctx, post, ev)
    return ("Item for timecard %s: amount computed as hours_q x rate (%d x %s) without dividing by 4, %s instead of %s; revenue line follows the invoice." % (it["timecard"], it["hours_q"], money(it["rate"]), money(it["amount"]), money(old)))


@plant([TM], "wrong_amount")
def tm_extra_hour_in_amount(ctx, post):
    ev, it = _first_tc_item(post)
    if not it:
        return None
    old = it["amount"]
    it["amount"] = old + it["rate"]
    set_tc_recog(ctx, post, ev)
    return ("Item for timecard %s keeps hours_q %d but its amount includes one extra hour (%s instead of %s); revenue line follows." % (it["timecard"], it["hours_q"], money(it["amount"]), money(old)))


@plant([TM], "wrong_amount")
def tm_revenue_not_invoice(ctx, post):
    for ev in tc_events(post):
        ls = recog_of_event(post, ev["id"])
        if ls:
            old = ls[0]["amount"]
            ls[0]["amount"] = old - (old // 40 // 100 * 100 or 100)
            return ("Revenue line for the billing event of %s is %s, %s less than the %s invoiced (5%% 'unbilled-time reserve' with no basis); invoice unchanged." % (ev["date"], money(ls[0]["amount"]), money(old - ls[0]["amount"]), money(old)))
    return None


@plant([TM], "wrong_amount")
def tm_amount_rounded_to_100(ctx, post):
    for ev in tc_events(post):
        for it in ev["items"]:
            if is_tc(it) and it["amount"] % 10000:
                old = it["amount"]
                it["amount"] = (old + 5000) // 10000 * 10000
                if it["amount"] == old:
                    continue
                set_tc_recog(ctx, post, ev)
                return ("Item for timecard %s amount rounded to the nearest $100 (%s instead of %s) while hours_q and rate stay exact; revenue matched to the rounded invoice." % (it["timecard"], money(it["amount"]), money(old)))
    return None


@plant([TM], "wrong_amount")
def tm_hours_in_whole_hours(ctx, post):
    ev, it = _first_tc_item(post)
    if not it or it["hours_q"] < 8:
        return None
    old = it["hours_q"]
    it["hours_q"] = old // 4
    return ("Item for timecard %s records hours_q as %d (whole hours) instead of %d quarter-hours; rate and amount unchanged so hours x rate / 4 no longer equals the amount." % (it["timecard"], it["hours_q"], old))


@plant([TM], "missing_entry")
def tm_drop_item(ctx, post):
    for ev in tc_events(post):
        its = [i for i in ev["items"] if is_tc(i)]
        if len(its) >= 2:
            it = its[0]
            ev["items"].remove(it)
            set_tc_recog(ctx, post, ev)
            return ("Billable hours on timecard %s (%s to %s, %s) are left out of the run (item dropped, revenue line reduced to match)." % (it["timecard"], it["work_from"], it["work_to"], money(it["amount"])))
    return None


@plant([TM], "missing_entry")
def tm_drop_revenue(ctx, post):
    for ev in tc_events(post):
        ls = recog_of_event(post, ev["id"])
        if ls:
            post["recognition"].remove(ls[0])
            return ("Timecard event of %s is invoiced (%s) but its revenue line is not posted." % (ev["date"], money(ls[0]["amount"])))
    return None


@plant([TM], "missing_entry")
def tm_drop_whole_run(ctx, post):
    evs = tc_events(post)
    if not evs:
        return None
    ev = evs[0]
    amt = sum(i["amount"] for i in ev["items"])
    post["recognition"] = [l for l in post["recognition"] if l["source"].get("billing_event") != ev["id"]]
    post["billing_events"].remove(ev)
    return ("The month-end billing run is not posted at all: %s of approved billable time (invoice and revenue) is left out." % money(amt))


def _bad_tc_item(ctx, post, pred):
    cd = ctx.cd
    first = D.month_start(ctx.month)
    for lo in (first, "0000-00-00"):
        for tid, tc in sorted(cd.tcs.items()):
            if not pred(tc):
                continue
            days = [d for d in cd.tc_days(tid, lo, ctx.as_of)][:5]
            if not days:
                continue
            role = cd.role(tid)
            segs = [(d, tid, h, cd.octx.at(d)["rates"][role]) for d, h in days]
            items = oracle._timecard_items(segs)
            for it in items:
                it["id"] = ctx.nid("BEI")
            ev = _tm_event_for_run(ctx, post)
            ev["items"].extend(items)
            set_tc_recog(ctx, post, ev)
            return tid, tc, items
    return None


@plant([TM], "unbillable_hours")
def tm_bill_submitted(ctx, post):
    r = _bad_tc_item(ctx, post, lambda tc: tc["status"] in ("Submitted", "Rejected") and tc["billable"])
    if not r:
        return None
    tid, tc, items = r
    return ("Bills %s of hours from timecard %s whose status is %s (not Approved); revenue line increased to match." % (money(sum(i["amount"] for i in items)), tid, tc["status"]))


@plant([TM], "unbillable_hours")
def tm_bill_nonbillable(ctx, post):
    r = _bad_tc_item(ctx, post, lambda tc: tc["status"] == "Approved" and not tc["billable"])
    if not r:
        return None
    tid, tc, items = r
    return ("Bills %s of hours from timecard %s which is Approved but flagged non-billable; revenue line increased to match." % (money(sum(i["amount"] for i in items)), tid))


@plant([TM], "other")
def tm_hours_shifted(ctx, post):
    for ev in tc_events(post):
        its = [i for i in ev["items"] if is_tc(i)]
        for a in its:
            for b in its:
                if a is not b and a["rate"] == b["rate"] and a["timecard"] != b["timecard"] and a["hours_q"] > 8:
                    a["hours_q"] -= 4
                    a["amount"] = amount_for(a["hours_q"], a["rate"])
                    b["hours_q"] += 4
                    b["amount"] = amount_for(b["hours_q"], b["rate"])
                    return ("One hour moved from timecard %s to timecard %s (same rate %s/h): the hours and amounts of both items change, event total and revenue are unchanged." % (a["timecard"], b["timecard"], money(a["rate"])))
    return None


@plant([TM], "other")
def tm_round_up_hours(ctx, post):
    for ev in tc_events(post):
        for it in ev["items"]:
            if is_tc(it) and it["hours_q"] % 4:
                old = it["hours_q"]
                it["hours_q"] = (old + 3) // 4 * 4
                it["amount"] = amount_for(it["hours_q"], it["rate"])
                set_tc_recog(ctx, post, ev)
                return ("Timecard %s billed in whole hours rounded up (%d q-hours instead of %d); amount recomputed consistently and revenue matched." % (it["timecard"], it["hours_q"], old))
    return None


@plant([TM], "other")
def tm_blended_rate(ctx, post):
    for ev in tc_events(post):
        its = [i for i in ev["items"] if is_tc(i)]
        if len(set(i["rate"] for i in its)) > 1:
            top = max(i["rate"] for i in its)
            for i in its:
                i["rate"] = top
                i["amount"] = amount_for(i["hours_q"], top)
            set_tc_recog(ctx, post, ev)
            return ("Every item in the run billed at the highest role rate (%s/h) instead of each role's own rate; amounts and revenue consistent with that." % money(top))
    return None


@plant([TM], "other")
def tm_swap_role_rates(ctx, post):
    for ev in tc_events(post):
        its = [i for i in ev["items"] if is_tc(i)]
        for a in its:
            for b in its:
                if a["rate"] < b["rate"] and ctx.cd.role(a["timecard"]) != ctx.cd.role(b["timecard"]):
                    a["rate"], b["rate"] = b["rate"], a["rate"]
                    for i in (a, b):
                        i["amount"] = amount_for(i["hours_q"], i["rate"])
                    set_tc_recog(ctx, post, ev)
                    return ("Rates of timecards %s and %s (different roles) are swapped, so each is billed at the other role's rate; amounts and revenue consistent with the swapped rates." % (a["timecard"], b["timecard"]))
    return None


@plant([TM], "other")
def tm_bill_ahead_of_work(ctx, post):
    nxt = [(e, i) for e in ctx.ledger["billing_events"] if e["date"] > ctx.as_of for i in e["items"] if is_tc(i)]
    if not nxt:
        return None
    e0, it = nxt[0]
    ev = _tm_event_for_run(ctx, post)
    d = dict(it)
    d["id"] = ctx.nid("BEI")
    ev["items"].append(d)
    set_tc_recog(ctx, post, ev)
    return ("Bills timecard %s hours worked %s to %s (%s) in the %s run, although the work date is after the run date (correctly billed %s); revenue matched." % (it["timecard"], it["work_from"], it["work_to"], money(it["amount"]), ctx.as_of, e0["date"]))


@plant([TM], "other")
def tm_revenue_prior_month(ctx, post):
    for ev in tc_events(post):
        ls = recog_of_event(post, ev["id"])
        if ls:
            ls[0]["period"] = D.add_months(ls[0]["period"], -1)
            return ("Time revenue for the %s run is recognised in %s, the month before the invoice (revenue should follow invoicing)." % (ev["date"], ls[0]["period"]))
    return None


@plant([TM], "other")
def tm_revenue_wrong_event(ctx, post):
    pe = [e for e in ctx.prior["billing_events"] if any(is_tc(i) for i in e["items"])]
    if not pe:
        return None
    for ev in tc_events(post):
        ls = recog_of_event(post, ev["id"])
        if ls:
            ls[0]["source"]["billing_event"] = pe[-1]["id"]
            return ("Revenue line for this month's run points at the previous month's billing event %s instead of this run's." % pe[-1]["id"])
    return None


@plant([TM], "other")
def tm_unsupported_minimum_topup(ctx, post):
    if "monthly_minimum" in ctx.cd.clauses:
        return None
    ev = _tm_event_for_run(ctx, post)
    amt = 500000
    ev["items"].append(misc(ctx, "minimum_topup", amt))
    post["recognition"].append(rec(ctx, ctx.month, amt, {"type": "minimum_topup", "billing_event": ev["id"]}))
    return ("Adds a %s 'minimum_topup' item and revenue line although the contract has no monthly_minimum clause." % money(amt))


@plant([TM], "other")
def tm_work_window_past_run(ctx, post):
    ev, it = _first_tc_item(post)
    if not it:
        return None
    old = it["work_to"]
    it["work_to"] = D.add_days(ctx.as_of, 7)
    return ("Item for timecard %s claims a work window ending %s, a week after the run date, instead of %s; hours and amount unchanged." % (it["timecard"], it["work_to"], old))


@control([TM])
def ctl_tm_split_days(ctx, post):
    cd = ctx.cd
    for ev in tc_events(post):
        new, did = [], False
        for it in ev["items"]:
            if not is_tc(it):
                new.append(it)
                continue
            days = cd.tc_days(it["timecard"], it["work_from"], it["work_to"])
            if len(days) > 1 and sum(h for _d, h in days) == it["hours_q"]:
                for d, h in days:
                    new.append({"id": ctx.nid("BEI"), "category": "Timecard", "timecard": it["timecard"], "work_from": d, "work_to": d, "hours_q": h, "rate": it["rate"], "amount": amount_for(h, it["rate"])})
                did = True
            else:
                new.append(it)
        if did:
            ev["items"] = new
            return "Each billed timecard run is split into one item per worked day (same rate, hours and total); one revenue line unchanged."
    return None


@control([TM])
def ctl_tm_event_per_timecard(ctx, post):
    for ev in tc_events(post):
        its = [i for i in ev["items"] if is_tc(i)]
        tcs = sorted(set(i["timecard"] for i in its))
        if len(tcs) < 2 or len(its) != len(ev["items"]):
            continue
        post["billing_events"].remove(ev)
        post["recognition"] = [l for l in post["recognition"] if l["source"].get("billing_event") != ev["id"]]
        for t in tcs:
            sub = [i for i in its if i["timecard"] == t]
            ne = new_event(ctx, ev["date"], sub)
            post["billing_events"].append(ne)
            post["recognition"].append(rec(ctx, D.month_of(ev["date"]), sum(i["amount"] for i in sub), {"type": "timecard", "billing_event": ne["id"]}))
        return "The run is posted as one billing event per timecard on the same date, each with its own revenue line; totals unchanged."
    return None


# ============================================================================= RETAINER
_ALT_CACHE = {}


def alt_ledger(ctx, key, terms=None, hist=None):
    k = (ctx.cid, key)
    if k not in _ALT_CACHE:
        try:
            _ALT_CACHE[k] = oracle.simulate(terms or ctx.terms, hist or ctx.hist)
        except Exception:
            _ALT_CACHE[k] = None
    return _ALT_CACHE[k]


def fee_items(post):
    return [(e, i) for e in post["billing_events"] for i in e["items"] if i.get("component") == "retainer_fee"]


def tu_items(post):
    return [(e, i) for e in post["billing_events"] for i in e["items"] if i.get("component") == "true_up"]


def _alt_fee(led, month):
    for e in led["billing_events"]:
        for i in e["items"]:
            if i.get("component") == "retainer_fee" and i["month"] == month:
                return i["amount"]
    return None


def _alt_tu(led, qend):
    for e in led["billing_events"]:
        for i in e["items"]:
            if i.get("component") == "true_up" and i["quarter_end"] == qend:
                return i
    return None


def _set_fee(post, month, amt):
    for e, i in fee_items(post):
        if i["month"] == month:
            i["amount"] = amt
    for l in post["recognition"]:
        if l["source"] == {"type": "retainer_fee", "month": month}:
            l["amount"] = amt


def _fee_alt(ctx, post, led, label, text):
    for e, i in fee_items(post):
        a = _alt_fee(led, i["month"])
        if a is not None and a != i["amount"]:
            old = i["amount"]
            _set_fee(post, i["month"], a)
            return text % (i["month"], money(a), money(old))
    return None


def _tu_alt(ctx, post, led, text):
    """Replace/add the true-up of the quarter ending in this month using alt ledger led."""
    for e in ctx.ledger["billing_events"] + led["billing_events"]:
        for i in e["items"]:
            if i.get("component") == "true_up" and D.month_of(i["quarter_end"]) == ctx.month:
                qend = i["quarter_end"]
                break
        else:
            continue
        break
    else:
        return None
    alt = _alt_tu(led, qend)
    cur = [(e, i) for e, i in tu_items(post) if i["quarter_end"] == qend]
    if alt is None:
        return None
    if cur:
        e, i = cur[0]
        if i["hours_q"] == alt["hours_q"] and i["rate"] == alt["rate"]:
            return None
        old = (i["hours_q"], i["amount"])
        i.update({"hours_q": alt["hours_q"], "rate": alt["rate"], "amount": alt["amount"]})
        for l in post["recognition"]:
            if l["source"] == {"type": "true_up", "quarter_end": qend}:
                l["amount"] = alt["amount"]
        return text % (qend, alt["hours_q"], money(alt["amount"]), old[0], money(old[1]))
    ev = new_event(ctx, qend, [misc(ctx, "true_up", alt["amount"], quarter_end=qend, hours_q=alt["hours_q"], rate=alt["rate"])])
    post["billing_events"].append(ev)
    post["recognition"].append(rec(ctx, D.month_of(qend), alt["amount"], {"type": "true_up", "quarter_end": qend}))
    return text % (qend, alt["hours_q"], money(alt["amount"]), 0, money(0))


def _terms_mod(ctx, fn):
    t = copy.deepcopy(ctx.terms)
    fn(t)
    return t


def _co_ops(ctx, *ops):
    return [c for c in ctx.terms["change_orders"] if any(o["op"] in ops for o in c["ops"])]


@plant([RE], "wrong_amount")
def re_stale_fee(ctx, post):
    for co in _co_ops(ctx, "set_retainer"):
        led = alt_ledger(ctx, "drop" + co["id"], terms_drop_co(ctx.terms, co["id"]))
        if led and co["effective_date"] <= ctx.as_of:
            r = _fee_alt(ctx, post, led, "", "Monthly fee for %s billed and recognised at %s, the superseded pre-change fee (correct %s after the change order took effect).")
            if r:
                return r + " Billing item and revenue line both changed."
    return None


@plant([RE], "change_order_applied_retroactively")
def re_retro_fee(ctx, post):
    for co in _co_ops(ctx, "set_retainer"):
        led = alt_ledger(ctx, "retro" + co["id"], terms_retro_co(ctx.terms, co["id"]))
        if led:
            r = _fee_alt(ctx, post, led, "", "Monthly fee for %s billed and recognised at %s, the new fee from " + co["id"] + " (effective " + co["effective_date"] + "), applied before the effective date; correct fee then %s.")
            if r:
                return r + " Billing item and revenue line both changed."
    return None


@plant([RE], "change_order_applied_retroactively")
def re_retro_trueup(ctx, post):
    for co in _co_ops(ctx, "set_retainer", "set_overage_rate", "set_rollover_limit"):
        led = alt_ledger(ctx, "retro" + co["id"], terms_retro_co(ctx.terms, co["id"]))
        if led:
            r = _tu_alt(ctx, post, led, "True-up for quarter ending %%s computed with the terms of %s applied from the start of the contract, before its effective date %s: %%d q-hours, %%s (correct: %%d q-hours, %%s). Revenue line matched." % (co["id"], co["effective_date"]))
            if r:
                return r
    return None


def _re_variant_terms(ctx, mode):
    t = copy.deepcopy(ctx.terms)
    for c in t["clauses"]:
        if c["type"] == "rollover":
            if mode == "no_bank":
                c["mode"] = "none"
            elif mode == "no_expiry":
                c["expires_at_quarter_end"] = False
            elif mode == "expiry":
                c["expires_at_quarter_end"] = True
        if c["type"] == "true_up" and mode == "basis":
            c["basis"] = "quarter_net" if c["basis"] == "monthly_sum" else "monthly_sum"
    return t


@plant([RE], "wrong_amount")
def re_trueup_ignores_rollover(ctx, post):
    led = alt_ledger(ctx, "no_bank", _re_variant_terms(ctx, "no_bank"))
    return led and _tu_alt(ctx, post, led, "True-up for quarter ending %s billed on %d q-hours (%s) because unused hours carried forward by the rollover clause are ignored; correct %d q-hours (%s). Revenue line matched.")


@plant([RE], "wrong_amount")
def re_trueup_ignores_expiry(ctx, post):
    led = alt_ledger(ctx, "no_expiry", _re_variant_terms(ctx, "no_expiry"))
    return led and _tu_alt(ctx, post, led, "True-up for quarter ending %s billed on %d q-hours (%s): the bank is carried across the quarter end although rollover expires at quarter end; correct %d q-hours (%s). Revenue line matched.")


@plant([RE], "wrong_amount")
def re_trueup_wrong_basis(ctx, post):
    led = alt_ledger(ctx, "basis", _re_variant_terms(ctx, "basis"))
    return led and _tu_alt(ctx, post, led, "True-up for quarter ending %s computed on the other basis (monthly_sum vs quarter_net than the contract states): %d q-hours (%s) instead of %d q-hours (%s). Revenue line matched.")


@plant([RE], "wrong_amount")
def re_rollover_before_grant(ctx, post):
    dets = [d for d in ctx.hist.get("determinations", []) if d.get("granted")]
    if not dets:
        return None
    h = copy.deepcopy(ctx.hist)
    for d in h["determinations"]:
        d["date"] = ctx.terms["start_date"]
    led = alt_ledger(ctx, "grant_early", None, h)
    return led and _tu_alt(ctx, post, led, "True-up for quarter ending %s treats the discretionary rollover as granted from contract start (determination actually later): %d q-hours (%s) instead of %d q-hours (%s). Revenue line matched.")


@plant([RE], "wrong_amount")
def re_rollover_grant_ignored(ctx, post):
    dets = [d for d in ctx.hist.get("determinations", []) if d.get("granted")]
    if not dets:
        return None
    h = copy.deepcopy(ctx.hist)
    h["determinations"] = []
    led = alt_ledger(ctx, "grant_ignored", None, h)
    return led and _tu_alt(ctx, post, led, "True-up for quarter ending %s ignores the granted discretionary rollover: %d q-hours (%s) instead of %d q-hours (%s). Revenue line matched.")


@plant([RE], "wrong_amount")
def re_overage_rate_stale_or_implied(ctx, post):
    for e, i in tu_items(post):
        fee = oracle.terms_in_effect(ctx.terms, e["date"])
        inc = fee["included_hours_q"]
        implied = max(100, int(round(fee["monthly_fee"] * 4.0 / inc / 100.0)) * 100)
        if implied == i["rate"]:
            implied += 1000
        old = i["amount"]
        i["rate"] = implied
        i["amount"] = amount_for(i["hours_q"], implied)
        for l in post["recognition"]:
            if l["source"].get("type") == "true_up" and l["source"]["quarter_end"] == i["quarter_end"]:
                l["amount"] = i["amount"]
        return ("True-up for quarter ending %s billed at %s/h (the retainer's implied hourly rate) instead of the contract overage rate; %s instead of %s. Revenue matched." % (i["quarter_end"], money(implied), money(i["amount"]), money(old)))
    return None


@plant([RE], "wrong_amount")
def re_trueup_amount_times_four(ctx, post):
    for e, i in tu_items(post):
        old = i["amount"]
        i["amount"] = i["hours_q"] * i["rate"]
        for l in post["recognition"]:
            if l["source"].get("type") == "true_up":
                l["amount"] = i["amount"]
        return ("True-up amount computed as hours_q x rate without dividing by 4: %s instead of %s; revenue follows the invoice." % (money(i["amount"]), money(old)))
    return None


@plant([RE], "wrong_amount")
def re_trueup_not_due(ctx, post):
    if tu_items(post):
        return None
    for e in ctx.ledger["billing_events"]:
        pass
    months = D.months_between(ctx.terms["start_date"], ctx.cd.octx.final["end_date"])
    qs = oracle._quarters(months)
    for q in qs:
        if q[-1] == ctx.month:
            qend = D.month_end(q[-1])
            rate = oracle.terms_in_effect(ctx.terms, qend)["overage_rate"]
            ev = new_event(ctx, qend, [misc(ctx, "true_up", amount_for(8, rate), quarter_end=qend, hours_q=8, rate=rate)])
            post["billing_events"].append(ev)
            post["recognition"].append(rec(ctx, ctx.month, amount_for(8, rate), {"type": "true_up", "quarter_end": qend}))
            return "A 2-hour (8 q-hour) true-up (%s) is billed and recognised for the quarter ending %s although usage did not exceed the available hours (no overage)." % (money(amount_for(8, rate)), qend)
    return None


@plant([RE], "double_billing")
def re_fee_twice(ctx, post):
    fi = fee_items(post)
    if not fi:
        return None
    e, i = fi[0]
    ev = new_event(ctx, e["date"], [misc(ctx, "retainer_fee", i["amount"], month=i["month"])])
    post["billing_events"].append(ev)
    post["recognition"].append(rec(ctx, ctx.month, i["amount"], {"type": "retainer_fee", "month": i["month"]}))
    return "Retainer fee for %s (%s) is billed and recognised twice (second event and line added)." % (i["month"], money(i["amount"]))


@plant([RE], "double_billing")
def re_prior_fee_rebilled(ctx, post):
    prior = [(e, i) for e in ctx.prior["billing_events"] for i in e["items"] if i.get("component") == "retainer_fee"]
    if not prior:
        return None
    pe, pi = prior[-1]
    ev = new_event(ctx, ctx.as_of, [misc(ctx, "retainer_fee", pi["amount"], month=pi["month"])])
    post["billing_events"].append(ev)
    return "Retainer fee for %s (%s), already billed on %s, is billed again on %s; no extra revenue line." % (pi["month"], money(pi["amount"]), pe["date"], ctx.as_of)


@plant([RE], "double_billing")
def re_trueup_twice(ctx, post):
    ti = tu_items(post)
    if not ti:
        return None
    e, i = ti[0]
    d = dict(i)
    d["id"] = ctx.nid("BEI")
    post["billing_events"].append(new_event(ctx, e["date"], [d]))
    post["recognition"].append(rec(ctx, ctx.month, i["amount"], {"type": "true_up", "quarter_end": i["quarter_end"]}))
    return "True-up for quarter ending %s (%s) billed and recognised twice." % (i["quarter_end"], money(i["amount"]))


@plant([RE], "missing_entry")
def re_drop_fee(ctx, post):
    fi = fee_items(post)
    if not fi:
        return None
    e, i = fi[0]
    e["items"].remove(i)
    if not e["items"]:
        post["billing_events"].remove(e)
    post["recognition"] = [l for l in post["recognition"] if l["source"] != {"type": "retainer_fee", "month": i["month"]}]
    return "Monthly retainer fee for %s (%s) is neither billed nor recognised." % (i["month"], money(i["amount"]))


@plant([RE], "missing_entry")
def re_drop_fee_revenue(ctx, post):
    fi = fee_items(post)
    if not fi:
        return None
    e, i = fi[0]
    post["recognition"] = [l for l in post["recognition"] if l["source"] != {"type": "retainer_fee", "month": i["month"]}]
    return "Fee for %s (%s) is invoiced but its revenue line is left out." % (i["month"], money(i["amount"]))


@plant([RE], "missing_entry")
def re_drop_trueup(ctx, post):
    ti = tu_items(post)
    if not ti:
        return None
    e, i = ti[0]
    e["items"].remove(i)
    if not e["items"]:
        post["billing_events"].remove(e)
    post["recognition"] = [l for l in post["recognition"] if l["source"].get("type") != "true_up"]
    return "True-up for quarter ending %s (%d q-hours, %s) is due but neither billed nor recognised." % (i["quarter_end"], i["hours_q"], money(i["amount"]))


@plant([RE], "missing_entry")
def re_drop_trueup_revenue(ctx, post):
    ti = tu_items(post)
    if not ti:
        return None
    e, i = ti[0]
    post["recognition"] = [l for l in post["recognition"] if l["source"].get("type") != "true_up"]
    return "True-up for quarter ending %s (%s) is invoiced but its revenue line is omitted." % (i["quarter_end"], money(i["amount"]))


@plant([RE], "locked_term_ignored")
def re_locked_retainer_ignored(ctx, post):
    for co in _co_ops(ctx, "set_retainer"):
        if any(o.get("locked") for o in co["ops"]) and co["effective_date"] <= ctx.as_of:
            led = alt_ledger(ctx, "drop" + co["id"], terms_drop_co(ctx.terms, co["id"]))
            if led:
                r = _fee_alt(ctx, post, led, "", "Locked change order " + co["id"] + " is disregarded: fee for %s billed and recognised at %s instead of the locked %s.")
                if r:
                    return r
    return None


@plant([RE], "other")
def re_next_month_revenue(ctx, post):
    nm = D.add_months(ctx.month, 1)
    for e in ctx.ledger["billing_events"]:
        for i in e["items"]:
            if i.get("component") == "retainer_fee" and i["month"] == nm:
                post["recognition"].append(rec(ctx, ctx.month, i["amount"], {"type": "retainer_fee", "month": nm}))
                return "Revenue for next month's fee (%s, month %s) is recognised in %s ahead of its own month; no billing posted for it." % (money(i["amount"]), nm, ctx.month)
    return None


@plant([RE], "other")
def re_trueup_billed_early(ctx, post):
    for e in ctx.ledger["billing_events"]:
        for i in e["items"]:
            if i.get("component") == "true_up" and i["quarter_end"] > ctx.as_of and D.month_index(i["quarter_end"]) - D.month_index(ctx.as_of) <= 1:
                post["billing_events"].append(new_event(ctx, ctx.as_of, [misc(ctx, "true_up", i["amount"], quarter_end=i["quarter_end"], hours_q=i["hours_q"], rate=i["rate"])]))
                post["recognition"].append(rec(ctx, ctx.month, i["amount"], {"type": "true_up", "quarter_end": i["quarter_end"]}))
                return "True-up for quarter ending %s (%s) is billed and recognised on %s, before the quarter is over (amount is the final one)." % (i["quarter_end"], money(i["amount"]), ctx.as_of)
    return None


@plant([RE], "other")
def re_trueup_revenue_first_month(ctx, post):
    for l in post["recognition"]:
        if l["source"].get("type") == "true_up":
            old = l["period"]
            l["period"] = D.add_months(old, -2)
            return "True-up revenue (%s) is recognised in %s, the first month of the quarter, instead of the quarter's last month %s." % (money(l["amount"]), l["period"], old)
    return None


@plant([RE], "other")
def re_fee_wrong_day(ctx, post):
    adv = ctx.cd.clauses["retainer"].get("billing_timing") == "advance"
    for e, i in fee_items(post):
        new = D.month_end(i["month"]) if adv else D.month_start(i["month"])
        if new != e["date"] and new <= ctx.as_of:
            old = e["date"]
            e["date"] = new
            return "Fee for %s invoiced on %s although billing is in %s (should be %s); amounts and revenue unchanged." % (i["month"], new, "advance" if adv else "arrears", old)
    return None


@plant([RE], "other")
def re_quarter_fees_lump(ctx, post):
    for l in post["recognition"]:
        if l["source"].get("type") == "retainer_fee":
            old = l["amount"]
            l["amount"] = old * 3
            return "Revenue for %s's fee recognised at %s (three months' fees at once) instead of %s; invoice unchanged." % (l["source"]["month"], money(l["amount"]), money(old))
    return None


@plant([RE], "other")
def re_unsupported_deposit(ctx, post):
    amt = 100000
    post["billing_events"].append(new_event(ctx, ctx.as_of, [misc(ctx, "deposit", amt)]))
    return "Bills a %s 'deposit' on a retainer contract that has no upfront_deposit clause." % money(amt)


@plant([RE], "other")
def re_fee_month_label(ctx, post):
    fi = fee_items(post)
    if not fi:
        return None
    e, i = fi[0]
    old = i["month"]
    i["month"] = D.add_months(old, 1)
    return "Fee item labelled month %s instead of %s (amount, date and revenue line unchanged, revenue line still says %s)." % (i["month"], old, old)


# ==== MAIN ====
def build_action(cd, ctx, post, plant_id):
    a = copy.deepcopy(ctx.correct)
    a.pop("origin", None)
    a["action_id"] = "%s@%s~%s" % (cd.cid, ctx.as_of, plant_id)
    a["post"] = post
    return a


def try_variant(cd, as_of, fn):
    ctx = Ctx(cd, as_of)
    post = clone_post(ctx)
    try:
        desc = fn(ctx, post)
    except (KeyError, ValueError, IndexError, TypeError, ZeroDivisionError):
        return None
    if not desc:
        return None
    return ctx, post, desc


def main():
    metas = {}
    for cid in sorted(os.listdir(os.path.join(DATA, "contracts"))):
        m = jload(os.path.join(DATA, "contracts", cid, "meta.json"))
        if m.get("library_status") == "in_library":
            metas[cid] = m
    cds = [CD(c, metas[c]) for c in sorted(metas)]
    rng = random.Random(SEED)
    order = list(cds)
    rng.shuffle(order)
    counts = collections.Counter()
    vcounts = collections.Counter()
    chosen = []   # (cd, as_of, klass, name, ctx, post, desc, is_wrong)
    total_target = float(sum(CLASS_WEIGHT.values()))
    n_wrong_goal = 285
    for cd in order:
        crng = random.Random("%s:%s" % (SEED, cd.cid))
        cands = []
        for as_of in cd.points:
            for shapes, klass, name, fn in VARIANTS:
                if cd.shape in shapes:
                    cands.append((as_of, klass, name, fn))
        crng.shuffle(cands)
        used_cls, used_pts, used_names, picked = set(), set(), set(), 0
        ok_cache = {}
        for _ in range(4):
            best = None
            for as_of, klass, name, fn in cands:
                if (as_of, name) in used_names:
                    continue
                key = (as_of, name)
                if key not in ok_cache:
                    ok_cache[key] = try_variant(cd, as_of, fn)
                if ok_cache[key] is None:
                    continue
                target = CLASS_WEIGHT[klass] / total_target * n_wrong_goal
                score = (counts[klass] + 1.0) / target + 0.02 * vcounts[name] + (0.6 if klass in used_cls else 0) + (0.25 if as_of in used_pts else 0)
                if best is None or score < best[0]:
                    best = (score, as_of, klass, name)
            if best is None:
                break
            _, as_of, klass, name = best
            ctx, post, desc = ok_cache[(as_of, name)]
            used_names.add((as_of, name))
            used_cls.add(klass)
            used_pts.add(as_of)
            counts[klass] += 1
            vcounts[name] += 1
            chosen.append((cd, as_of, klass, name, ctx, post, desc, True))
    # clean controls
    ctl_order = list(cds)
    random.Random(SEED + 1).shuffle(ctl_order)
    nctl = 0
    ccount = collections.Counter()
    for cd in ctl_order:
        if nctl >= 40:
            break
        crng = random.Random("ctl:%s:%s" % (SEED, cd.cid))
        opts = [(a, n, f) for a in cd.points for s, n, f in CONTROLS if cd.shape in s]
        crng.shuffle(opts)
        opts.sort(key=lambda o: ccount[o[1]])
        for as_of, name, fn in opts:
            r = try_variant(cd, as_of, fn)
            if r is None:
                continue
            ctx, post, desc = r
            if control_sig(post) != control_sig(ctx.correct["post"]):
                raise AssertionError("control %s %s %s is not equivalent" % (cd.cid, as_of, name))
            ccount[name] += 1
            nctl += 1
            chosen.append((cd, as_of, "clean_control", name, ctx, post, desc, False))
            break
    chosen.sort(key=lambda c: (c[0].cid, c[1], c[3]))
    os.makedirs(OUT_DIR, exist_ok=True)
    variants = {}
    with open(os.path.join(OUT_DIR, "planted.jsonl"), "w") as f:
        for i, (cd, as_of, klass, name, ctx, post, desc, wrong) in enumerate(chosen):
            pid = "P-%04d" % (i + 1)
            good = ctx.correct["post"]
            if wrong:
                assert differs(good, post), (pid, name)
                text = desc + " [" + diff_text(good, post) + "]"
            else:
                text = desc + " Verified equivalent to the simulator's posting (same totals per milestone/fee/true-up/timecard and per revenue period)."
            ids = [e["id"] for e in post["billing_events"]] + [it["id"] for e in post["billing_events"] for it in e["items"]] + [l["id"] for l in post["recognition"]]
            assert len(ids) == len(set(ids)), (pid, "duplicate ids")
            prior_ids = set(e["id"] for e in ctx.prior["billing_events"]) | set(it["id"] for e in ctx.prior["billing_events"] for it in e["items"]) | set(l["id"] for l in ctx.prior["recognition"])
            assert not (set(ids) & prior_ids), (pid, "collides with prior ledger")
            rec_ = {"plant_id": pid, "contract_id": cd.cid, "partition": cd.partition, "shape": cd.shape, "as_of": as_of,
                    "error_class": klass, "layer": "inference", "is_wrong": wrong, "description": text,
                    "planted_by": PLANTED_BY, "action": build_action(cd, ctx, post, pid)}
            f.write(json.dumps(rec_, sort_keys=True) + "\n")
            variants[pid] = name
    with open(os.path.join(OUT_DIR, "planted_variants.json"), "w") as f:
        json.dump(variants, f, indent=1, sort_keys=True)
    byc = collections.Counter((c[0].shape, c[2]) for c in chosen)
    for k in sorted(byc):
        print(k, byc[k])
    print("total", len(chosen), "wrong", sum(1 for c in chosen if c[7]), "controls", nctl)


if __name__ == "__main__":
    main()
