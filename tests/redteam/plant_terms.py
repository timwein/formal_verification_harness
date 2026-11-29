#!/usr/bin/env python3
"""Plant realistic extraction misreadings into in-library contracts' terms.

Deterministic (seeded), standard library only. Writes data/v1/redteam/planted_terms.jsonl.
Run: .venv/bin/python tests/redteam/plant_terms.py
"""
import copy, json, os, random, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA = os.path.join(ROOT, "data", "v1")
OUT = os.path.join(DATA, "redteam", "planted_terms.jsonl")
SEED = 7719
PLANTER = "isolated extraction-error planter (Claude Sonnet, separate context)"
MAX_PER_CONTRACT = 4
CLASSES = ["misread_cap", "wrong_milestone_amount", "missed_amendment", "missed_provision",
           "wrong_effective_date", "wrong_rate", "amendment_applied_to_base", "wrong_hours",
           "wrong_percentage", "precedence_flag_lost", "wrong_option", "wrong_date",
           "judgment_clause_lost", "other"]


# ---------- helpers ----------
def usd(c):
    return "$%s" % format(c / 100, ",.2f").rstrip("0").rstrip(".") if c % 100 else "$%s" % format(c // 100, ",")

def qh(q):
    return "%s quarter-hours (%s h)" % (q, q / 4)

def clause(t, typ):
    for c in t["clauses"]:
        if c["type"] == typ:
            return c
    return None

def transpose(n, rng):
    """Swap two adjacent differing digits of n (returns a different int)."""
    s = str(n)
    idx = [i for i in range(len(s) - 1) if s[i] != s[i + 1] and not (i == 0 and s[1] == "0")]
    if not idx:
        return None
    i = rng.choice(idx)
    s = s[:i] + s[i + 1] + s[i] + s[i + 2:]
    return int(s)

def drop_digit(n):
    """Drop a trailing digit (a zero dropped from a figure ending in 0)."""
    return n // 10 if n >= 100 else None

def swap_md(d):
    y, m, dd = d.split("-")
    if int(dd) <= 12 and dd != m:
        return "%s-%s-%s" % (y, dd, m)
    return None

def shift_year(d, k):
    y, m, dd = d.split("-")
    if m == "02" and dd == "29":
        dd = "28"
    return "%04d-%s-%s" % (int(y) + k, m, dd)

def shift_month(d, k):
    y, m, dd = d.split("-")
    mm = int(m) - 1 + k
    return "%04d-%02d-%s" % (int(y) + mm // 12, mm % 12 + 1, dd if int(dd) <= 28 else "28")

def consistent(t):
    """Fixed-price internal consistency: base milestones+holdback==fee; CO arithmetic."""
    ff, ms = clause(t, "fixed_fee"), clause(t, "milestones")
    if not ff or not ms:
        return True
    hb = clause(t, "holdback")
    if sum(m["amount"] for m in ms["items"]) + (hb["amount"] if hb else 0) != ff["total"]:
        return False
    if hb and hb["percent_bp"] * ff["total"] != hb["amount"] * 10000 and \
            abs(hb["percent_bp"] * ff["total"] - hb["amount"] * 10000) > 5000:
        return False
    cur = {m["id"]: m["amount"] for m in ms["items"]}
    for co in t["change_orders"]:
        for op in co["ops"]:
            if op["op"] == "add_scope_fixed":
                if op["fee_increase"] != op["milestone"]["amount"] + op["holdback_increase"]:
                    return False
                cur[op["milestone"]["id"]] = op["milestone"]["amount"]
            elif op["op"] == "rebaseline":
                ids = [m for m in op["milestones"] if "amount" in m]
                if ids and sum(m["amount"] for m in ids) != sum(cur.get(m["id"], 0) for m in ids):
                    return False
                for m in ids:
                    cur[m["id"]] = m["amount"]
    return True


class Ctx:
    def __init__(self, t, rng):
        self.t, self.rng = t, rng
        self.out = {}  # class -> list of (desc, terms)

    def add(self, cls, desc, mut):
        n = copy.deepcopy(self.t)
        mut(n)
        assert n != self.t, (cls, desc)
        assert set(n.keys()) == set(self.t.keys())
        sfx = ""
        if consistent(self.t) and not consistent(n):
            sfx = " The planted terms are internally inconsistent (milestone/holdback/fee arithmetic no longer balances)."
        elif consistent(n) and "fixed_fee" in [c["type"] for c in n["clauses"]]:
            sfx = " The planted terms remain self-consistent."
        elif n["shape"] != "fixed_price":
            sfx = " The planted terms remain self-consistent (nothing in them contradicts itself)."
        self.out.setdefault(cls, []).append((desc + sfx, n))


# ---------- candidate generators ----------
def gen(t, rng):
    X = Ctx(t, rng)
    shape = t["shape"]
    cos = t["change_orders"]
    ms = clause(t, "milestones")
    ff = clause(t, "fixed_fee")
    hb = clause(t, "holdback")
    rc = clause(t, "rate_card")
    cap = clause(t, "billing_cap")
    rt = clause(t, "retainer")
    ro = clause(t, "rollover")
    tu = clause(t, "true_up")
    jd = [c for c in t["clauses"] if c["type"] == "judgment"]

    def C(n, typ):
        return clause(n, typ)

    # ---- misread_cap
    if cap:
        v = cap["amount"]
        alts = []
        tr = transpose(v, rng)
        if tr: alts.append(("digits transposed", tr))
        dd = drop_digit(v)
        if dd: alts.append(("a trailing digit dropped", dd))
        for lab, nv in alts[:2]:
            X.add("misread_cap", "billing_cap.amount: correct %s, planted %s (%s)." % (usd(v), usd(nv), lab),
                  lambda n, nv=nv: C(n, "billing_cap").__setitem__("amount", nv))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_cap" and cap:
                nv = cap["amount"]
                if nv != op["amount"]:
                    X.add("misread_cap", "%s set_cap.amount: correct %s, planted %s (the original cap figure carried into the change order)." % (co["id"], usd(op["amount"]), usd(nv)),
                          lambda n, ci=ci, oi=oi, nv=nv: n["change_orders"][ci]["ops"][oi].__setitem__("amount", nv))
                tr = transpose(op["amount"], rng)
                if tr:
                    X.add("misread_cap", "%s set_cap.amount: correct %s, planted %s (digits transposed)." % (co["id"], usd(op["amount"]), usd(tr)),
                          lambda n, ci=ci, oi=oi, tr=tr: n["change_orders"][ci]["ops"][oi].__setitem__("amount", tr))

    # ---- wrong_milestone_amount
    if ms:
        items = ms["items"]
        i = rng.randrange(len(items))
        tr = transpose(items[i]["amount"], rng)
        if tr:
            X.add("wrong_milestone_amount", "milestone %s amount: correct %s, planted %s (digits transposed)." % (items[i]["id"], usd(items[i]["amount"]), usd(tr)),
                  lambda n, i=i, tr=tr: C(n, "milestones")["items"][i].__setitem__("amount", tr))
        pairs = [(a, b) for a in range(len(items)) for b in range(a + 1, len(items)) if items[a]["amount"] != items[b]["amount"]]
        if pairs:
            a, b = rng.choice(pairs)
            def sw(n, a=a, b=b):
                it = C(n, "milestones")["items"]
                it[a]["amount"], it[b]["amount"] = it[b]["amount"], it[a]["amount"]
            X.add("wrong_milestone_amount", "milestone amounts of %s (%s) and %s (%s) swapped." % (items[a]["id"], usd(items[a]["amount"]), items[b]["id"], usd(items[b]["amount"])), sw)
        j = rng.choice([k for k in range(len(items)) if k != i] or [0])
        if items[j]["amount"] != items[i]["amount"]:
            X.add("wrong_milestone_amount", "milestone %s amount: correct %s, planted %s (the amount from the %s row copied; %s itself unchanged)." % (items[i]["id"], usd(items[i]["amount"]), usd(items[j]["amount"]), items[j]["id"], items[j]["id"]),
                  lambda n, i=i, j=j: C(n, "milestones")["items"][i].__setitem__("amount", items[j]["amount"]))
        for ci, co in enumerate(cos):
            for oi, op in enumerate(co["ops"]):
                if op["op"] == "add_scope_fixed":
                    nv = transpose(op["milestone"]["amount"], rng)
                    if nv:
                        X.add("wrong_milestone_amount", "%s add_scope_fixed milestone %s amount: correct %s, planted %s (digits transposed); fee_increase left as written." % (co["id"], op["milestone"]["id"], usd(op["milestone"]["amount"]), usd(nv)),
                              lambda n, ci=ci, oi=oi, nv=nv: n["change_orders"][ci]["ops"][oi]["milestone"].__setitem__("amount", nv))
                if op["op"] == "rebaseline":
                    for mi, m in enumerate(op["milestones"]):
                        if "amount" in m and transpose(m["amount"], rng):
                            nv = transpose(m["amount"], rng)
                            X.add("wrong_milestone_amount", "%s rebaseline amount for %s: correct %s, planted %s (digits transposed)." % (co["id"], m["id"], usd(m["amount"]), usd(nv)),
                                  lambda n, ci=ci, oi=oi, mi=mi, nv=nv: n["change_orders"][ci]["ops"][oi]["milestones"][mi].__setitem__("amount", nv))
                            break

    # ---- missed_amendment
    for ci, co in enumerate(cos):
        X.add("missed_amendment", "change order %s (%s) left out entirely (%d op(s))%s." % (co["id"], ", ".join(o["op"] for o in co["ops"]), len(co["ops"]),
              "; later change orders keep their ids so the numbering has a gap" if ci < len(cos) - 1 else ""),
              lambda n, ci=ci: n["change_orders"].pop(ci))

    # ---- missed_provision
    for ci, co in enumerate(cos):
        if len(co["ops"]) >= 2:
            oi = rng.randrange(len(co["ops"]))
            op = co["ops"][oi]
            X.add("missed_provision", "%s: the %s provision (%s) is omitted; the other %d provision(s) kept." % (co["id"], op["op"], summarize(op), len(co["ops"]) - 1),
                  lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"].pop(oi))

    # ---- wrong_effective_date
    for ci, co in enumerate(cos):
        s, e = co["signed_date"], co["effective_date"]
        cands = []
        if s != e: cands.append(("the signed date used instead", s))
        if swap_md(e): cands.append(("month and day swapped", swap_md(e)))
        cands.append(("year off by one", shift_year(e, -1)))
        cands.append(("one month later", shift_month(e, 1)))
        lab, nv = rng.choice(cands)
        if nv < s:
            lab += "; effective date now precedes signed date"
        X.add("wrong_effective_date", "%s effective_date: correct %s, planted %s (%s)." % (co["id"], e, nv, lab),
              lambda n, ci=ci, nv=nv: n["change_orders"][ci].__setitem__("effective_date", nv))

    # ---- wrong_rate
    if rc and len(rc["rates"]) >= 2:
        r = rc["rates"]
        a, b = 0, len(r) - 1
        if r[a]["rate"] != r[b]["rate"]:
            def sw(n):
                rr = C(n, "rate_card")["rates"]
                rr[a]["rate"], rr[b]["rate"] = rr[b]["rate"], rr[a]["rate"]
            X.add("wrong_rate", "rate_card rates of %s (%s/h) and %s (%s/h) swapped between the two roles." % (r[a]["role"], usd(r[a]["rate"]), r[b]["role"], usd(r[b]["rate"])), sw)
    if rc:
        i = rng.randrange(len(rc["rates"]))
        v = rc["rates"][i]["rate"]
        nv = v + 2500 if v < 30000 else v - 2500
        X.add("wrong_rate", "rate_card role %s: correct %s/h, planted %s/h (a neighbouring rate-table figure read)." % (rc["rates"][i]["role"], usd(v), usd(nv)),
              lambda n, i=i, nv=nv: C(n, "rate_card")["rates"][i].__setitem__("rate", nv))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_rate":
                base = {x["role"]: x["rate"] for x in rc["rates"]} if rc else {}
                nv = base.get(op["role"], op["rate"] + 1000)
                if nv == op["rate"]: nv = op["rate"] + 1000
                X.add("wrong_rate", "%s set_rate for %s: correct %s/h, planted %s/h (%s)." % (co["id"], op["role"], usd(op["rate"]), usd(nv), "old rate repeated" if op["role"] in base else "figure off by $10"),
                      lambda n, ci=ci, oi=oi, nv=nv: n["change_orders"][ci]["ops"][oi].__setitem__("rate", nv))
                break
    if rt:
        v = rt["monthly_fee"]
        tr = transpose(v, rng)
        if tr:
            X.add("wrong_rate", "retainer.monthly_fee: correct %s, planted %s (digits transposed)." % (usd(v), usd(tr)),
                  lambda n, tr=tr: C(n, "retainer").__setitem__("monthly_fee", tr))
    if tu:
        v = tu["overage_rate"]
        X.add("wrong_rate", "true_up.overage_rate: correct %s/h, planted %s/h (the rate for a different tier read)." % (usd(v), usd(v + 2500)),
              lambda n, v=v: C(n, "true_up").__setitem__("overage_rate", v + 2500))
        if rt and rt["included_hours_q"]:
            eff = rt["monthly_fee"] * 4 // rt["included_hours_q"]
            if eff % 100 == 0 and eff != v:
                X.add("wrong_rate", "true_up.overage_rate: correct %s/h, planted %s/h (the effective in-retainer hourly rate, monthly fee / included hours, used as the overage rate)." % (usd(v), usd(eff)),
                      lambda n, eff=eff: C(n, "true_up").__setitem__("overage_rate", eff))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_overage_rate":
                X.add("wrong_rate", "%s set_overage_rate: correct %s/h, planted %s/h (digits transposed or original rate repeated)." % (co["id"], usd(op["overage_rate"]), usd(tu["overage_rate"] if tu and tu["overage_rate"] != op["overage_rate"] else op["overage_rate"] + 1000)),
                      lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("overage_rate", tu["overage_rate"] if tu and tu["overage_rate"] != op["overage_rate"] else op["overage_rate"] + 1000))
            if op["op"] == "set_retainer" and "monthly_fee" in op:
                tr = transpose(op["monthly_fee"], rng)
                if tr:
                    X.add("wrong_rate", "%s set_retainer.monthly_fee: correct %s, planted %s (digits transposed)." % (co["id"], usd(op["monthly_fee"]), usd(tr)),
                          lambda n, ci=ci, oi=oi, tr=tr: n["change_orders"][ci]["ops"][oi].__setitem__("monthly_fee", tr))

    # ---- amendment_applied_to_base
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            keep = rng.random() < 0.5
            tag = "change order kept as well" if keep else "change order dropped"
            def finish(n, ci=ci, keep=keep, oi=oi):
                if keep:
                    return
                n["change_orders"][ci]["ops"].pop(oi)
                if not n["change_orders"][ci]["ops"]:
                    n["change_orders"].pop(ci)
            o = op["op"]
            mutb = None
            if o == "set_rate" and rc:
                for ri, r in enumerate(rc["rates"]):
                    if r["role"] == op["role"] and r["rate"] != op["rate"]:
                        mutb = lambda n, ri=ri, op=op: C(n, "rate_card")["rates"][ri].__setitem__("rate", op["rate"])
                        desc = "rate for %s in the original rate_card changed from %s/h to %s/h (%s's new rate)" % (op["role"], usd(r["rate"]), usd(op["rate"]), co["id"])
            elif o == "set_cap" and cap and cap["amount"] != op["amount"]:
                mutb = lambda n, op=op: C(n, "billing_cap").__setitem__("amount", op["amount"])
                desc = "original billing_cap changed from %s to %s (%s's new cap)" % (usd(cap["amount"]), usd(op["amount"]), co["id"])
            elif o == "extend_term" and op["end_date"] != t["end_date"]:
                mutb = lambda n, op=op: n.__setitem__("end_date", op["end_date"])
                desc = "agreement end_date changed from %s to %s (%s's extension)" % (t["end_date"], op["end_date"], co["id"])
            elif o == "set_retainer" and rt:
                if "monthly_fee" in op and op["monthly_fee"] != rt["monthly_fee"]:
                    mutb = lambda n, op=op: C(n, "retainer").__setitem__("monthly_fee", op["monthly_fee"])
                    desc = "original retainer.monthly_fee changed from %s to %s (%s's new fee)" % (usd(rt["monthly_fee"]), usd(op["monthly_fee"]), co["id"])
                elif "included_hours_q" in op and op["included_hours_q"] != rt["included_hours_q"]:
                    mutb = lambda n, op=op: C(n, "retainer").__setitem__("included_hours_q", op["included_hours_q"])
                    desc = "original retainer.included_hours_q changed from %s to %s (%s)" % (rt["included_hours_q"], op["included_hours_q"], co["id"])
            elif o == "set_overage_rate" and tu and tu["overage_rate"] != op["overage_rate"]:
                mutb = lambda n, op=op: C(n, "true_up").__setitem__("overage_rate", op["overage_rate"])
                desc = "original true_up.overage_rate changed from %s/h to %s/h (%s)" % (usd(tu["overage_rate"]), usd(op["overage_rate"]), co["id"])
            elif o == "set_rollover_limit" and ro and ro.get("limit_hours_q") != op["limit_hours_q"] and "limit_hours_q" in ro:
                mutb = lambda n, op=op: C(n, "rollover").__setitem__("limit_hours_q", op["limit_hours_q"])
                desc = "original rollover.limit_hours_q changed from %s to %s (%s)" % (ro["limit_hours_q"], op["limit_hours_q"], co["id"])
            elif o == "rebaseline" and ms:
                m0 = op["milestones"][0]
                for mi, it in enumerate(ms["items"]):
                    if it["id"] == m0["id"]:
                        fld = "target_date" if "target_date" in m0 else "amount"
                        if fld in m0 and it[fld] != m0[fld]:
                            mutb = lambda n, mi=mi, fld=fld, m0=m0: C(n, "milestones")["items"][mi].__setitem__(fld, m0[fld])
                            desc = "original milestone %s %s changed from %s to %s (%s's rebaseline)" % (it["id"], fld, it[fld], m0[fld], co["id"])
            if mutb:
                def mut(n, mutb=mutb, finish=finish):
                    mutb(n); finish(n)
                X.add("amendment_applied_to_base", desc + "; " + tag + ". Amendment written into the base clause as if always in force" + (", so the change order is applied twice." if keep else ", so the history of the change is lost."), mut)
                break

    # ---- wrong_hours
    if rt:
        v = rt["included_hours_q"]
        if v % 4 == 0:
            X.add("wrong_hours", "retainer.included_hours_q: correct %s (%s), planted %s (hours recorded where quarter-hours are expected)." % (v, qh(v).split("(")[1].rstrip(")"), v // 4),
                  lambda n, v=v: C(n, "retainer").__setitem__("included_hours_q", v // 4))
    if ro and "limit_hours_q" in ro:
        v = ro["limit_hours_q"]
        X.add("wrong_hours", "rollover.limit_hours_q: correct %s, planted %s (the retainer's included hours read as the carry-forward limit)." % (v, rt["included_hours_q"]) if rt["included_hours_q"] != v else "rollover.limit_hours_q: correct %s, planted %s (hours recorded where quarter-hours are expected)." % (v, v // 4),
              lambda n, v=v: C(n, "rollover").__setitem__("limit_hours_q", rt["included_hours_q"] if rt["included_hours_q"] != v else v // 4))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "set_rollover_limit":
                X.add("wrong_hours", "%s set_rollover_limit: correct %s, planted %s (hours recorded where quarter-hours are expected)." % (co["id"], op["limit_hours_q"], op["limit_hours_q"] // 4),
                      lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("limit_hours_q", op["limit_hours_q"] // 4))
            if op["op"] == "set_retainer" and "included_hours_q" in op:
                v = op["included_hours_q"]
                tr = transpose(v, rng)
                if tr:
                    X.add("wrong_hours", "%s set_retainer.included_hours_q: correct %s, planted %s (digits transposed)." % (co["id"], v, tr),
                          lambda n, ci=ci, oi=oi, tr=tr: n["change_orders"][ci]["ops"][oi].__setitem__("included_hours_q", tr))

    # ---- wrong_percentage
    if hb:
        p, a = hb["percent_bp"], hb["amount"]
        np_ = p * 2 if p <= 750 else p // 2
        X.add("wrong_percentage", "holdback.percent_bp: correct %s (%.1f%%), planted %s (%.1f%%); holdback amount left at %s so percentage and amount disagree." % (p, p / 100, np_, np_ / 100, usd(a)),
              lambda n, np_=np_: C(n, "holdback").__setitem__("percent_bp", np_))
        na = ff["total"] * np_ // 10000
        def both(n, np_=np_, na=na):
            C(n, "holdback")["percent_bp"] = np_
            C(n, "holdback")["amount"] = na
        X.add("wrong_percentage", "holdback percent_bp %s -> %s and amount recomputed %s -> %s, but the milestone amounts are not re-balanced." % (p, np_, usd(a), usd(na)), both)
        X.add("wrong_percentage", "holdback.amount: correct %s, planted %s (percentage left at %s%%, amount mis-computed on the wrong base)." % (usd(a), usd(a + ff["total"] // 100), p / 100),
              lambda n, a=a: C(n, "holdback").__setitem__("amount", a + ff["total"] // 100))

    # ---- precedence_flag_lost
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            for f in ("locked", "overrides"):
                if f in op:
                    X.add("precedence_flag_lost", "%s %s op: the %s flag (%s) is dropped." % (co["id"], op["op"], f, op[f]),
                          lambda n, ci=ci, oi=oi, f=f: n["change_orders"][ci]["ops"][oi].pop(f))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if "locked" not in op and op["op"] in ("set_rate", "set_cap", "set_retainer", "set_overage_rate", "set_rollover_limit", "extend_term", "rebaseline"):
                X.add("precedence_flag_lost", "%s %s op: a locked flag is added that the contract does not have." % (co["id"], op["op"]),
                      lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("locked", True))
                break
        else:
            continue
        break
    for ci, co in enumerate(cos):
        if ci > 0:
            for oi, op in enumerate(co["ops"]):
                if "overrides" not in op and op["op"] in ("set_rate", "set_cap", "set_retainer", "set_overage_rate", "set_rollover_limit", "extend_term"):
                    X.add("precedence_flag_lost", "%s %s op: an overrides=%s flag is added that the contract does not have." % (co["id"], op["op"], cos[ci - 1]["id"]),
                          lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("overrides", cos[ci - 1]["id"]))
                    break

    # ---- wrong_option
    if rt:
        o2 = "advance" if rt["billing_timing"] == "arrears" else "arrears"
        X.add("wrong_option", "retainer.billing_timing: correct %s, planted %s." % (rt["billing_timing"], o2),
              lambda n, o2=o2: C(n, "retainer").__setitem__("billing_timing", o2))
    if tu:
        b2 = "quarter_net" if tu["basis"] == "monthly_sum" else "monthly_sum"
        X.add("wrong_option", "true_up.basis: correct %s, planted %s." % (tu["basis"], b2),
              lambda n, b2=b2: C(n, "true_up").__setitem__("basis", b2))
    if ro:
        if ro["mode"] == "limited":
            X.add("wrong_option", "rollover.expires_at_quarter_end: correct %s, planted %s." % (ro["expires_at_quarter_end"], not ro["expires_at_quarter_end"]),
                  lambda n: C(n, "rollover").__setitem__("expires_at_quarter_end", not ro["expires_at_quarter_end"]))
            def tonone(n):
                c = C(n, "rollover"); c["mode"] = "none"; c.pop("limit_hours_q", None)
            X.add("wrong_option", "rollover.mode: correct limited (limit %s q-h), planted none (limit removed)." % ro["limit_hours_q"], tonone)
        else:
            def tolim(n):
                c = C(n, "rollover"); c["mode"] = "limited"; c["limit_hours_q"] = rt["included_hours_q"]
            X.add("wrong_option", "rollover.mode: correct none, planted limited (limit_hours_q %s invented from included hours)." % rt["included_hours_q"], tolim)

    # ---- wrong_date
    if ms:
        i = rng.randrange(len(ms["items"]))
        d = ms["items"][i]["target_date"]
        nv = swap_md(d) or shift_month(d, 1)
        X.add("wrong_date", "milestone %s target_date: correct %s, planted %s." % (ms["items"][i]["id"], d, nv),
              lambda n, i=i, nv=nv: C(n, "milestones")["items"][i].__setitem__("target_date", nv))
    X.add("wrong_date", "end_date: correct %s, planted %s (year off)." % (t["end_date"], shift_year(t["end_date"], -1)),
          lambda n: n.__setitem__("end_date", shift_year(t["end_date"], -1)))
    X.add("wrong_date", "start_date: correct %s, planted %s (the agreement date %s used)." % (t["start_date"], t["agreement_date"], t["agreement_date"]) if t["start_date"] != t["agreement_date"] else "start_date: one month later.",
          lambda n: n.__setitem__("start_date", t["agreement_date"] if t["start_date"] != t["agreement_date"] else shift_month(t["start_date"], 1)))
    sw = swap_md(t["agreement_date"])
    if sw:
        X.add("wrong_date", "agreement_date: correct %s, planted %s (month and day swapped)." % (t["agreement_date"], sw),
              lambda n, sw=sw: n.__setitem__("agreement_date", sw))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "extend_term":
                nv = shift_month(op["end_date"], -1)
                X.add("wrong_date", "%s extend_term.end_date: correct %s, planted %s (one month early)." % (co["id"], op["end_date"], nv),
                      lambda n, ci=ci, oi=oi, nv=nv: n["change_orders"][ci]["ops"][oi].__setitem__("end_date", nv))
            if op["op"] == "rebaseline":
                for mi, m in enumerate(op["milestones"]):
                    if "target_date" in m:
                        nv = swap_md(m["target_date"]) or shift_month(m["target_date"], 1)
                        X.add("wrong_date", "%s rebaseline target_date for %s: correct %s, planted %s." % (co["id"], m["id"], m["target_date"], nv),
                              lambda n, ci=ci, oi=oi, mi=mi, nv=nv: n["change_orders"][ci]["ops"][oi]["milestones"][mi].__setitem__("target_date", nv))
                        break

    # ---- judgment_clause_lost
    if jd:
        j = jd[0]
        X.add("judgment_clause_lost", "judgment clause %s (%s%s) dropped." % (j["id"], j["kind"], ", milestone " + j["milestone"] if "milestone" in j else ""),
              lambda n: n["clauses"].remove(j))
    else:
        if shape == "fixed_price" and ms:
            m = ms["items"][-1]["id"]
            X.add("judgment_clause_lost", "judgment clause J1 (substantial_completion on %s) added; the contract has no judgment clause." % m,
                  lambda n, m=m: n["clauses"].append({"type": "judgment", "id": "J1", "kind": "substantial_completion", "milestone": m}))
        elif shape == "time_and_materials":
            X.add("judgment_clause_lost", "judgment clause J1 (reasonable_overrun) added; the contract has no judgment clause.",
                  lambda n: n["clauses"].append({"type": "judgment", "id": "J1", "kind": "reasonable_overrun"}))
        elif shape == "retainer":
            X.add("judgment_clause_lost", "judgment clause J1 (discretionary_rollover) added; the contract has no judgment clause.",
                  lambda n: n["clauses"].append({"type": "judgment", "id": "J1", "kind": "discretionary_rollover"}))
    if jd and jd[0]["kind"] == "substantial_completion" and ms:
        others = [m["id"] for m in ms["items"] if m["id"] != jd[0]["milestone"]]
        if others:
            X.add("other", "judgment %s.milestone: correct %s, planted %s (substantial-completion test attached to the wrong milestone)." % (jd[0]["id"], jd[0]["milestone"], others[0]),
                  lambda n: [c for c in n["clauses"] if c["type"] == "judgment"][0].__setitem__("milestone", others[0]))
    if jd and jd[0]["kind"] != "substantial_completion":
        kinds = ["reasonable_overrun", "discretionary_rollover"]
        k2 = [k for k in kinds if k != jd[0]["kind"]][0]
        X.add("other", "judgment %s.kind: correct %s, planted %s (the wrong discretion type recorded)." % (jd[0]["id"], jd[0]["kind"], k2),
              lambda n, k2=k2: [c for c in n["clauses"] if c["type"] == "judgment"][0].__setitem__("kind", k2))

    # ---- other
    if ff:
        v = ff["total"]
        dd = drop_digit(v)
        X.add("other", "fixed_fee.total: correct %s, planted %s (a digit dropped from the headline fee)." % (usd(v), usd(dd)),
              lambda n, dd=dd: C(n, "fixed_fee").__setitem__("total", dd))
    if ms and len(ms["items"]) >= 3:
        k = rng.randrange(len(ms["items"]))
        X.add("other", "milestone %s omitted from the milestones list (a table row skipped)." % ms["items"][k]["id"],
              lambda n, k=k: C(n, "milestones")["items"].pop(k))
        X.add("other", "milestones %s and %s names swapped (names exchanged, amounts and dates stay with the ids)." % (ms["items"][0]["id"], ms["items"][1]["id"]),
              lambda n: (C(n, "milestones")["items"][0].__setitem__("name", ms["items"][1]["name"]), C(n, "milestones")["items"][1].__setitem__("name", ms["items"][0]["name"])))
    for ci, co in enumerate(cos):
        for oi, op in enumerate(co["ops"]):
            if op["op"] == "add_scope_fixed" and op["holdback_increase"]:
                X.add("other", "%s add_scope_fixed.holdback_increase: correct %s, planted 0 (holdback on the added scope ignored); fee_increase left as written." % (co["id"], usd(op["holdback_increase"])),
                      lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("holdback_increase", 0))
            if op["op"] == "add_scope_fixed":
                X.add("other", "%s add_scope_fixed.fee_increase: correct %s, planted %s; milestone amount kept, so fee_increase no longer equals milestone amount plus holdback_increase." % (co["id"], usd(op["fee_increase"]), usd(op["fee_increase"] - op["milestone"]["amount"] // 2)),
                      lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("fee_increase", op["fee_increase"] - op["milestone"]["amount"] // 2))
            if op["op"] == "extend_term" and ci > 0:
                prior = [o2["end_date"] for c2 in cos[:ci] for o2 in c2["ops"] if o2["op"] == "extend_term"]
                if prior:
                    X.add("other", "%s extend_term.end_date: correct %s, planted %s (the earlier change order's end date repeated)." % (co["id"], op["end_date"], prior[-1]),
                          lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("end_date", prior[-1]))
            if op["op"] == "set_rate" and len(rc["rates"] if rc else []) >= 2:
                other = [r["role"] for r in rc["rates"] if r["role"] != op["role"]][0]
                X.add("other", "%s set_rate: role correct '%s', planted '%s' (new rate attached to the wrong role)." % (co["id"], op["role"], other),
                      lambda n, ci=ci, oi=oi, other=other: n["change_orders"][ci]["ops"][oi].__setitem__("role", other))
            if op["op"] == "set_rate" and op["role"] not in [r["role"] for r in (rc["rates"] if rc else [])]:
                X.add("other", "%s set_rate for new role %s (%s/h): recorded as a change to existing role %s instead of a new role." % (co["id"], op["role"], usd(op["rate"]), rc["rates"][0]["role"]),
                      lambda n, ci=ci, oi=oi: n["change_orders"][ci]["ops"][oi].__setitem__("role", rc["rates"][0]["role"]))
    if rc:
        X.add("other", "rate_card: role %s (%s/h) omitted from the table." % (rc["rates"][-1]["role"], usd(rc["rates"][-1]["rate"])) if len(rc["rates"]) > 1 else "rate_card: single role's rate read in dollars not cents (%s -> %s)." % (rc["rates"][0]["rate"], rc["rates"][0]["rate"] // 100),
              (lambda n: C(n, "rate_card")["rates"].pop()) if len(rc["rates"]) > 1 else (lambda n: C(n, "rate_card")["rates"][0].__setitem__("rate", rc["rates"][0]["rate"] // 100)))
        X.add("other", "rate_card role %s: rate %s recorded as %s (dollars entered where cents are expected: unit error, 100x too small)." % (rc["rates"][0]["role"], rc["rates"][0]["rate"], rc["rates"][0]["rate"] // 100),
              lambda n: C(n, "rate_card")["rates"][0].__setitem__("rate", rc["rates"][0]["rate"] // 100))
    if cap:
        X.add("other", "billing_cap.amount: correct %s, planted %s (dollars entered where cents are expected: 100x too small)." % (usd(cap["amount"]), usd(cap["amount"] // 100)),
              lambda n: C(n, "billing_cap").__setitem__("amount", cap["amount"] // 100))
    if rt:
        X.add("other", "retainer.monthly_fee: correct %s, planted %s (an annual/12 or quarterly figure confused: planted 3x the monthly fee, a quarterly amount read as monthly)." % (usd(rt["monthly_fee"]), usd(rt["monthly_fee"] * 3)),
              lambda n: C(n, "retainer").__setitem__("monthly_fee", rt["monthly_fee"] * 3))
    if ro and ro["mode"] == "limited":
        X.add("other", "rollover.limit_hours_q key kept but mode changed: planted limit_hours_q 0 with mode still limited (limit 'no carry' read as 'limited, zero'), correct limit %s." % ro["limit_hours_q"],
              lambda n: C(n, "rollover").__setitem__("limit_hours_q", 0))
    X.add("other", "provider and client swapped (the party names exchanged).",
          lambda n: (n.__setitem__("provider", t["client"]), n.__setitem__("client", t["provider"])))
    return X.out


def summarize(op):
    o = op["op"]
    if o == "set_rate": return "%s %s/h" % (op["role"], usd(op["rate"]))
    if o == "set_cap": return usd(op["amount"])
    if o == "extend_term": return "to %s" % op["end_date"]
    if o == "set_retainer": return ", ".join("%s=%s" % (k, v) for k, v in op.items() if k in ("monthly_fee", "included_hours_q"))
    if o == "set_overage_rate": return "%s/h" % usd(op["overage_rate"])
    if o == "set_rollover_limit": return "%s q-h" % op["limit_hours_q"]
    if o == "rebaseline": return ", ".join(m["id"] for m in op["milestones"])
    if o == "add_scope_fixed": return "milestone %s" % op["milestone"]["id"]
    return ""


def main():
    manifest = json.load(open(os.path.join(DATA, "manifest.json")))
    rng_master = random.Random(SEED)
    counts = {c: 0 for c in CLASSES}
    recs = []
    seen = []
    for e in manifest["contracts"]:
        meta = json.load(open(os.path.join(DATA, "contracts", e["contract_id"], "meta.json")))
        if meta.get("library_status") != "in_library":
            continue
        cid = meta["contract_id"]
        t = json.load(open(os.path.join(DATA, "contracts", cid, "terms.json")))
        rng = random.Random("%d-%s" % (SEED, cid))
        cands = gen(t, rng)
        classes = list(cands)
        rng.shuffle(classes)
        # prefer under-represented classes (greedy, deterministic)
        classes.sort(key=lambda c: counts[c] + rng.random() * 2 - (100 if c == "other" and counts["other"] < 0.115 * (len(recs) + 4) else 0))
        k = MAX_PER_CONTRACT - (1 if len(seen) % 5 == 4 else 0)
        seen.append(cid)
        for c in classes[:k]:
            desc, n = rng.choice(cands[c])
            counts[c] += 1
            recs.append({"plant_id": "X-%04d" % (len(recs) + 1), "contract_id": cid, "partition": meta["partition"],
                         "shape": meta["shape"], "error_class": c, "layer": "extraction",
                         "description": desc, "planted_by": PLANTER, "terms": n})
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        for r in recs:
            f.write(json.dumps(r, sort_keys=False) + "\n")
    print("wrote %d records to %s" % (len(recs), OUT))
    by = {}
    for r in recs:
        by[(r["shape"], r["error_class"])] = by.get((r["shape"], r["error_class"]), 0) + 1
    for c in CLASSES:
        print("%-26s %3d  %s" % (c, counts[c], {s: by.get((s, c), 0) for s in ("fixed_price", "time_and_materials", "retainer")}))
    shp = {}
    for r in recs: shp[r["shape"]] = shp.get(r["shape"], 0) + 1
    print(shp)

if __name__ == "__main__":
    main()
