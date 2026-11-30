# Sample assumptions and their sources

This repository is a sample. Its numbers are placeholders for design, not measured results. Each assumption below says what the sample uses, what public sources say, and what a real client must measure.

## Clean claim rate: sample 85%

**What the sample uses:** a clean claim rate of 85% in the design example that sizes the manual-review queue.

**What public sources say:**

- The metric is defined as the percentage of healthcare claims accepted and paid by a payer on first submission, without edits or rejections.
- Definitions vary. One RCM vendor describes the HFMA formula as claims that pass scrubber edits with no manual work ÷ claims that enter the scrubber, which measures the pre-submission scrubber, not payer acceptance. A separate first-pass resolution metric measures payer acceptance. Pick one definition and use it consistently.
- Reported benchmarks vary by source. One vendor cites HFMA benchmarks best-in-class clean claim rate at 95% to 98%, while many hospitals average closer to 85% to 90%. Other vendors set 95% as the target. The sources are vendor pages, not HFMA's own publication. I didn't retrieve HFMA's MAP Keys definition directly.

**Reading:** 85% sits at the low end of commonly reported hospital averages and well below the 95% target. It is a reasonable placeholder for a pessimistic design case. A client should replace it with its own measured rate, using the definition it has chosen.

**What to measure:** the client's clean claim rate by payer and by claim type, over at least three months, using its own scrubber and payer acknowledgments.

## Router model tiers

Not researched in this pass. The sample's tiered model routing (cheaper model for routine checks, stronger model for escalations) is a design assumption. It is unmeasured and should be checked against the client's own accuracy and cost data before use.

## Sources

- Firstsource, Clean Claim Rate glossary: https://www.firstsource.com/insights/glossary/clean-claim-rate
- Medical Billing Select, RCM benchmarks 2026 (definitions and formula comparison): https://medicalbillingselect.com/medical-billing-benchmarks/
- Vizier Health, Clean Claim Rate glossary: https://vizier.health/glossary/clean-claim-rate/
- Revco Solutions, RCM KPI guide: https://revcosolutions.com/wp-content/uploads/2025/12/Revco-Solutions-RCM-Benchmarks-E-Book.pdf
