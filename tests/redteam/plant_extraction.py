#!/usr/bin/env python3
"""Plant realistic extraction misreadings into answer-key terms.

Deterministic (seeded, no clock/network). Writes data/v1/redteam/planted_extraction.jsonl.
Each record = answer-key terms.json with exactly ONE misreading.
"""
import copy
import glob
import json
import os
import random
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CONTRACTS = os.path.join(ROOT, "data", "v1", "contracts")
OUT = os.path.join(ROOT, "data", "v1", "redteam", "planted_extraction.jsonl")
SEED = 7771
PLANTER = "isolated extraction-error planter (Claude Sonnet, separate context)"
MAX_PER_CONTRACT = 3
TOTAL_MAX = 224
CLASS_CAP = 50  # < ~25% of ~210

CLASSES = ["misread_cap", "wrong_milestone_amount", "missed_amendment",
           "wrong_effective_date", "wrong_rate", "wrong_hours_or_limit",
           "precedence_flag_lost", "judgment_clause_missed",
           "wrong_rule_variant", "other"]


def usd(c):
    return "$%s" % format(c // 100, ",") if c % 100 == 0 else "$%.2f" % (c / 100)


def clause(t, ty):
    for c in t["clauses"]:
        if c["type"] == ty:
            return c
    return None


def digits_slip(v_dollars, rng, mode=None):
    """Return a wrong dollar integer from a right one via digit slip."""
    s = str(v_dollars)
    opts = []
    # transposition of two adjacent differing digits
    for i in range(len(s) - 1):
        if s[i] != s[i + 1] and not (i == 0 and s[i + 1] == "0"):
            opts.append(("transposed digits", int(s[:i] + s[i + 1] + s[i] + s[i + 2:])))
    # dropped digit (non-leading)
    if len(s) > 2:
        j = rng.randrange(1, len(s))
        opts.append(("dropped a digit", int(s[:j] + s[j + 1:])))
    # one digit off by one
    k = rng.randrange(len(s))
    d = (int(s[k]) + 1) % 10
    if not (k == 0 and d == 0):
        opts.append(("one digit misread", int(s[:k] + str(d) + s[k + 1:])))
    opts = [o for o in opts if o[1] != v_dollars and o[1] > 0]
    if not opts:
        return None
    return opts[rng.randrange(len(opts))]


def add_month(d, n):
    y, m, dd = map(int, d.split("-"))
    m0 = m - 1 + n
    y += m0 // 12
    m = m0 % 12 + 1
    dim = [31, 29 if (y % 4 == 0 and (y % 100 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return "%04d-%02d-%02d" % (y, m, min(dd, dim))


def swap_dm(d):
    y, m, dd = d.split("-")
    if int(dd) <= 12 and dd != m:
        return "%s-%s-%s" % (y, dd, m)
    return None


# ---------------------------------------------------------------- candidates
def candidates(t, rng):
    """Yield (error_class, description, mutate_fn). mutate_fn edits a deepcopy in place."""
    cands = []

    def add(cls, desc, fn):
        cands.append((cls, desc, fn))

    cos = t["change_orders"]
    shape = t["shape"]

    # ---- caps
    cap = clause(t, "billing_cap")
    if cap:
        v = cap["amount"]
        sl = digits_slip(v // 100, rng)
        if sl:
            add("misread_cap",
                "billing_cap.amount: correct %s, planted %s (%s)." % (usd(v), usd(sl[1] * 100), sl[0]),
                lambda x, n=sl[1] * 100: clause(x, "billing_cap").__setitem__("amount", n))
    for co in cos:
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_cap":
                nv = op["amount"]
                base = cap["amount"]
                add("misread_cap",
                    "Base billing_cap.amount: correct %s, planted %s (the %s change-order cap was applied as the base cap; the change order still lists it)." % (usd(base), usd(nv), co["id"]),
                    lambda x, n=nv: clause(x, "billing_cap").__setitem__("amount", n))
                prev = base
                for c2 in cos:
                    if c2 is co:
                        break
                    for o2 in c2["ops"]:
                        if o2["op"] == "set_cap":
                            prev = o2["amount"]
                add("misread_cap",
                    "%s set_cap amount: correct %s, planted %s (pre-change cap kept after the change order raised it)." % (co["id"], usd(nv), usd(prev)),
                    lambda x, ci=co["id"], oi=oi, n=prev: [o for c in x["change_orders"] if c["id"] == ci for o in [c["ops"][oi]]][0].__setitem__("amount", n))
                sl = digits_slip(nv // 100, rng)
                if sl:
                    add("misread_cap",
                        "%s set_cap amount: correct %s, planted %s (%s)." % (co["id"], usd(nv), usd(sl[1] * 100), sl[0]),
                        lambda x, ci=co["id"], oi=oi, n=sl[1] * 100: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("amount", n))

    # ---- milestones
    ms = clause(t, "milestones")
    if ms:
        items = ms["items"]
        if len(items) >= 2:
            pairs = [(i, j) for i in range(len(items)) for j in range(i + 1, len(items))
                     if items[i]["amount"] != items[j]["amount"]]
            if pairs:
                i, j = pairs[rng.randrange(len(pairs))]
                a, b = items[i], items[j]

                def f(x, i=i, j=j):
                    it = clause(x, "milestones")["items"]
                    it[i]["amount"], it[j]["amount"] = it[j]["amount"], it[i]["amount"]
                add("wrong_milestone_amount",
                    "milestones %s and %s amounts swapped: correct %s/%s, planted %s/%s (fee total still balances)." % (
                        a["id"], b["id"], usd(a["amount"]), usd(b["amount"]), usd(b["amount"]), usd(a["amount"])), f)
        k = rng.randrange(len(items))
        it = items[k]
        sl = digits_slip(it["amount"] // 100, rng)
        if sl:
            add("wrong_milestone_amount",
                "milestone %s amount: correct %s, planted %s (%s); milestones+holdback no longer equal the fee." % (
                    it["id"], usd(it["amount"]), usd(sl[1] * 100), sl[0]),
                lambda x, k=k, n=sl[1] * 100: clause(x, "milestones")["items"][k].__setitem__("amount", n))
        hb = clause(t, "holdback")
        if hb:
            lastk = len(items) - 1
            add("wrong_milestone_amount",
                "milestone %s amount: correct %s, planted %s (holdback %s folded into the last milestone but the holdback clause kept; milestones+holdback now exceed the fee)." % (
                    items[lastk]["id"], usd(items[lastk]["amount"]), usd(items[lastk]["amount"] + hb["amount"]), usd(hb["amount"])),
                lambda x, k=lastk, h=hb["amount"]: clause(x, "milestones")["items"][k].__setitem__(
                    "amount", clause(x, "milestones")["items"][k]["amount"] + h))
            add("wrong_milestone_amount",
                "milestone %s amount: correct %s, planted %s (holdback %s taken out of the first milestone as well as being held back separately; milestones+holdback fall short of the fee)." % (
                    items[0]["id"], usd(items[0]["amount"]), usd(items[0]["amount"] - hb["amount"]), usd(hb["amount"])),
                lambda x, h=hb["amount"]: clause(x, "milestones")["items"][0].__setitem__(
                    "amount", clause(x, "milestones")["items"][0]["amount"] - h))
    for co in cos:
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "rebaseline":
                base_items = {m["id"]: m for m in (ms["items"] if ms else [])}
                for c0 in cos:
                    for o0 in c0["ops"]:
                        if o0["op"] == "add_scope_fixed":
                            base_items.setdefault(o0["milestone"]["id"], o0["milestone"])
                for mi, m in enumerate(op["milestones"]):
                    if "amount" in m and m["id"] in base_items and base_items[m["id"]]["amount"] != m["amount"]:
                        old = base_items[m["id"]]["amount"]
                        add("wrong_milestone_amount",
                            "%s rebaseline milestone %s amount: correct %s, planted %s (pre-change amount kept after the re-baseline)." % (
                                co["id"], m["id"], usd(m["amount"]), usd(old)),
                            lambda x, ci=co["id"], oi=oi, mi=mi, n=old: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi]["milestones"][mi].__setitem__("amount", n))
                        break
            if op["op"] == "add_scope_fixed":
                mm = op["milestone"]
                sl = digits_slip(mm["amount"] // 100, rng)
                if sl:
                    add("wrong_milestone_amount",
                        "%s add_scope_fixed milestone %s amount: correct %s, planted %s (%s); fee_increase left unchanged so it no longer equals amount + holdback_increase." % (
                            co["id"], mm["id"], usd(mm["amount"]), usd(sl[1] * 100), sl[0]),
                        lambda x, ci=co["id"], oi=oi, n=sl[1] * 100: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi]["milestone"].__setitem__("amount", n))

    # ---- missed amendments
    for ci, co in enumerate(cos):
        add("missed_amendment",
            "change order %s (%d op(s), effective %s) left out entirely." % (co["id"], len(co["ops"]), co["effective_date"]),
            lambda x, ci=ci: x["change_orders"].pop(ci))
        if len(co["ops"]) >= 2:
            oi = rng.randrange(len(co["ops"]))
            add("missed_amendment",
                "%s: operation %d (%s) left out; other ops of the change order kept." % (co["id"], oi + 1, co["ops"][oi]["op"]),
                lambda x, ci=ci, oi=oi: x["change_orders"][ci]["ops"].pop(oi))

    # ---- effective dates
    for ci, co in enumerate(cos):
        eff, sg = co["effective_date"], co["signed_date"]
        if eff != sg:
            add("wrong_effective_date",
                "%s effective_date: correct %s, planted %s (signed date read as effective date)." % (co["id"], eff, sg),
                lambda x, ci=ci, n=sg: x["change_orders"][ci].__setitem__("effective_date", n))
        for dn, label in ((1, "one month late"), (-1, "one month early")):
            nv = add_month(eff, dn)
            if nv >= sg and nv != eff:
                add("wrong_effective_date",
                    "%s effective_date: correct %s, planted %s (%s)." % (co["id"], eff, nv, label),
                    lambda x, ci=ci, n=nv: x["change_orders"][ci].__setitem__("effective_date", n))
        sw = swap_dm(eff)
        if sw and sw >= sg:
            add("wrong_effective_date",
                "%s effective_date: correct %s, planted %s (day and month swapped, both valid dates)." % (co["id"], eff, sw),
                lambda x, ci=ci, n=sw: x["change_orders"][ci].__setitem__("effective_date", n))

    # ---- rates
    rc = clause(t, "rate_card")
    if rc and len(rc["rates"]) >= 2:
        rates = rc["rates"]
        k = rng.randrange(len(rates) - 1)
        a, b = rates[k], rates[k + 1]
        if a["rate"] != b["rate"]:
            add("wrong_rate",
                "rate_card %s: correct %s/hr, planted %s/hr (neighbouring role %s's rate read)." % (a["role"], usd(a["rate"]), usd(b["rate"]), b["role"]),
                lambda x, k=k, n=b["rate"]: clause(x, "rate_card")["rates"][k].__setitem__("rate", n))
    if rc:
        k = rng.randrange(len(rc["rates"]))
        r = rc["rates"][k]
        sl = digits_slip(r["rate"] // 100, rng)
        if sl:
            add("wrong_rate",
                "rate_card %s: correct %s/hr, planted %s/hr (%s)." % (r["role"], usd(r["rate"]), usd(sl[1] * 100), sl[0]),
                lambda x, k=k, n=sl[1] * 100: clause(x, "rate_card")["rates"][k].__setitem__("rate", n))
    for co in cos:
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_rate":
                # old rate = value in effect before this op in the answer key (approximation: previous op for role, else base)
                old = None
                if rc:
                    for r in rc["rates"]:
                        if r["role"] == op["role"]:
                            old = r["rate"]
                for c2 in cos:
                    for o2 in c2["ops"]:
                        if o2 is op:
                            break
                        if o2["op"] == "set_rate" and o2["role"] == op["role"] and c2["effective_date"] <= co["effective_date"]:
                            old = o2["rate"]
                    else:
                        continue
                    break
                if old is not None and old != op["rate"]:
                    add("wrong_rate",
                        "%s set_rate %s: correct %s/hr, planted %s/hr (old rate kept)." % (co["id"], op["role"], usd(op["rate"]), usd(old)),
                        lambda x, ci=co["id"], oi=oi, n=old: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("rate", n))
    rt = clause(t, "retainer")
    if rt:
        sl = digits_slip(rt["monthly_fee"] // 100, rng)
        if sl:
            add("wrong_rate",
                "retainer.monthly_fee: correct %s, planted %s (%s)." % (usd(rt["monthly_fee"]), usd(sl[1] * 100), sl[0]),
                lambda x, n=sl[1] * 100: clause(x, "retainer").__setitem__("monthly_fee", n))
    tu = clause(t, "true_up")
    if tu:
        sl = digits_slip(tu["overage_rate"] // 100, rng)
        if sl:
            add("wrong_rate",
                "true_up.overage_rate: correct %s/hr, planted %s/hr (%s)." % (usd(tu["overage_rate"]), usd(sl[1] * 100), sl[0]),
                lambda x, n=sl[1] * 100: clause(x, "true_up").__setitem__("overage_rate", n))
        if rt and rt["monthly_fee"] // 100 != tu["overage_rate"] // 100:
            pass
        for co in cos:
            for oi, op in enumerate(co["ops"]):
                if op["op"] == "set_overage_rate":
                    add("wrong_rate",
                        "%s set_overage_rate: correct %s/hr, planted %s/hr (old overage rate kept)." % (co["id"], usd(op["overage_rate"]), usd(tu["overage_rate"])),
                        lambda x, ci=co["id"], oi=oi, n=tu["overage_rate"]: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("overage_rate", n))
                if op["op"] == "set_retainer" and "monthly_fee" in op and rt:
                    add("wrong_rate",
                        "%s set_retainer monthly_fee: correct %s, planted %s (old monthly fee kept)." % (co["id"], usd(op["monthly_fee"]), usd(rt["monthly_fee"])),
                        lambda x, ci=co["id"], oi=oi, n=rt["monthly_fee"]: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("monthly_fee", n))

    # ---- hours / limits
    if rt:
        v = rt["included_hours_q"]
        if v % 4 == 0 and v >= 8:
            add("wrong_hours_or_limit",
                "retainer.included_hours_q: correct %d (= %d hours), planted %d (hours figure %d entered directly as quarter-hours)." % (v, v // 4, v // 4, v // 4),
                lambda x, n=v // 4: clause(x, "retainer").__setitem__("included_hours_q", n))
        add("wrong_hours_or_limit",
            "retainer.included_hours_q: correct %d (= %d hours), planted %d (quarter-hours value read as hours and multiplied by 4)." % (v, v // 4, v * 4),
            lambda x, n=v * 4: clause(x, "retainer").__setitem__("included_hours_q", n))
    ro = clause(t, "rollover")
    if ro and ro["mode"] == "limited":
        add("wrong_hours_or_limit",
            "rollover.limit_hours_q: correct %d, planted 0 (limit dropped, mode still 'limited')." % ro["limit_hours_q"],
            lambda x: clause(x, "rollover").__setitem__("limit_hours_q", 0))
        add("wrong_hours_or_limit",
            "rollover.limit_hours_q: correct %d (= %d hours), planted %d (hours read as quarter-hours)." % (ro["limit_hours_q"], ro["limit_hours_q"] // 4, ro["limit_hours_q"] // 4),
            lambda x, n=ro["limit_hours_q"] // 4: clause(x, "rollover").__setitem__("limit_hours_q", n))
    for co in cos:
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_rollover_limit":
                add("wrong_hours_or_limit",
                    "%s set_rollover_limit: correct %d, planted %d (quarter-hours read as hours and multiplied by 4)." % (co["id"], op["limit_hours_q"], op["limit_hours_q"] * 4),
                    lambda x, ci=co["id"], oi=oi, n=op["limit_hours_q"] * 4: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("limit_hours_q", n))
            if op["op"] == "set_retainer" and "included_hours_q" in op:
                v = op["included_hours_q"]
                add("wrong_hours_or_limit",
                    "%s set_retainer included_hours_q: correct %d, planted %d (old included hours kept)." % (co["id"], v, rt["included_hours_q"]),
                    lambda x, ci=co["id"], oi=oi, n=rt["included_hours_q"]: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("included_hours_q", n))

    # ---- precedence flags
    for co in cos:
        for oi, op in enumerate(co["ops"]):
            if op.get("locked"):
                add("precedence_flag_lost",
                    "%s op %d (%s): 'locked': true dropped." % (co["id"], oi + 1, op["op"]),
                    lambda x, ci=co["id"], oi=oi: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].pop("locked"))
            if op.get("overrides"):
                add("precedence_flag_lost",
                    "%s op %d (%s): 'overrides': '%s' dropped." % (co["id"], oi + 1, op["op"], op["overrides"]),
                    lambda x, ci=co["id"], oi=oi: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].pop("overrides"))
            if not op.get("locked") and not op.get("overrides"):
                add("precedence_flag_lost",
                    "%s op %d (%s): 'locked': true added where the contract has none." % (co["id"], oi + 1, op["op"]),
                    lambda x, ci=co["id"], oi=oi: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("locked", True))
                prior = [c["id"] for c in cos if c["id"] < co["id"]]
                if prior:
                    add("precedence_flag_lost",
                        "%s op %d (%s): 'overrides': '%s' added where the contract has none." % (co["id"], oi + 1, op["op"], prior[-1]),
                        lambda x, ci=co["id"], oi=oi, p=prior[-1]: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("overrides", p))

    # ---- judgment clauses
    js = [c for c in t["clauses"] if c["type"] == "judgment"]
    for j in js:
        add("judgment_clause_missed",
            "judgment clause %s (%s) left out." % (j["id"], j["kind"]),
            lambda x, jid=j["id"]: x["clauses"].__setitem__(slice(None), [c for c in x["clauses"] if not (c["type"] == "judgment" and c["id"] == jid)]))
    if not js:
        if shape == "fixed_price" and ms:
            m = ms["items"][rng.randrange(len(ms["items"]))]
            add("judgment_clause_missed",
                "judgment clause invented: substantial_completion on milestone %s from ordinary acceptance boilerplate; contract has none." % m["id"],
                lambda x, mid=m["id"]: x["clauses"].append({"type": "judgment", "id": "J1", "kind": "substantial_completion", "milestone": mid}))
        elif shape == "time_and_materials":
            add("judgment_clause_missed",
                "judgment clause invented: reasonable_overrun from ordinary 'reasonable efforts' boilerplate; contract has none.",
                lambda x: x["clauses"].append({"type": "judgment", "id": "J1", "kind": "reasonable_overrun"}))
        elif shape == "retainer":
            add("judgment_clause_missed",
                "judgment clause invented: discretionary_rollover from ordinary rollover wording; contract has none.",
                lambda x: x["clauses"].append({"type": "judgment", "id": "J1", "kind": "discretionary_rollover"}))

    # ---- rule variants
    if rt:
        flip = "advance" if rt["billing_timing"] == "arrears" else "arrears"
        add("wrong_rule_variant", "retainer.billing_timing: correct '%s', planted '%s'." % (rt["billing_timing"], flip),
            lambda x, n=flip: clause(x, "retainer").__setitem__("billing_timing", n))
    if tu:
        flip = "quarter_net" if tu["basis"] == "monthly_sum" else "monthly_sum"
        add("wrong_rule_variant", "true_up.basis: correct '%s', planted '%s'." % (tu["basis"], flip),
            lambda x, n=flip: clause(x, "true_up").__setitem__("basis", n))
    if ro:
        add("wrong_rule_variant", "rollover.expires_at_quarter_end: correct %s, planted %s." % (str(ro["expires_at_quarter_end"]).lower(), str(not ro["expires_at_quarter_end"]).lower()),
            lambda x: clause(x, "rollover").__setitem__("expires_at_quarter_end", not ro["expires_at_quarter_end"]))
        if ro["mode"] == "limited":
            add("wrong_rule_variant", "rollover.mode: correct 'limited' (limit %d), planted 'none' (limit field removed)." % ro["limit_hours_q"],
                lambda x: (clause(x, "rollover").__setitem__("mode", "none"), clause(x, "rollover").pop("limit_hours_q")))
        else:
            add("wrong_rule_variant", "rollover.mode: correct 'none', planted 'limited' (limit_hours_q set to the included hours %d)." % rt["included_hours_q"],
                lambda x, n=rt["included_hours_q"]: (clause(x, "rollover").__setitem__("mode", "limited"), clause(x, "rollover").__setitem__("limit_hours_q", n)))

    # ---- other
    if shape == "fixed_price":
        ft = clause(t, "fixed_fee")
        sl = digits_slip(ft["total"] // 100, rng)
        if sl:
            add("other", "fixed_fee.total: correct %s, planted %s (%s); milestones+holdback no longer equal the fee." % (usd(ft["total"]), usd(sl[1] * 100), sl[0]),
                lambda x, n=sl[1] * 100: clause(x, "fixed_fee").__setitem__("total", n))
        hb = clause(t, "holdback")
        if hb:
            add("other", "holdback.percent_bp: correct %d, planted %d (percent misread by a factor of ten; amount left at %s)." % (hb["percent_bp"], hb["percent_bp"] * 10 if hb["percent_bp"] < 1000 else hb["percent_bp"] // 10, usd(hb["amount"])),
                lambda x, n=(hb["percent_bp"] * 10 if hb["percent_bp"] < 1000 else hb["percent_bp"] // 10): clause(x, "holdback").__setitem__("percent_bp", n))
            add("other", "holdback clause left out although the contract withholds %s; fee total and milestones unchanged (milestones+holdback no longer equal the fee)." % usd(hb["amount"]),
                lambda x: x["clauses"].__setitem__(slice(None), [c for c in x["clauses"] if c["type"] != "holdback"]))
        else:
            add("other", "holdback clause invented (500 bp) from retention-style boilerplate; contract has none, milestones+holdback no longer equal the fee.",
                lambda x, f=ft["total"]: x["clauses"].append({"type": "holdback", "percent_bp": 500, "amount": f * 500 // 10000}))
        lc = clause(t, "late_delivery_credit")
        if lc:
            add("other", "late_delivery_credit.grace_days: correct %d, planted %d (weeks read as days or off by a unit)." % (lc["grace_days"], lc["grace_days"] * 7 if lc["grace_days"] < 10 else lc["grace_days"] // 7 or 1),
                lambda x, n=(lc["grace_days"] * 7 if lc["grace_days"] < 10 else lc["grace_days"] // 7 or 1): clause(x, "late_delivery_credit").__setitem__("grace_days", n))
            add("other", "late_delivery_credit.cap_bp and per_week_bp swapped: correct per_week %d / cap %d, planted per_week %d / cap %d." % (lc["per_week_bp"], lc["cap_bp"], lc["cap_bp"], lc["per_week_bp"]),
                lambda x: (clause(x, "late_delivery_credit").__setitem__("per_week_bp", lc["cap_bp"]), clause(x, "late_delivery_credit").__setitem__("cap_bp", lc["per_week_bp"])))
        ud = clause(t, "upfront_deposit")
        if ud:
            sl = digits_slip(ud["amount"] // 100, rng)
            if sl:
                add("other", "upfront_deposit.amount: correct %s, planted %s (%s)." % (usd(ud["amount"]), usd(sl[1] * 100), sl[0]),
                    lambda x, n=sl[1] * 100: clause(x, "upfront_deposit").__setitem__("amount", n))
        if ms:
            k = rng.randrange(len(ms["items"]))
            m = ms["items"][k]
            sw = swap_dm(m["target_date"])
            if sw:
                add("other", "milestone %s target_date: correct %s, planted %s (day and month swapped)." % (m["id"], m["target_date"], sw),
                    lambda x, k=k, n=sw: clause(x, "milestones")["items"][k].__setitem__("target_date", n))
            nv = add_month(m["target_date"], 1)
            add("other", "milestone %s target_date: correct %s, planted %s (one month late)." % (m["id"], m["target_date"], nv),
                lambda x, k=k, n=nv: clause(x, "milestones")["items"][k].__setitem__("target_date", n))
            if len(ms["items"]) >= 2:
                a, b = ms["items"][0], ms["items"][1]
                add("other", "milestones %s and %s target_dates swapped: correct %s/%s, planted %s/%s." % (a["id"], b["id"], a["target_date"], b["target_date"], b["target_date"], a["target_date"]),
                    lambda x: (clause(x, "milestones")["items"][0].__setitem__("target_date", b["target_date"]), clause(x, "milestones")["items"][1].__setitem__("target_date", a["target_date"])))
        for co in cos:
            for oi, op in enumerate(co["ops"]):
                if op["op"] == "add_scope_fixed" and op["holdback_increase"]:
                    add("other", "%s add_scope_fixed: holdback_increase %s read as 0 and fee_increase kept at %s (new milestone's holdback lost)." % (co["id"], usd(op["holdback_increase"]), usd(op["fee_increase"])),
                        lambda x, ci=co["id"], oi=oi: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("holdback_increase", 0))
    if shape == "time_and_materials" and rc:
        k = rng.randrange(len(rc["rates"]))
        r = rc["rates"][k]
        add("other", "rate_card role '%s' dropped from the rate card (rate %s/hr)." % (r["role"], usd(r["rate"])),
            lambda x, k=k: clause(x, "rate_card")["rates"].pop(k))
        if len(rc["rates"]) >= 2:
            a, b = rc["rates"][0], rc["rates"][1]
            if a["rate"] != b["rate"]:
                add("other", "rate_card roles '%s' and '%s' have their rates swapped (role labels mismatched): correct %s/%s, planted %s/%s." % (
                    a["role"], b["role"], usd(a["rate"]), usd(b["rate"]), usd(b["rate"]), usd(a["rate"])),
                    lambda x: (clause(x, "rate_card")["rates"][0].__setitem__("rate", b["rate"]), clause(x, "rate_card")["rates"][1].__setitem__("rate", a["rate"])))
    if shape == "retainer":
        ae = clause(t, "annual_escalator")
        if ae:
            add("other", "annual_escalator clause left out (was %d bp)." % ae["percent_bp"],
                lambda x: x["clauses"].__setitem__(slice(None), [c for c in x["clauses"] if c["type"] != "annual_escalator"]))
            add("other", "annual_escalator.percent_bp: correct %d, planted %d (percent read as basis points)." % (ae["percent_bp"], ae["percent_bp"] // 100),
                lambda x, n=ae["percent_bp"] // 100: clause(x, "annual_escalator").__setitem__("percent_bp", n))
        else:
            add("other", "annual_escalator clause invented (300 bp) from a generic price-review sentence; contract has none.",
                lambda x: x["clauses"].append({"type": "annual_escalator", "percent_bp": 300}))
    # extend_term / dates (all shapes)
    for co in cos:
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "extend_term":
                nv = add_month(op["end_date"], -1)
                add("other", "%s extend_term end_date: correct %s, planted %s (one month early)." % (co["id"], op["end_date"], nv),
                    lambda x, ci=co["id"], oi=oi, n=nv: [c for c in x["change_orders"] if c["id"] == ci][0]["ops"][oi].__setitem__("end_date", n))
                add("other", "base end_date: correct %s, planted %s (extended end date from %s applied to the base contract)." % (t["end_date"], op["end_date"], co["id"]),
                    lambda x, n=op["end_date"]: x.__setitem__("end_date", n))
    sw = swap_dm(t["start_date"])
    if sw:
        add("other", "start_date: correct %s, planted %s (day and month swapped)." % (t["start_date"], sw),
            lambda x, n=sw: x.__setitem__("start_date", n))
    nv = add_month(t["end_date"], 1)
    add("other", "end_date: correct %s, planted %s (one month late)." % (t["end_date"], nv),
        lambda x, n=nv: x.__setitem__("end_date", n))
    return [c for c in cands if c[2] is not None]


def run():
    rng_global = random.Random(SEED)
    plans = []
    for p in sorted(glob.glob(os.path.join(CONTRACTS, "*", "meta.json"))):
        meta = json.load(open(p))
        if meta.get("library_status") != "in_library":
            continue
        d = os.path.dirname(p)
        terms = json.load(open(os.path.join(d, "terms.json")))
        rng = random.Random("%s-%s" % (SEED, meta["contract_id"]))
        by_class = {}
        for cls, desc, fn in candidates(terms, rng):
            by_class.setdefault(cls, []).append((desc, fn))
        plans.append((meta, terms, by_class))

    counts = {c: 0 for c in CLASSES}
    shape_counts = {}
    order = sorted(range(len(plans)), key=lambda i: (len(plans[i][2]), plans[i][0]["contract_id"]))
    chosen = {}
    for i in order:
        meta, terms, by_class = plans[i]
        rng = random.Random("pick-%s-%s" % (SEED, meta["contract_id"]))
        avail = [c for c in by_class if counts[c] < CLASS_CAP]
        picks = []
        while avail and len(picks) < MAX_PER_CONTRACT and sum(counts.values()) < TOTAL_MAX:
            m = min(counts[c] for c in avail)
            lowest = [c for c in avail if counts[c] == m]
            c = lowest[rng.randrange(len(lowest))]
            lst = by_class[c]
            # 'other' preferred slightly: nothing special; keep balance
            picks.append((c,) + lst[rng.randrange(len(lst))])
            counts[c] += 1
            avail.remove(c)
        chosen[i] = picks

    records = []
    for i, (meta, terms, by_class) in enumerate(plans):
        for cls, desc, fn in chosen[i]:
            planted = copy.deepcopy(terms)
            fn(planted)
            assert planted != terms, (meta["contract_id"], desc)
            assert planted["schema"] == "terms/1"
            records.append({"contract_id": meta["contract_id"], "partition": meta["partition"],
                            "shape": meta["shape"], "error_class": cls, "layer": "extraction",
                            "description": desc, "planted_by": PLANTER, "terms": planted})
    records.sort(key=lambda r: (r["contract_id"], r["error_class"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        for n, r in enumerate(records, 1):
            out = {"plant_id": "X-%04d" % n}
            out.update(r)
            f.write(json.dumps(out, sort_keys=False) + "\n")
    by = {}
    for r in records:
        by.setdefault((r["shape"], r["error_class"]), 0)
        by[(r["shape"], r["error_class"])] += 1
    print(len(records), "records")
    for cl in CLASSES:
        print(cl, sum(v for (s, c), v in by.items() if c == cl),
              {s: v for (s, c), v in sorted(by.items()) if c == cl})
    for s in sorted({r["shape"] for r in records}):
        print(s, sum(1 for r in records if r["shape"] == s))


if __name__ == "__main__":
    run()
