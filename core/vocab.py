"""Object vocabulary of the professional-services automation (PSA) product the harness is modelled on.

Verified on 21 Nov 2026 against the vendor's public help and technical reference
(release 2026.2). `documented=False` marks concepts
the public documentation does not name; the demo must label those as its own.

Contract documents keep industry wording ("Change Order", "not-to-exceed",
"holdback", "acceptance"); records use the product's label.
"""
from __future__ import annotations

SOURCE = "the vendor's public technical reference, release 2026.2: Professional Services Automation schema"

OBJECTS = {
    "project": {"label": "Project", "api": "pse__Proj__c", "documented": True},
    "milestone": {"label": "Milestone", "api": "pse__Milestone__c", "documented": True},
    "rate_card": {"label": "Rate Card", "api": "pse__Rate_Card__c", "documented": True},
    "assignment": {"label": "Assignment", "api": "pse__Assignment__c", "documented": True,
                   "note": "The brief's 'Resource Assignment' is labelled 'Assignment'."},
    "schedule": {"label": "Schedule", "api": "pse__Schedule__c", "documented": True},
    "timecard": {"label": "Timecard", "api": "pse__Timecard_Header__c", "documented": True,
                 "note": "Weekly header with Monday-Sunday Hours."},
    "timecard_split": {"label": "Timecard Split", "api": "pse__Timecard__c", "documented": True,
                       "note": "Billing attaches to the split, not the header."},
    "billing_event": {"label": "Billing Event", "api": "pse__Billing_Event__c", "documented": True},
    "billing_event_item": {"label": "Billing Event Item", "api": "pse__Billing_Event_Item__c", "documented": True},
    "budget": {"label": "Budget", "api": "pse__Budget__c", "documented": True},
    "change_request": {"label": "Change Request", "api": "pse__Budget__c (Type = Customer Purchase Order Change Request)",
                       "documented": True,
                       "note": "No Change Order object exists. A change is a Change Request: an Opportunity plus a Budget of a Change Request type."},
    "misc_adjustment": {"label": "Miscellaneous Adjustment", "api": "pse__Miscellaneous_Adjustment__c", "documented": True},
    "recognition_transaction_line": {"label": "Recognition Transaction Line", "api": "ffrr__ (Revenue Management)",
                                     "documented": True,
                                     "note": "Revenue recognition is a separate product, Revenue Management."},
    "recognition_schedule_line": {"label": "Recognition Schedule Line", "api": "ffrr__ (Revenue Management)", "documented": True},
}

# Contract concept -> how a record expresses it.
TERMS = {
    "fixed_fee": {"label": "Billing Type = Fixed Price", "documented": True},
    "time_and_materials": {"label": "Billing Type = Time and Materials", "documented": True},
    "cap": {"label": "Billing Cap", "documented": True,
            "note": "'Not to exceed' is contract wording; the documented field is Apply Billing Cap."},
    "acceptance": {"label": "Milestone Status = Approved, with Actual Date", "documented": True,
                   "note": "There is no 'Accepted' status or acceptance-date field."},
    "holdback": {"label": "Holdback", "documented": False,
                 "note": "Not documented. Nearest fields are Billing Hold and Exclude from Billing."},
    "retainer": {"label": "Retainer", "documented": False,
                 "note": "Not documented. Nearest are Pre-Bill Type and Services Credits."},
}

# Billing Event Item Category picklist (documented values).
ITEM_CATEGORIES = ["Budget", "Expense", "Milestone", "Miscellaneous Adjustment", "Timecard"]

MILESTONE_STATUSES = ["Planned", "Open", "Approved", "Canceled"]
TIMECARD_STATUSES = ["Saved", "Submitted", "Approved", "Rejected", "Canceled"]

RECOGNITION_TEMPLATES = {
    "milestone": "Milestone - Deliverable",
    "timecard": "Timecard Split - Deliverable",
    "misc_adjustment": "Miscellaneous Adjustment - Deliverable",
}


def label(key: str) -> str:
    return (OBJECTS.get(key) or TERMS[key])["label"]
