"""Deterministic plain-English rendering of a contract's terms.

Two uses:
1. the `template` text variant of every contract: faithful by construction, free, offline;
2. the brief handed to the isolated authoring model, which rewrites it as a realistic
   statement of work.

It only restates the terms. It computes nothing about billing or revenue.
Contract wording is used throughout ("Change Order", "acceptance", "not to exceed"),
not the PSA product's record labels.
"""
from __future__ import annotations

from typing import Any, Dict, List

from core import dates as D
from core.units import hrs, pct, usd

TITLE = {
    "fixed_price": "Statement of Work (Fixed Fee)",
    "time_and_materials": "Statement of Work (Time and Materials)",
    "retainer": "Retainer Services Agreement",
    "hybrid": "Statement of Work (Fixed Fee Implementation and Time and Materials Support)",
}


KNOWN_CLAUSES = {
    "fixed_fee", "milestones", "holdback", "rate_card", "billing_cap", "retainer", "rollover", "true_up",
    "judgment", "upfront_deposit", "late_delivery_credit", "volume_discount", "monthly_minimum",
    "annual_escalator", "tm_phase",
}


def _table(header: List[str], rows: List[List[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def _clause(terms: Dict[str, Any], ctype: str) -> Dict[str, Any]:
    for c in terms["clauses"]:
        if c["type"] == ctype:
            return c
    return {}


def _fixed_fee_sections(terms: Dict[str, Any]) -> List[str]:
    fee, ms, hb = _clause(terms, "fixed_fee"), _clause(terms, "milestones"), _clause(terms, "holdback")
    out = ["## Fixed Fee\n\nThe total fixed fee for the Services is %s." % usd(fee["total"])]
    rows = [[m["id"], m["name"], D.long_date(m["target_date"]), usd(m["amount"])] for m in ms["items"]]
    out.append("## Milestones\n\n%s\n\nEach Milestone amount becomes payable, and is earned, when Client "
               "accepts that Milestone in writing. Milestones may be accepted in any order."
               % _table(["Milestone", "Description", "Target date", "Amount"], rows))
    if hb:
        out.append("## Holdback\n\nA holdback of %s of the total fixed fee, being %s, is not included in the "
                   "Milestone amounts above. The holdback becomes payable, and is earned, only on Final "
                   "Acceptance. Final Acceptance occurs when every Milestone has been accepted."
                   % (pct(hb["percent_bp"]), usd(hb["amount"])))
    dep = _clause(terms, "upfront_deposit")
    if dep:
        out.append("## Deposit\n\nClient shall pay a deposit of %s, invoiced on the Agreement Date. The deposit "
                   "is credited against Milestone invoices in the order the Milestones are accepted, until it "
                   "is used up. The deposit is not earned until the Milestones it is credited against are "
                   "accepted." % usd(dep["amount"]))
    late = _clause(terms, "late_delivery_credit")
    if late:
        out.append("## Late Delivery Credit\n\nIf a Milestone is accepted more than %d days after its target "
                   "date, the amount for that Milestone is reduced by %s of that amount for each full week of "
                   "delay beyond those %d days, up to a maximum reduction of %s of that amount."
                   % (late["grace_days"], pct(late["per_week_bp"]), late["grace_days"], pct(late["cap_bp"])))
    return out


def _tm_sections(terms: Dict[str, Any]) -> List[str]:
    rc, cap = _clause(terms, "rate_card"), _clause(terms, "billing_cap")
    rows = [[r["role"], usd(r["rate"])] for r in rc["rates"]]
    out = ["## Rates\n\nServices are charged by the hour at the rate for the role performing the work, on the "
           "day the work is performed.\n\n%s" % _table(["Role", "Hourly rate"], rows),
           "## Not-to-Exceed Amount\n\nTotal fees for hourly Services shall not exceed %s. Provider shall not "
           "invoice above this amount without a signed Change Order that raises it. Hours worked beyond it "
           "remain unbilled unless and until it is raised." % usd(cap["amount"]),
           "## Invoicing\n\nProvider invoices on the last day of each month for approved, billable hours not "
           "yet invoiced. Fees are earned when invoiced."]
    vd = _clause(terms, "volume_discount")
    if vd:
        out.append("## Volume Discount\n\nOnce %s hours in total have been invoiced under this Agreement, all "
                   "further hours are charged at the applicable rate less %s, rounded down to a whole dollar."
                   % (hrs(vd["threshold_hours_q"]), pct(vd["discount_bp"])))
    mm = _clause(terms, "monthly_minimum")
    if mm:
        out.append("## Monthly Minimum\n\nIf hourly fees invoiced for a month during the Term are less than %s, "
                   "Provider shall invoice the difference for that month. Any such amount counts toward the "
                   "Not-to-Exceed Amount and is limited to what remains under it." % usd(mm["amount"]))
    return out


def _retainer_sections(terms: Dict[str, Any]) -> List[str]:
    rt, ro, tu = _clause(terms, "retainer"), _clause(terms, "rollover"), _clause(terms, "true_up")
    when = "first" if rt["billing_timing"] == "advance" else "last"
    out = ["## Monthly Retainer\n\nClient shall pay a monthly fee of %s, which covers up to %s hours of "
           "Services in each calendar month of the Term. The monthly fee is invoiced on the %s day of each "
           "month and is earned in that month." % (usd(rt["monthly_fee"]), hrs(rt["included_hours_q"]), when)]
    if ro.get("mode") == "limited":
        text = ("Included hours not used in a month carry forward to later months, but the balance of "
                "carried-forward hours shall never exceed %s hours. Carried-forward hours are available in "
                "addition to that month's included hours." % hrs(ro["limit_hours_q"]))
        text += (" Any carried-forward balance expires at the end of each Contract Quarter."
                 if ro.get("expires_at_quarter_end") else " The balance carries across Contract Quarters.")
    else:
        text = "Included hours not used in a month expire at the end of that month and do not carry forward."
    out.append("## Unused Hours\n\n" + text)
    if tu["basis"] == "monthly_sum":
        rule = ("For each month, hours used beyond the hours available in that month (included hours plus "
                "any carried-forward balance) are overage. The overage for a Contract Quarter is the total of "
                "its monthly overages.")
    else:
        rule = ("Overage is measured for the Contract Quarter as a whole: total hours used in the quarter, "
                "less total included hours for the quarter and any balance carried in from the previous "
                "quarter. Months within a quarter offset one another.")
    out.append("## Quarterly True-Up\n\nA Contract Quarter is each successive period of three months from the "
               "start of the Term; the last may be shorter. %s Overage hours are invoiced on the last day of "
               "the Contract Quarter at %s per hour and are earned in the final month of that quarter."
               % (rule, usd(tu["overage_rate"])))
    esc = _clause(terms, "annual_escalator")
    if esc:
        out.append("## Annual Adjustment\n\nOn each anniversary of the start of the Term the monthly fee then "
                   "in effect increases by %s, compounding, rounded to the nearest whole dollar."
                   % pct(esc["percent_bp"]))
    return out


def _judgment_sections(terms: Dict[str, Any]) -> List[str]:
    out = []
    for c in terms["clauses"]:
        if c["type"] != "judgment":
            continue
        if c["kind"] == "substantial_completion":
            out.append("## Substantial Completion\n\nNotwithstanding the acceptance procedure above, Milestone "
                       "%s shall be treated as accepted once it is substantially complete, as reasonably "
                       "determined by Client. A statement by Provider that the Milestone is substantially "
                       "complete is not itself acceptance." % c["milestone"])
        elif c["kind"] == "reasonable_overrun":
            out.append("## Completion of Work in Progress\n\nProvider may exceed the Not-to-Exceed Amount by a "
                       "reasonable amount where that is necessary to complete work already in progress, "
                       "subject to Client's agreement as to what is reasonable.")
        elif c["kind"] == "discretionary_rollover":
            out.append("## Client Discretion\n\nThe carrying forward of unused hours under this Agreement is "
                       "subject to Client's reasonable discretion, and applies only from the date Client "
                       "confirms it in writing.")
    return out


def _op_text(op: Dict[str, Any]) -> str:
    kind = op["op"]
    if kind == "add_scope_fixed":
        m = op["milestone"]
        text = ("A new Milestone %s, \"%s\", is added with a target date of %s and an amount of %s. The total "
                "fixed fee increases by %s." % (m["id"], m["name"], D.long_date(m["target_date"]),
                                                usd(m["amount"]), usd(op["fee_increase"])))
        if op.get("holdback_increase"):
            text += " The holdback increases by %s." % usd(op["holdback_increase"])
    elif kind == "rebaseline":
        parts = []
        for m in op["milestones"]:
            bits = []
            if "target_date" in m:
                bits.append("target date %s" % D.long_date(m["target_date"]))
            if "amount" in m:
                bits.append("amount %s" % usd(m["amount"]))
            parts.append("Milestone %s: %s" % (m["id"], ", ".join(bits)))
        text = "The following Milestones are revised. " + "; ".join(parts) + ". The total fixed fee is unchanged."
    elif kind == "set_rate":
        text = "The hourly rate for %s is %s for work performed on or after the Effective Date." % (
            op["role"], usd(op["rate"]))
    elif kind == "set_cap":
        text = "The Not-to-Exceed Amount is replaced with %s." % usd(op["amount"])
    elif kind == "set_retainer":
        bits = []
        if "monthly_fee" in op:
            bits.append("the monthly fee is %s" % usd(op["monthly_fee"]))
        if "included_hours_q" in op:
            bits.append("the included hours are %s per month" % hrs(op["included_hours_q"]))
        text = "From the Effective Date, " + " and ".join(bits) + "."
    elif kind == "set_rollover_limit":
        text = "The maximum balance of carried-forward hours is %s hours." % hrs(op["limit_hours_q"])
    elif kind == "set_overage_rate":
        text = "The overage rate is %s per hour." % usd(op["overage_rate"])
    elif kind == "extend_term":
        text = "The Term is extended to end on %s." % D.long_date(op["end_date"])
    elif kind == "remove_milestone":
        text = ("Milestone %s is removed from scope and the total fixed fee is reduced by its amount. Client "
                "shall pay %s for work in progress on it, invoiced and earned on the Effective Date."
                % (op["id"], usd(op["wip_fee"])))
    else:
        raise ValueError("unknown change-order op %r" % kind)
    if op.get("locked"):
        text += (" This provision prevails over any later Change Order unless that Change Order expressly "
                 "states that it overrides this one.")
    if op.get("overrides"):
        text += " This provision expressly overrides the corresponding provision of Change Order %s." % (
            op["overrides"].split("-")[-1])
    return text


def render_change_order(terms: Dict[str, Any], co: Dict[str, Any]) -> str:
    num = co["id"].split("-")[-1]
    lines = ["# Change Order No. %s" % num, "",
             "To the %s between %s (\"Provider\") and %s (\"Client\") dated %s, for %s." % (
                 TITLE[terms["shape"]], terms["provider"], terms["client"],
                 D.long_date(terms["agreement_date"]), terms["project_name"]), "",
             "Signed: %s. Effective Date: %s." % (D.long_date(co["signed_date"]),
                                                  D.long_date(co["effective_date"])), ""]
    for i, op in enumerate(co["ops"], start=1):
        lines.append("%d. %s" % (i, _op_text(op)))
    lines += ["", "This Change Order applies only from its Effective Date. Where Change Orders conflict, the "
                  "later one prevails unless an earlier one states otherwise. All other terms are unchanged."]
    return "\n".join(lines)


def render_base(terms: Dict[str, Any]) -> str:
    shape = terms["shape"]
    unknown = sorted({c["type"] for c in terms["clauses"]} - KNOWN_CLAUSES)
    if unknown:
        raise ValueError("term sheet cannot render clause type(s) %s" % ", ".join(unknown))
    out = ["# %s" % TITLE[shape],
           "**Project:** %s\n\n**Provider:** %s\n\n**Client:** %s\n\n**Agreement Date:** %s"
           % (terms["project_name"], terms["provider"], terms["client"], D.long_date(terms["agreement_date"])),
           "## Term\n\nThe Term begins on %s and ends on %s." % (D.long_date(terms["start_date"]),
                                                               D.long_date(terms["end_date"]))]
    if shape in ("fixed_price", "hybrid"):
        out += _fixed_fee_sections(terms)
    if shape == "hybrid":
        out.append("## Support Phase\n\nFrom %s, Provider also performs support Services charged by the hour "
                   "under the sections below. Hours worked before that date are covered by the fixed fee and "
                   "are not separately charged." % D.long_date(_clause(terms, "tm_phase")["start_date"]))
    if shape in ("time_and_materials", "hybrid"):
        out += _tm_sections(terms)
    if shape == "retainer":
        out += _retainer_sections(terms)
    out += _judgment_sections(terms)
    out.append("## Changes\n\nThis Agreement may be changed only by a signed Change Order. A Change Order "
               "applies only from its effective date. Where Change Orders conflict, the later one prevails "
               "unless an earlier one states otherwise.")
    return "\n\n".join(out)


def render_documents(terms: Dict[str, Any]) -> List[Dict[str, str]]:
    """The base agreement and each change order, as separate documents in signing order."""
    docs = [{"doc_id": "base", "title": TITLE[terms["shape"]], "text": render_base(terms)}]
    for co in terms["change_orders"]:
        docs.append({"doc_id": co["id"], "title": "Change Order No. %s" % co["id"].split("-")[-1],
                     "text": render_change_order(terms, co)})
    return docs


def render(terms: Dict[str, Any]) -> str:
    return "\n\n---\n\n".join(d["text"] for d in render_documents(terms)) + "\n"
