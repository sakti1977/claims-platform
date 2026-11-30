"""WISeR denial classifier: routes adjudicated lines to the right work queue.

A prior authorization non-affirmation is not appealable (Guide v7.0, Section 10). Once the
claim is submitted and denied, that denial is an initial payment determination and carries
appeal rights. The N210 alert on the remit ("Alert: You may appeal this decision") is printed
on that claim denial. So an N210 denial routes to appeal review, and the non-affirmation
itself is never routed to appeal. Each denial must go to a queue that matches its remedy.

Codes come from CR 14205 / Transmittal 13652, as recorded in the research notes:
  CARC 39 + RARC N210      claim denied after a non-affirmed request (MSN 16.72); may appeal
  CARC 16 + RARC M62       additional documentation request not answered (MSN 16.74)
  CARC 284 + RARC MA130    UTN mismatch on the claim (MSN 16.xx, claim correction)
  CARC 50 + MSN 16.26      associated service denied by CWF edit 710D / IUR 710D when the primary
                           UTN is non-affirmed or no PAR was submitted. CWF applies the edit only
                           to POS 11, 12, 19, 22, 24 (Transmittal 13652 BR 14205.33.1, 14205.34).

No WISeR-specific CARC or RARC exists, so a denial that matches none of these rules goes to
MANUAL_REVIEW rather than being guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Queue(Enum):
    NONE = "none"
    ADR_RESPONSE = "adr_response"              # documentation request, respond within 45 days
    CLAIM_CORRECTION = "claim_correction"      # fix UTN and resubmit the claim
    FOLLOW_PRIMARY = "follow_primary"          # resolve the primary WISeR service first
    APPEAL_REVIEW = "appeal_review"            # claim denial with appeal rights (N210 or furnished in-scope CO)
    MANUAL_REVIEW = "manual_review"            # no rule matched


ASSOCIATED_POS = frozenset({"11", "12", "19", "22", "24"})


@dataclass(frozen=True)
class LineAdjudication:
    hcpcs: str
    group_code: str | None = None        # CO, PR, OA
    carc: str | None = None
    rarc: str | None = None
    msn: str | None = None               # MSN remark, for example "16.72"
    place_of_service: str | None = None
    in_scope: bool = False
    furnished: bool = False              # service was rendered to the beneficiary
    abn_on_file: bool | None = None      # ABN signed before furnishing a non-affirmed service
    ga_modifier: bool | None = None      # GA modifier present on the line


@dataclass(frozen=True)
class DenialClass:
    hcpcs: str
    queue: Queue
    reason: str
    remedy: str
    flags: tuple[str, ...] = ()


def classify_line(line: LineAdjudication) -> DenialClass:
    if line.carc is None:
        return DenialClass(line.hcpcs, Queue.NONE, "No denial on this line", "None")

    flags: list[str] = []

    if line.carc == "284" and line.rarc == "MA130":
        return DenialClass(line.hcpcs, Queue.CLAIM_CORRECTION,
                           "CARC 284 / MA130: UTN mismatch on the claim",
                           "Correct the UTN value or placement and resubmit the claim")

    if line.carc == "50" and line.msn == "16.26":
        if line.place_of_service is None:
            flags.append("Place of service not provided; cannot confirm the CWF edit applies")
        elif line.place_of_service not in ASSOCIATED_POS:
            # CWF's edit 710D only applies to these POS (BR 14205.33.1), so this denial does not fit.
            return DenialClass(line.hcpcs, Queue.MANUAL_REVIEW,
                               f"CARC 50 / MSN 16.26 on POS {line.place_of_service}, outside the CWF edit set",
                               "Route to a person: CWF edit 710D applies only to POS 11, 12, 19, 22, 24",
                               tuple(flags))
        return DenialClass(line.hcpcs, Queue.FOLLOW_PRIMARY,
                           "CARC 50 / MSN 16.26: associated service with a non-affirmed primary",
                           "Resolve the primary WISeR service decision first", tuple(flags))

    if line.carc == "16" and line.rarc == "M62":
        return DenialClass(line.hcpcs, Queue.ADR_RESPONSE,
                           "CARC 16 / M62: documentation request not answered",
                           "Respond to the documentation request within 45 days", tuple(flags))

    if line.carc == "39" and line.rarc == "N210":
        if line.furnished:
            flags.append("Service furnished after a non-affirmation: check ABN and GA modifier")
            if line.abn_on_file is False:
                flags.append("No ABN on file before furnishing a non-affirmed service")
            if line.ga_modifier is False:
                flags.append("GA modifier missing on a non-affirmed service")
        return DenialClass(line.hcpcs, Queue.APPEAL_REVIEW,
                           "CARC 39 / N210: claim denied after a non-affirmed prior authorization",
                           "Appeal the claim denial (N210: you may appeal this decision). The prior "
                           "authorization decision itself is not appealable.",
                           tuple(flags))

    if line.group_code == "CO" and line.in_scope and line.furnished:
        return DenialClass(line.hcpcs, Queue.APPEAL_REVIEW,
                           f"Post-payment CO denial (CARC {line.carc}) on a furnished in-scope service",
                           "Appeal eligible after confirming the service was furnished", tuple(flags))

    return DenialClass(line.hcpcs, Queue.MANUAL_REVIEW,
                       f"No WISeR rule matched CARC {line.carc}"
                       + (f" / RARC {line.rarc}" if line.rarc else ""),
                       "Route to a person; do not assume a WISeR cause", tuple(flags))
