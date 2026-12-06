"""Demo timely-filing rules for major payers (DEMO ONLY).

These values are sample configuration for demonstrations. Each row carries its status:

- "sourced": taken from a payer or government page (see `source`), dated when checked.
- "aggregator": taken from a third-party billing guide; not confirmed with the payer.
- "missing": no verified figure found. Lookups for these raise NoRule, so a gap is never
  silently treated as a deadline.

Do not use for production. Each customer's contract overrides these figures, and the
customer's rules replace this table. Re-check every row against the payer manual before use.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional


class NoRule(LookupError):
    """No verified timely-filing rule matches this payer, product, network and state."""


@dataclass(frozen=True)
class FilingRule:
    payer: str
    product: str            # "commercial", "medicare", "medicare_advantage", "medicaid"
    network: Optional[str]  # "participating", "non_participating", or None for any
    state: Optional[str]    # two-letter code, or None for any state
    days: Optional[int]     # None when no figure is verified
    anchor: str             # "service_date" or "last_service_date"
    status: str             # "sourced", "aggregator" or "missing"
    source: str
    checked: str            # date the source was read, YYYY-MM-DD


RULES = [
    FilingRule("Medicare", "medicare", None, None, 365, "service_date", "sourced",
               "CMS, one calendar year from the service date (MLN, transmittal 12909)", "2026-12-06"),
    FilingRule("Cigna", "commercial", "participating", None, 90, "last_service_date", "sourced",
               "cigna.com, claims submission: 90 days; consecutive days count from the last date",
               "2026-12-06"),
    FilingRule("Cigna", "commercial", "non_participating", None, 180, "last_service_date",
               "sourced", "cigna.com, claims submission: 180 days for out-of-network", "2026-12-06"),
    FilingRule("UnitedHealthcare", "commercial", "participating", None, 90, "service_date",
               "aggregator", "UHC rework guidance cites 90 days; counts from DOS (medsolercm, Jul 2026)",
               "2026-12-06"),
    FilingRule("UnitedHealthcare", "commercial", "non_participating", None, 180, "service_date",
               "aggregator", "aggregator figure; confirm against the participation agreement",
               "2026-12-06"),
    FilingRule("Anthem", "commercial", "participating", None, 90, "service_date", "sourced",
               "Anthem timely filing policy (Indiana): 90 days for participating providers",
               "2026-12-06"),
    FilingRule("Anthem", "commercial", "participating", "CA", 180, "service_date", "sourced",
               "Anthem California policy: 180 days for participating providers", "2026-12-06"),
    FilingRule("Anthem", "commercial", "non_participating", "CA", 210, "service_date", "sourced",
               "Anthem California policy: 210 days for non-participating providers", "2026-12-06"),
    FilingRule("Anthem", "medicare_advantage", None, None, 90, "service_date", "sourced",
               "Anthem provider news: 90 days for claims from 1 Oct 2019", "2026-12-06"),
    FilingRule("Aetna", "commercial", None, None, None, "service_date", "missing",
               "No current primary figure found; older guides list 120 days, not used", "2026-12-06"),
    FilingRule("Aetna Better Health", "medicaid", None, "IL", 180, "service_date", "sourced",
               "Aetna Better Health of Illinois: 180 days, for initial and corrected claims",
               "2026-12-06"),
    FilingRule("Humana", "commercial", None, None, None, "service_date", "missing",
               "No primary source found; an aggregator says the commercial line ended in 2024",
               "2026-12-06"),
    FilingRule("Humana", "medicare_advantage", None, None, 365, "service_date", "aggregator",
               "aggregator figure; not confirmed with Humana", "2026-12-06"),
    FilingRule("Humana Healthy Horizons", "medicaid", None, "KY", 365, "service_date", "sourced",
               "Kentucky Medicaid contract attachment: 365 days from the date of service",
               "2026-12-06"),
    FilingRule("Humana Healthy Horizons", "medicaid", None, "LA", 30, "service_date", "sourced",
               "Humana 2026 claims quick reference (Louisiana): 30 days from the date of service",
               "2026-12-06"),
]


def find_rule(payer, product, network=None, state=None):
    """Return the most specific matching rule. A state-specific row wins over a national one."""
    candidates = [
        r for r in RULES
        if r.payer == payer and r.product == product
        and (r.network in (None, network))
        and (r.state in (None, state))
    ]
    if not candidates:
        raise NoRule(f"No rule for {payer} / {product} / {network} / {state}")
    candidates.sort(key=lambda r: (r.state is not None, r.network is not None), reverse=True)
    rule = candidates[0]
    if rule.days is None:
        raise NoRule(f"{payer} / {product} has no verified figure yet: {rule.source}")
    return rule


def filing_deadline(rule, *, service_date, last_service_date=None):
    """Latest date a claim can reach the payer under this rule.

    Calendar days, counted from the anchor the rule names.
    """
    anchor = last_service_date if rule.anchor == "last_service_date" and last_service_date else service_date
    return anchor + timedelta(days=rule.days)
