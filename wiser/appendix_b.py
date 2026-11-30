"""WISeR Appendix B: ICD-10-CM indications, as of 24 April 2026 (Provider & Supplier Guide).

Each table narrows a set of CPT/HCPCS codes. A claim line for a code in one of these
categories is in scope only if at least one of its diagnoses appears in the table.

Source: CMS WISeR Provider & Supplier Guide, Appendix B ("ICD-10 Indications for Relevant
WISeR Items and Services as of April 24, 2026"), Tables B1-B3.

Notes from the source document:
  - Tables contain ICD-10-CM codes only. None lists CPT or HCPCS codes.
  - G47.33 was removed from Table B1; L97.111-L97.826 were removed from Table B3.
  - These sets were transcribed from a text extraction of the PDF. Verify each code
    against the PDF before production, especially Table B3, which is long.
"""
from __future__ import annotations

# Table B1: Vagus Nerve Stimulation (NCD 160.18) -> CPT 64568
TABLE_B1_VNS = frozenset({
    "G40.011", "G40.019", "G40.111", "G40.119", "G40.211", "G40.219",
    "F31.32", "F31.4", "F31.81", "F32.1", "F32.2", "F33.1", "F33.2",
    "Z00.6",
})

# Table B2: Sacral Nerve Stimulation (NCD 230.18) -> CPT 64561, 64581
TABLE_B2_SACRAL = frozenset({
    "N39.41", "N39.42", "N39.46",
    "R33.8", "R33.9", "R35.0", "R39.11", "R39.14", "R39.15",
})

# Table B3: Bioengineered skin substitutes (LCD L35041) and CTPs, lower extremities
# (LCD L36690) -> HCPCS 15271-15278
TABLE_B3_SKIN_SUBSTITUTE = frozenset({
    "E08.621", "E09.621", "E10.621", "E11.621", "E13.621",
    "I83.011", "I83.012", "I83.013", "I83.014", "I83.015", "I83.018",
    "I83.021", "I83.022", "I83.023", "I83.024", "I83.025", "I83.028",
    "I83.211", "I83.212", "I83.213", "I83.214", "I83.215", "I83.218",
    "I83.221", "I83.222", "I83.223", "I83.224", "I83.225", "I83.228",
    "I87.011", "I87.012", "I87.013",
    "I87.031", "I87.032", "I87.033",
    "I87.311", "I87.312", "I87.313",
    "I87.331", "I87.332", "I87.333",
})
