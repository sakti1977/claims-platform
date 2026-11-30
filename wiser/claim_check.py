"""End-to-end WISeR verdict for one claim.

Runs scope triage on every line, derives whether the claim requires a UTN, then validates
the UTN placement, count and validity window. Returns one verdict:

  READY         Nothing to do. Either out of scope with no UTN, or in scope with a valid UTN.
  NEEDS_REVIEW  A line could not be decided (for example, no diagnoses were supplied).
                Nothing is blocking yet, but a person should decide before submission.
  BLOCKED       A UTN problem: missing, duplicated, malformed, outside the validity window,
                or present on a claim that is not in scope.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from scope import ScopeResult, ScopeStatus, evaluate_line
from utn import ClaimFormat, ClaimUtnCheck, validate_claim_utn


class Verdict(Enum):
    READY = "ready"
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class ClaimLine:
    hcpcs: str
    date_of_service: date


@dataclass(frozen=True)
class Claim:
    claim_format: ClaimFormat
    state: str
    lines: tuple[ClaimLine, ...]
    diagnoses: frozenset[str] = frozenset()
    utns: tuple[str, ...] = ()
    decision_date: date | None = None  # date the participant made the affirmation


@dataclass(frozen=True)
class ClaimVerdict:
    verdict: Verdict
    utn_required: bool
    line_results: tuple[tuple[ClaimLine, ScopeResult], ...]
    issues: tuple[str, ...] = field(default_factory=tuple)

    @property
    def in_scope_lines(self) -> list[ClaimLine]:
        return [line for line, r in self.line_results if r.status is ScopeStatus.IN_SCOPE]


def check_claim(claim: Claim) -> ClaimVerdict:
    billed = frozenset(line.hcpcs for line in claim.lines)

    line_results = tuple(
        (
            line,
            evaluate_line(
                line.hcpcs,
                state=claim.state,
                date_of_service=line.date_of_service,
                billed_codes=billed,
                diagnoses=claim.diagnoses,
            ),
        )
        for line in claim.lines
    )

    in_scope = [line for line, r in line_results if r.status is ScopeStatus.IN_SCOPE]
    undecided = [line for line, r in line_results if r.status is ScopeStatus.NEEDS_REVIEW]
    utn_required = bool(in_scope)

    # The validity window must hold for every in-scope date of service. Checking the
    # earliest and latest together covers the whole span.
    issues: list[str] = []
    if in_scope:
        in_scope_dates = [line.date_of_service for line in in_scope]
        probe_dates = {min(in_scope_dates), max(in_scope_dates)}
    else:
        probe_dates = {None}
    for dos in probe_dates:
        check = ClaimUtnCheck(
            claim_format=claim.claim_format,
            utns_on_claim=claim.utns,
            utn_required=utn_required,
            decision_date=claim.decision_date,
            date_of_service=dos,
        )
        issues.extend(validate_claim_utn(check))
    issues = list(dict.fromkeys(issues))  # dedupe, keep order

    if issues:
        verdict = Verdict.BLOCKED
    elif undecided:
        verdict = Verdict.NEEDS_REVIEW
    else:
        verdict = Verdict.READY

    if undecided and not issues:
        issues = [
            f"{line.hcpcs} on {line.date_of_service} could not be decided: "
            f"{r.reason}"
            for line, r in line_results if r.status is ScopeStatus.NEEDS_REVIEW
        ]

    return ClaimVerdict(verdict, utn_required, line_results, tuple(issues))
