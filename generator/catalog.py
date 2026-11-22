"""Contract shapes, variations and the held-out design.

A contract carries a list of feature tags. Its library status follows from them:

- `held_out_shape`      the hybrid shape; the invariant library has no module for it
- `held_out_variation`  one of the four base shapes with a variation the library does not cover
- `in_library`          everything the library is expected to certify

Held-out features are still generated and simulated; the gate must answer UNKNOWN
for them rather than certify on partial coverage.
"""
from __future__ import annotations

from typing import Dict, List

SHAPES = ["fixed_price", "time_and_materials", "retainer", "hybrid"]
PREFIX = {"fixed_price": "FP", "time_and_materials": "TM", "retainer": "RT", "hybrid": "HY"}

# Clause types and change-order ops the curated library covers at milestone 2.
IN_LIBRARY_CLAUSES = {
    "fixed_price": {"fixed_fee", "milestones", "holdback", "judgment"},
    "time_and_materials": {"rate_card", "billing_cap", "judgment"},
    "retainer": {"retainer", "rollover", "true_up", "judgment"},
}
IN_LIBRARY_OPS = {
    "fixed_price": {"add_scope_fixed", "rebaseline", "extend_term"},
    "time_and_materials": {"set_rate", "set_cap", "extend_term"},
    "retainer": {"set_retainer", "set_rollover_limit", "set_overage_rate", "extend_term"},
}

# Held-out variations: feature tag -> (shape, the clause type or op that carries it).
HELD_OUT_VARIATIONS: Dict[str, Dict[str, str]] = {
    "upfront_deposit": {"shape": "fixed_price", "clause": "upfront_deposit"},
    "late_delivery_credit": {"shape": "fixed_price", "clause": "late_delivery_credit"},
    "co_remove_milestone": {"shape": "fixed_price", "op": "remove_milestone"},
    "volume_discount": {"shape": "time_and_materials", "clause": "volume_discount"},
    "monthly_minimum": {"shape": "time_and_materials", "clause": "monthly_minimum"},
    "annual_escalator": {"shape": "retainer", "clause": "annual_escalator"},
}

JUDGMENT_KIND = {
    "fixed_price": "substantial_completion",
    "time_and_materials": "reasonable_overrun",
    "retainer": "discretionary_rollover",
    "hybrid": "substantial_completion",
}

DIFFICULTIES = ["simple", "amended", "multi_amendment"]


def library_status(shape: str, features: List[str]) -> str:
    if shape == "hybrid":
        return "held_out_shape"
    if any(f in HELD_OUT_VARIATIONS for f in features):
        return "held_out_variation"
    return "in_library"


def held_out_for(shape: str) -> List[str]:
    return sorted(k for k, v in HELD_OUT_VARIATIONS.items() if v["shape"] == shape)


DEFAULT_CONFIG = {
    "seed": 20261121,
    "n_contracts": 120,
    "shape_weights": {"fixed_price": 0.30, "time_and_materials": 0.30, "retainer": 0.25, "hybrid": 0.15},
    "held_out_variation_rate": 0.25,   # share of base-shape contracts given a held-out variation
    "difficulty_weights": {"simple": 0.40, "amended": 0.35, "multi_amendment": 0.25},
    "judgment_rate": 0.15,             # share of contracts with a judgment clause
    "test_fraction": 0.30,             # contract-level test split
    "agreement_window": ["2025-07-01", "2026-06-30"],
}

# Fictional names. None refers to a real organisation or person.
PROVIDERS = [
    "Northlake Consulting Group, LLC", "Brightwater Advisory Partners, Inc.", "Meridian Ridge Solutions, LLC",
    "Castellan Digital, Inc.", "Tessera Systems Integration, LLC", "Alder & Finch Consulting, LLP",
    "Quorum Peak Technologies, Inc.", "Ironbridge Professional Services, LLC", "Sablewood Analytics, Inc.",
    "Halcyon Wharf Partners, LLC",
]
CLIENTS = [
    "Harborview Regional Transit Authority", "Pinecrest Mutual Insurance Company", "Larkspur Medical Devices, Inc.",
    "City of Easton Falls", "Granite Basin Water District", "Wexford Hollow University", "Coppermine Logistics, Inc.",
    "Tidewater Plains Credit Union", "Bellamy Foods Corporation", "Orchard Valley Health System",
    "Stonehaven Energy Cooperative", "Marlowe & Tate Retail Group, Inc.",
]
PROJECTS = {
    "fixed_price": ["Professional Services Automation Rollout", "Field Service Cloud Implementation",
                    "ERP Financials Migration", "Customer Portal Redesign", "Billing System Replacement",
                    "Data Warehouse Modernization"],
    "time_and_materials": ["CRM Consolidation Program", "Integration Platform Build-out", "Legacy Data Remediation",
                           "Quote-to-Cash Process Redesign", "Reporting and Analytics Uplift",
                           "Service Desk Platform Migration"],
    "retainer": ["Managed Analytics Support", "Revenue Operations Advisory", "Platform Administration Services",
                 "Release Management Support", "Fractional Solution Architecture"],
    "hybrid": ["Order Management Implementation and Stabilization", "Finance Transformation Program",
               "Subscription Billing Launch and Run Support", "Case Management Replacement Program"],
}
MILESTONE_NAMES = [
    "Discovery and Requirements Sign-off", "Solution Design Approval", "Configuration Complete",
    "Data Migration Dry Run Complete", "System Integration Testing Complete",
    "User Acceptance Testing Sign-off", "Production Go-Live", "Hypercare Complete",
]
ADDED_SCOPE_NAMES = [
    "Additional Integration: Payment Gateway", "Reporting Pack Extension", "Second Business Unit Rollout",
    "Mobile Access Enablement", "Historical Data Load (Additional Years)", "Single Sign-On Enablement",
]
ROLES = [  # (role, low, high) hourly rate in dollars
    ("Engagement Manager", 245, 320), ("Solution Architect", 225, 300), ("Senior Consultant", 190, 250),
    ("Consultant", 150, 200), ("Business Analyst", 130, 175), ("Developer", 140, 210),
    ("QA Analyst", 110, 150), ("Project Coordinator", 95, 130),
]
RESOURCES = [
    "Dana Whitfield", "Marcus Oyelaran", "Priya Venkataraman", "Tomasz Brzezinski", "Leila Haddad",
    "Colm Fitzgerald", "Yuki Tanabe", "Renata Carvalho", "Emeka Nwosu", "Sofia Lindqvist",
    "Jarrah Mitchell", "Anika Deshpande", "Bastien Leroux", "Noor Rahimi", "Graham Pettigrew",
]
