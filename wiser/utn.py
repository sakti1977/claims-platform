"""Claim-level WISeR Unique Tracking Number (UTN) handling.

Placement and validity rules are taken from the WISeR research notes:
  - UTN is 14 bytes.
  - One UTN per claim.
  - Valid 120 days from the decision date.
  - 837P/I: loop 2300 REF*G1 (claim level), overridable at loop 2400 (line level).
  - CMS-1500 Item 23, positions 1-14.
  - FISS input record positions 1-18 (FISS repositions to 19-32 on output).
  - UB-04 / keyed claims: second Treatment Authorization field, positions 19-32.

Verify field positions against the current payer specification before production use.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum

UTN_LENGTH = 14
UTN_VALIDITY_DAYS = 120  # counted from the decision date


class ClaimFormat(Enum):
    X12_837P = "837P"
    X12_837I = "837I"
    CMS_1500 = "CMS-1500"
    UB_04 = "UB-04"
    FISS = "FISS"


@dataclass(frozen=True)
class UtnPlacement:
    """Where a UTN lives in a given claim format."""
    claim_format: ClaimFormat
    description: str
    start: int | None = None  # 1-indexed inclusive position, fixed-width formats only
    end: int | None = None
    segment: str | None = None  # X12 segment, for 837 formats
    element: str | None = None


PLACEMENTS: dict[ClaimFormat, UtnPlacement] = {
    ClaimFormat.X12_837P: UtnPlacement(
        ClaimFormat.X12_837P, "Loop 2300 REF01=G1 (claim level)",
        segment="REF", element="REF02",
    ),
    ClaimFormat.X12_837I: UtnPlacement(
        ClaimFormat.X12_837I, "Loop 2300 REF01=G1 (claim level)",
        segment="REF", element="REF02",
    ),
    ClaimFormat.CMS_1500: UtnPlacement(
        ClaimFormat.CMS_1500, "Item 23 (Prior Authorization Number)",
        start=1, end=14,
    ),
    ClaimFormat.UB_04: UtnPlacement(
        ClaimFormat.UB_04, "Treatment Authorization field 2",
        start=19, end=32,
    ),
    ClaimFormat.FISS: UtnPlacement(
        ClaimFormat.FISS, "Input record positions 1-18 (FISS repositions to 19-32)",
        start=1, end=18,
    ),
}


def validate_utn(utn: str | None) -> list[str]:
    """Return a list of problems with a UTN value. Empty list means valid."""
    if utn is None or utn == "":
        return ["UTN is empty"]
    errors = []
    if utn != utn.strip():
        errors.append("UTN has leading or trailing whitespace")
    if len(utn) != UTN_LENGTH:
        errors.append(f"UTN must be {UTN_LENGTH} characters, got {len(utn)}")
    if not utn.isascii() or not utn.isprintable() or " " in utn:
        errors.append("UTN must be printable ASCII with no spaces")
    return errors


def render_837_ref(utn: str, line_level: bool = False) -> str:
    """Render the 837 REF segment carrying the UTN.

    Uses the standard '*' element and '~' segment delimiters. Set these to
    your trading partner's delimiters if they differ.
    """
    problems = validate_utn(utn)
    if problems:
        raise ValueError("; ".join(problems))
    return f"REF*G1*{utn}~"


def ref_loop(line_level: bool = False) -> str:
    """Loop that carries the REF*G1 segment for this UTN."""
    return "2400" if line_level else "2300"


def render_claim_field(claim_format: ClaimFormat, utn: str) -> dict:
    """Describe exactly where and how a UTN is written for the given claim format."""
    problems = validate_utn(utn)
    if problems:
        raise ValueError("; ".join(problems))
    placement = PLACEMENTS[claim_format]
    if claim_format in (ClaimFormat.X12_837P, ClaimFormat.X12_837I):
        value = render_837_ref(utn)
    else:
        value = utn
    return {
        "format": claim_format.value,
        "location": placement.description,
        "start": placement.start,
        "end": placement.end,
        "value": value,
    }


@dataclass(frozen=True)
class ClaimUtnCheck:
    """Inputs for validating the UTN on a single claim."""
    claim_format: ClaimFormat
    utns_on_claim: tuple[str, ...]   # every UTN present on the claim, in any position
    utn_required: bool               # from the scope check: is this claim in WISeR scope?
    decision_date: date | None       # date the participant made the affirmation decision
    date_of_service: date | None     # date of service on the claim


def validate_claim_utn(check: ClaimUtnCheck) -> list[str]:
    """Return a list of issues for a claim's WISeR UTN. Empty list means the claim passes."""
    issues: list[str] = []
    utns = check.utns_on_claim

    if not utns:
        if check.utn_required:
            issues.append("Claim is in WISeR scope but carries no UTN")
        return issues

    if not check.utn_required:
        issues.append("Claim carries a UTN but is not flagged as in WISeR scope")

    if len(utns) > 1:
        issues.append(f"Claim carries {len(utns)} UTNs; WISeR allows one per claim")

    for utn in utns:
        for problem in validate_utn(utn):
            issues.append(f"UTN {utn!r}: {problem}")

    if check.decision_date and check.date_of_service:
        latest = check.decision_date + timedelta(days=UTN_VALIDITY_DAYS)
        if check.date_of_service < check.decision_date:
            issues.append("Date of service precedes the UTN decision date")
        elif check.date_of_service > latest:
            issues.append(
                f"Date of service {check.date_of_service} is past the "
                f"{UTN_VALIDITY_DAYS}-day UTN validity window ending {latest}"
            )
    elif check.utn_required and utns and (check.decision_date is None or check.date_of_service is None):
        issues.append("Cannot check UTN validity window without decision and service dates")

    return issues
