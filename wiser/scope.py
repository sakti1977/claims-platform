"""WISeR scope triage: decides whether a claim line is in WISeR scope.

Scope is a (HCPCS x ICD-10 x place of service x state x date) test, not a flat code list.
Rules come from the WISeR research notes (Appendix A as of 24 Jul 2026, CR 14205 program
numbers, the 6 Apr 2026 code change, the 2026 exclusions) and Appendix B (ICD-10 indications,
as of 24 Apr 2026, in appendix_b.py).

Known gaps, deliberately not guessed:
  - Deep brain stimulation (NCD 160.24) and percutaneous lumbar decompression (NCD 150.13)
    were deferred in April 2026, so no rules are active for them.
  - Gold carding is not published, so no exemption logic is applied.
  - Appendix B covers only three categories. Knee arthroscopy (29877) has no Appendix B
    table, so it is decided on state and code alone.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from appendix_b import TABLE_B1_VNS, TABLE_B2_SACRAL, TABLE_B3_SKIN_SUBSTITUTE

PARTICIPANT_STATES = frozenset({"TX", "OK", "NJ", "OH", "WA", "AZ"})
SKIN_SUBSTITUTE_STATES = frozenset({"NJ", "OH", "OK", "TX"})
MODEL_START = date(2026, 1, 15)  # services on or after this date; CMS Guide section 1.4
HYPOGLOSSAL_C_CODE_EFFECTIVE = date(2026, 4, 6)
EXCLUDED_DX_FOR_VAGUS = frozenset({"G47.33"})  # 64568 + G47.33 is excluded


class ScopeStatus(Enum):
    IN_SCOPE = "in_scope"
    OUT_OF_SCOPE = "out_of_scope"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True)
class ScopeResult:
    status: ScopeStatus
    category: str | None
    reason: str

    @property
    def utn_required(self) -> bool:
        """True only when the line is definitively in scope."""
        return self.status is ScopeStatus.IN_SCOPE


@dataclass(frozen=True)
class CodeRule:
    category: str
    cr14205_program: int
    codes: frozenset[str]
    states: frozenset[str] = PARTICIPANT_STATES
    indication_table: frozenset[str] | None = None  # Appendix B diagnoses, if any
    requires_codes: frozenset[str] = frozenset()    # must be billed alongside
    effective_from: date | None = None              # for codes added later
    needs_lcd_check: bool = False                   # indications sit in LCD articles, not here


RULES: tuple[CodeRule, ...] = (
    CodeRule("Arthroscopic lavage/debridement, osteoarthritic knee", 520,
             frozenset({"29877"})),
    CodeRule("Induced lesions of nerve tracts", 516, frozenset({"64605", "64610"})),
    CodeRule("Vagus nerve stimulation", 515, frozenset({"64568"}),
             indication_table=TABLE_B1_VNS),
    CodeRule("Phrenic nerve stimulator", 513, frozenset({"33276", "33277"})),
    CodeRule("Electrical nerve stimulators", 511, frozenset({"63655"})),
    CodeRule("Incontinence control devices", 522,
             frozenset({"53440", "53445", "53451", "53452", "57288"})),
    CodeRule("Sacral nerve stimulation, urinary incontinence", 512,
             frozenset({"64561"}), indication_table=TABLE_B2_SACRAL,
             requires_codes=frozenset({"64590"})),
    CodeRule("Sacral nerve stimulation, urinary incontinence", 512,
             frozenset({"64581"}), indication_table=TABLE_B2_SACRAL),
    CodeRule("Diagnosis and treatment of impotence", 523,
             frozenset({"54400", "54401", "54405"})),
    CodeRule("Percutaneous vertebral augmentation", 518,
             frozenset({"22510", "22511", "22512", "22513", "22514", "22515"})),
    CodeRule("Epidural steroid injections", 517,
             frozenset({"62321", "62323", "64479", "64480", "64483", "64484"}),
             needs_lcd_check=True),  # Table A10 defers indications to LCDs L39015, L39240, L36920
    CodeRule("Cervical fusion", 519, frozenset({"22554"})),
    CodeRule("Hypoglossal nerve stimulation (OSA)", 521, frozenset({"64582"})),
    CodeRule("Hypoglossal nerve stimulation (OSA)", 521,
             frozenset({"C8007", "C8011"}), effective_from=HYPOGLOSSAL_C_CODE_EFFECTIVE),
    CodeRule("Skin substitutes / CTPs, lower-extremity wounds", 525,
             frozenset({"15271", "15272", "15273", "15274", "15275", "15276", "15277", "15278"}),
             states=SKIN_SUBSTITUTE_STATES, indication_table=TABLE_B3_SKIN_SUBSTITUTE),
)


def evaluate_line(
    hcpcs: str,
    *,
    state: str,
    date_of_service: date,
    billed_codes: frozenset[str] = frozenset(),
    diagnoses: frozenset[str] = frozenset(),
) -> ScopeResult:
    """Decide scope for one claim line.

    billed_codes: all HCPCS/CPT codes on the claim, for paired-code rules.
    diagnoses: all ICD-10-CM codes on the claim, for Appendix B and exclusions.
    """
    state = state.upper()
    if date_of_service < MODEL_START:
        return ScopeResult(ScopeStatus.OUT_OF_SCOPE, None,
                           f"Services before {MODEL_START} are not subject to WISeR")
    if state not in PARTICIPANT_STATES:
        return ScopeResult(ScopeStatus.OUT_OF_SCOPE, None,
                           f"State {state} is not a WISeR participant state")

    for rule in RULES:
        if hcpcs not in rule.codes:
            continue
        if state not in rule.states:
            return ScopeResult(ScopeStatus.OUT_OF_SCOPE, rule.category,
                               f"{hcpcs} is only in scope in {sorted(rule.states)}")
        if rule.effective_from and date_of_service < rule.effective_from:
            return ScopeResult(ScopeStatus.OUT_OF_SCOPE, rule.category,
                               f"{hcpcs} applies to dates of service on or after {rule.effective_from}")
        if rule.requires_codes and not (rule.requires_codes & billed_codes):
            return ScopeResult(ScopeStatus.OUT_OF_SCOPE, rule.category,
                               f"{hcpcs} is in scope only when billed with {sorted(rule.requires_codes)}")
        if hcpcs == "64568" and (diagnoses & EXCLUDED_DX_FOR_VAGUS):
            return ScopeResult(ScopeStatus.OUT_OF_SCOPE, rule.category,
                               "64568 with G47.33 is excluded")
        if rule.needs_lcd_check:
            return ScopeResult(ScopeStatus.NEEDS_REVIEW, rule.category,
                               f"{hcpcs} indications are set in LCD articles, which are not encoded here")
        if rule.indication_table is not None:
            if not diagnoses:
                return ScopeResult(ScopeStatus.NEEDS_REVIEW, rule.category,
                                   f"{hcpcs} needs diagnoses to check Appendix B")
            if not (diagnoses & rule.indication_table):
                return ScopeResult(ScopeStatus.OUT_OF_SCOPE, rule.category,
                                   f"{hcpcs} has no Appendix B indication on the claim")
        return ScopeResult(ScopeStatus.IN_SCOPE, rule.category,
                           f"{hcpcs} matches CR 14205 program {rule.cr14205_program}")

    return ScopeResult(ScopeStatus.OUT_OF_SCOPE, None, f"{hcpcs} is not on the WISeR code list")
