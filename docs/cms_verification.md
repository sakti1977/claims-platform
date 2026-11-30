# CMS verification record: WISeR rules

Checked against the CMS WISeR Provider & Supplier Guide (Appendix A tables as of July 24, 2026; Appendix B as of April 24, 2026), CMS Transmittal 13652 (CR 14205, February 23, 2026), and the WISeR FAQ.

Status key: **Verified** matches the source. **Changed** code was corrected to the source. **Conflict** the source disagrees with our policy; needs a decision. **Open** not confirmed from the source.

## Scope and dates

| Item | Our value | Source | Status |
|---|---|---|---|
| Model start | Services on or after 2026-01-15 | Guide 1.4; FAQ | **Changed:** the start-date gate was missing. Now enforced in `evaluate_line`. |
| Participant states | TX, OK, NJ, OH, WA, AZ | Guide 1.4 | Verified |
| UTN validity | 120 days from decision date | Guide 4.3 | Verified |
| UTN length | 14 bytes | Not stated in the guide | **Open:** the guide assigns the UTN and gives no length or format. |

## Primary codes (Appendix A)

| Code(s) | Our rule | Source | Status |
|---|---|---|---|
| 29877 | Knee arthroscopy | Table A1 | Verified |
| 64605, 64610 | Nerve tract lesions | Table A2 | Verified |
| 64568 | Vagus nerve stimulation | Table A3 | Verified |
| 33276, 33277 | Phrenic nerve | Table A4 | Verified |
| 63655 | Electrical nerve stimulator | Table A5 | Verified |
| 53440, 53445, 53451, 53452, 57288 | Incontinence devices | Table A6 | Verified |
| 64561 | Sacral, requires 64590 | Table A7, footnote (a) | Verified |
| 64581 | Sacral, Appendix B indication | Table A7 | Verified |
| 54400, 54401, 54405 | Penile prosthesis | Table A8 | Verified |
| 22510–22515 | Vertebral augmentation | Table A9 | Verified |
| 62321, 62323, 64479, 64480, 64483, 64484 | Epidural | Table A10 | **Changed:** routed to NEEDS_REVIEW. Footnote (a) defers indications to LCDs, which we don't encode. |
| 22554 | Cervical fusion | Table A11 (LCDs L39741, L39758, L39793) | **Open:** the LCD reference is listed, and the guide doesn't say whether indications are gated. Same question as Table A10; decide before go-live. |
| 64582 | Hypoglossal | Table A12 (LCDs) | Verified; LCD question open as above |
| C8007, C8011 | Hypoglossal, dates of service from 2026-04-06 | Table A12 | Verified |
| 15271–15278 | Skin substitutes | Table A13 | Verified |
| C5271–C5278 | Not in our list | Removed per Table A13 | Verified |
| 22585 | Not in our list | Removed in version 3.0 | Verified |

## Diagnoses (Appendix B)

| Table | Our set | Source | Status |
|---|---|---|---|
| B1 vagus | G40.011–G40.219, F31.x, F32.x, F33.x, Z00.6 | Transcribed from the PDF | **Open:** the guide's text extraction doesn't show the table rows. Confirm the list against the PDF. |
| B1 exclusion | G47.33 excluded | Footnote 20; Table B1 note | Verified |
| B2 sacral | N39.41, N39.42, N39.46, R33.8, R33.9, R35.0, R39.11, R39.14, R39.15 | Transcribed | **Open:** confirm against the PDF |
| B3 skin | E08/E09/E10/E11/E13.621; I83.0x, I83.2x, I87.0x, I87.3x | Guide Appendix B notes | Verified at category level. L97.111–L97.826 removed April 2026, and our set excludes them. |

## Denial codes (Transmittal 13652)

| Code | Meaning in our classifier | Source | Status |
|---|---|---|---|
| CARC 39 + N210 | Non-affirmation, resubmit or peer-to-peer | BR 14205.16.1, MSN 16.72 | Verified for the code pair. **Conflict:** the N210 alert text reads "You may appeal this decision." Our classifier and remedy say non-affirmations are not appealable. Decide which applies. |
| CARC 16 + M62 | Documentation request, 45-day response | BR 14205.18, MSN 16.74 | Verified |
| CARC 284 + MA130 | UTN mismatch, claim correction | BR 14205.21 and 14205.25 | Verified. MA130 says no appeal rights and a new claim must be submitted, which matches CLAIM_CORRECTION. |
| CARC 50 + MSN 16.26 | Associated service, follow primary | BR 14205.34 and 14205.35.1 | Verified for the code pair. **Open:** the POS list (11, 12, 19, 22, 24) is from earlier research, not the transmittal. |

## Open decisions before go-live

1. **N210 appeal conflict.** Decide whether a non-affirmation is appealable. The code currently follows the earlier research, and the transmittal text says otherwise.
2. **LCD-gated codes** (22554, 64582, C8007, C8011 and the epidural set). Decide whether to route them all to review until the LCD indications are encoded.
3. **Appendix B transcription.** Confirm Tables B1 and B2 against the PDF.
4. **UTN length.** Confirm the 14-byte format from the MAC or clearinghouse specification.
5. **CARC 50 POS list.** Confirm against the transmittal or the MAC guidance.
6. **N142 remittance rule.** Payers' guides and the X12 remittance code disagree on denied-claim replacement (see PR #3).
