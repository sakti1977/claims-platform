"""WISeR denial classifier: routes adjudicated lines to the right work queue.

Non-affirmations are not appealable. Their remedies are resubmission or peer-to-peer review.
Appeal rights attach only after a service is furnished and the claim denies. So each denial
must go to a queue that matches its remedy.

Codes come from CR 14205 / Transmittal 13652, as recorded in the research notes:
  CARC 39 + RARC N210      pre-payment request not affirmed (MSN 16.72)
  CARC 16 + RARC M62       additional documentation request not answered (MSN 16.74)
  CARC 284 + RARC MA130    UTN mismatch on the claim (MSN 16.xx, claim correction)
  CARC 50 + MSN 16.26      associated service denied because its primary WISeR service was not
                           affirmed or denied (POS 11, 12, 19, 22, 24 only)

No WISeR-specific CARC or RARC exists, so a denial that matches none of these rules goes to
MANUAL_REVIEW rather than being guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Queue(Enum):
    NONE = "none"
    NON_AFFIRMATION = "non_affirmation"        # resubmit or peer-to-peer; not appealable
    ADR_RESPONSE = "adr_response"              # documentation request, respond within 45 days
    CLAIM_CORRECTION = "claim_correction"      # fix UTN and resubmit the claim
    FOLLOW_PRIMARY = "follow_primary"          # resolve the primary WISeR service first
    APPEAL_REVIEW = "appeal_review"            # post-payment denial on furnished service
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
        if line.place_of_service and line.place_of_service not in ASSOCIATED_POS:
            flags.append(f"POS {line.place_of_service} is outside the associated-service POS list")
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
        return DenialClass(line.hcpcs, Queue.NON_AFFIRMATION,
                           "CARC 39 / N210: pre-payment request not affirmed",
                           "Resubmit with new documentation or request peer-to-peer review; not appealable",
                           tuple(flags))

    if line.group_code == "CO" and line.in_scope and line.furnished:
        return DenialClass(line.hcpcs, Queue.APPEAL_REVIEW,
                           f"Post-payment CO denial (CARC {line.carc}) on a furnished in-scope service",
                           "Appeal eligible after confirming the service was furnished", tuple(flags))

    return DenialClass(line.hcpcs, Queue.MANUAL_REVIEW,
                       f"No WISeR rule matched CARC {line.carc}"
                       + (f" / RARC {line.rarc}" if line.rarc else ""),
                       "Route to a person; do not assume a WISeR cause", tuple(flags))
