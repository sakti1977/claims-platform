"""Connects the WISeR claim verdict to the ledger's scrub.

Pass `wiser_check` to Ledger(checks=[...]). The ledger calls it during stage() and during
dry_run_scrub(), so a WISeR problem holds the claim exactly like a payer edit does and the
agent sees the same findings. Every claim is checked. A claim outside the six participant
states is out of scope, so it is blocked only if it carries a UTN. A claim with no service
state cannot be scored, so it is held for review.

The ledger claim carries the WISeR inputs it needs as optional fields:
  state           two-letter service state, for example "TX"
  diagnoses       list of ICD-10-CM codes
  utns            list of UTNs on the claim (14 bytes each)
  decision_date   ISO date the participant made the affirmation, if one exists
"""
from __future__ import annotations

from datetime import date

from claim_check import Claim, ClaimLine, Verdict, check_claim
from utn import ClaimFormat

FORMAT_BY_TYPE = {"P": ClaimFormat.X12_837P, "I": ClaimFormat.X12_837I}


def to_wiser_claim(claim: dict) -> Claim:
    return Claim(
        claim_format=FORMAT_BY_TYPE[claim["type"]],
        state=claim["state"],
        lines=tuple(
            ClaimLine(hcpcs=line["code"], date_of_service=date.fromisoformat(claim["service_date"]))
            for line in claim["lines"]
            if line.get("code")  # WISeR services are HCPCS-coded; revenue-only lines are not in scope
        ),
        diagnoses=frozenset(claim.get("diagnoses", [])),
        utns=tuple(claim.get("utns", [])),
        decision_date=date.fromisoformat(claim["decision_date"]) if claim.get("decision_date") else None,
    )


def wiser_check(claim: dict) -> list[str]:
    """Return ledger findings for the WISeR verdict. An empty list means READY or out of scope."""
    if not claim.get("state"):
        return ["WISeR NEEDS_REVIEW: service state missing; the claim cannot be scored"]
    verdict = check_claim(to_wiser_claim(claim))
    if verdict.verdict is Verdict.READY:
        return []
    label = "BLOCKED" if verdict.verdict is Verdict.BLOCKED else "NEEDS_REVIEW"
    return [f"WISeR {label}: {issue}" for issue in verdict.issues] or [f"WISeR {label}"]
