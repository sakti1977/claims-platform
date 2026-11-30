# CMS verification record: WISeR rules

Checked against the CMS WISeR Provider & Supplier Operational Guide, Version 7.0 (last updated July 24, 2026), which includes Appendix B (ICD-10 indications as of April 24, 2026) and Section 10 (Claim Appeals); CMS Transmittal 13652 (CR 14205, February 23, 2026); and the WISeR FAQ.

Status key: **Verified** matches the source. **Changed** code was corrected. **Open** the source is silent or conflicting; needs a decision.

## Scope and dates

| Item | Our value | Source | Status |
|---|---|---|---|
| Model start | Services on or after 2026-01-15 | Guide 1.4: PA requests submitted on or after Jan 5, 2026 apply to services rendered on or after Jan 15, 2026 | **Changed** (PR #6): gate added |
| Participant states | TX, OK, NJ, OH, WA, AZ | Guide 1.4 | Verified |
| UTN validity | 120 days from decision date | Guide 4.3; WISeR Participant Guide | Verified |
| UTN length | 14 bytes | Guide 7.1: "the 14-byte UTN" | Verified |
| UTN placement, electronic | Loop 2300 REF*G1 (837); positions 1-18 for FISS input, repositioned to 19-32 | Guide 7.1 | Verified for 837 loop placement (REF*G1 is in our code); FISS positions verified |
| UTN placement, paper | CMS-1500 Item 23, positions 1-14 | Guide 7.1: "first 14 positions in item 23" | Verified |
| UTN character format | Length only checked | Guide 7.1 gives no format. Noridian JF (AZ/WA) says 14 digits, starts with zero, third character A-D. esMD says 14 alphanumeric. | **Open:** the sources conflict on character rules, and the JF rule is jurisdiction-specific. We enforce length only. |

## Primary codes (Appendix A)

| Code(s) | Our rule | Source | Status |
|---|---|---|---|
| 29877 | Knee arthroscopy | Table A1 | Verified |
| 64605, 64610 | Nerve tract lesions | Table A2 | Verified |
| 64568 | Vagus nerve stimulation | Table A3; Section 6.2.12 footnote 20 | Verified |
| 33276, 33277 | Phrenic nerve | Table A4 | Verified |
| 63655 | Electrical nerve stimulator | Table A5 | Verified |
| 53440, 53445, 53451, 53452, 57288 | Incontinence devices | Table A6 | Verified |
| 64561 | Sacral, requires 64590 | Table A7 footnote (a) | Verified |
| 64581 | Sacral, Appendix B indication | Table A7 | Verified |
| 54400, 54401, 54405 | Penile prosthesis | Table A8 | Verified |
| 22510–22515 | Vertebral augmentation | Table A9 | Verified |
| 62321, 62323, 64479, 64480, 64483, 64484 | Epidural | Table A10 footnote a applies to 62323 only: "when submitted for indications other than specified in the selected LCDs." An unlettered note refers ICD-10 codes to the LCD reference articles. | **Changed** (PR #6): routed to NEEDS_REVIEW. Indications depend on LCDs L39015, L39240, L36920, which we don't encode. |
| 22554 | Cervical fusion | Table A11: no LCD footnote. LCD numbers appear only in the table title. | Verified: stays in scope by code. Correctly not routed to review. |
| 64582 | Hypoglossal nerve stimulation | Table A12: no LCD footnote. LCD numbers appear only in the table title. | Verified: stays in scope by code |
| C8007, C8011 | Hypoglossal, DOS from 2026-04-06 | Table A12 "Date Information": "Subject to WISeR for dates of service on or after April 6, 2026" | Verified |
| 15271–15278 | Skin substitutes | Table A13 | Verified |
| C5271–C5278 | Not in our list | Removed per Table A13 | Verified |
| 22585 | Not in our list | Removed in version 3.0 | Verified |

Note: the earlier PR #6 description said that 22554 and 64582 "depend on LCD". The Version 7.0 footnotes do not support that, so this PR reverses it.

## Diagnoses (Appendix B, Version 7.0)

| Table | Our set | Source | Status |
|---|---|---|---|
| B1 vagus (NCD 160.18) | 14 codes: G40.011, G40.019, G40.111, G40.119, G40.211, G40.219, F31.32, F31.4, F31.81, F32.1, F32.2, F33.1, F33.2, Z00.6 | Table B1, row for row | **Verified** |
| B1 exclusion | G47.33 excluded | Table B1 preamble (removed February 2026) | Verified |
| B2 sacral (NCD 230.18) | 9 codes: N39.41, N39.42, N39.46, R33.8, R33.9, R35.0, R39.11, R39.14, R39.15 | Table B2, row for row | **Verified** |
| B3 skin substitutes (LCD L35041; CTP LCD L36690) | 41 codes: E08/E09/E10/E11/E13.621; I83.011–I83.228 (ulcer groups); I87.011–I87.333 | Table B3, row for row | **Verified** |
| B3 exclusion | L97.111–L97.826 excluded | Table B3 preamble (removed April 2026) | Verified |

## Denial codes (Transmittal 13652 and Guide Section 10)

| Code | Our classifier | Source | Status |
|---|---|---|---|
| CARC 39 + N210 | **Changed** (PR #7): claim denial routes to APPEAL_REVIEW | BR 14205.16.1: N210 "Alert: You may appeal this decision," with CARC 39, CO, MSN 16.72. Guide Section 10: a non-affirmed PA is not an appealable initial determination. Once the claim is submitted and denied, that denial is, and carries appeal rights. | Verified |
| CARC 16 + M62 | ADR_RESPONSE, respond within 45 days | BR 14205.18; MSN 16.74 | Verified |
| CARC 284 + MA130 | CLAIM_CORRECTION | BR 14205.21 and 14205.25: "no appeal rights are afforded… submit a new claim" | Verified |
| CARC 50 + MSN 16.26 | **Changed** (this PR): FOLLOW_PRIMARY when POS is 11, 12, 19, 22 or 24; MANUAL_REVIEW for any other POS; a flag when POS is missing | BR 14205.34 and 14205.35.1: CWF edit 710D / IUR 710D denies the associated service when the primary UTN is non-affirmed or no PAR was submitted. BR 14205.33.1: CWF edits associated services only in POS "11, 12, 19, 22, and 24." | Verified. The POS set comes from BR 14205.33.1. The guide does not list it, and its associated-code appendix is Appendix C, not B. |

## Open items

1. **UTN character format.** Sources conflict (digits vs alphanumeric; the JF rule about the leading zero and third character). Decide whether to enforce the JF pattern, which would apply only to JF jurisdictions.
2. **Associated-code appendix letter.** The Version 7.0 guide puts the associated codes in Appendix C (Tables C1 to C13), not Appendix B. Our code does not depend on this, but any doc or test referring to "Appendix B" for associated codes is wrong.
3. **Epidural LCD dependency.** Routed to review. Encoding the LCD indications needs the LCD articles L39015, L39240 and L36920.
4. **N142 remittance rule.** Payer guides and the X12 remittance code disagree on resubmitting denied claims (PR #3).
