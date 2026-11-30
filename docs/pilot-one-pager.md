# Pilot one-pager: claims ledger and payer-rule scrubbing

**Client:** [Hospital or RCM organization]
**Prepared:** [date]
**Status:** Draft for discussion. Nothing here is a commitment until scope and price are agreed.

## The problem

Claims fail in predictable ways: duplicate submissions, conflicting revisions, payer rules that change mid-cycle, and clearinghouse timeouts after a file was accepted. A correction sent to the wrong payer path turns a fixable denial into lost revenue or a compliance question.

## What we bring

A tested reference implementation of the control layer: a revisioned claim ledger, a deterministic scrubber with versioned payer rules, a durable dispatch outbox, response matching for 999, 277CA and 835, and a human gate on claims at or above $500. WISeR prior-authorization checks are included for Medicare pilots. The repo has 279 root tests and 103 WISeR tests, and the open items are listed in `docs/REMAINING.md`.

## Pilot scope

- One hospital, one payer route, one clearinghouse, 90 days.
- Adapt the EHR intake and the payer configuration for that route.
- Build the X12 5010 translators and clearinghouse adapter for that route only.
- Measure the clean claim rate and first-pass acceptance on the client's own claims.

**Out of scope:** other payers, other EHRs, WISeR compliance certification, 24/7 operations, and any use of real claim data before the BAA and security review are complete.

## What we need from the client

- A named owner with authority over the payer route.
- Answers to the payer questions in `docs/adoption_questions.md` for the pilot payer.
- A clearinghouse sandbox or test partner.
- Three months of claim and remittance history, de-identified or under the BAA.
- Decision on the open UTN format rule for its Medicare jurisdiction, if WISeR applies.

## Success measures

| Measure | How it is measured | Target |
|---|---|---|
| Clean claim rate (baseline) | Client's own definition, by payer and claim type | Baseline set in week 2 |
| First-pass acceptance on the pilot route | Payer acknowledgments | At or above the client's baseline; target 98% is a design goal |
| Held claim age | Time from hold to release or correction, p95 | Within the client's current median |
| Unmatched responses | Responses with no delivery match | Zero unexplained after reconciliation |
| Unapproved high-value submissions | Claims at or above $500 sent without human approval | Zero |

## Timeline

- Weeks 1–2: scope confirmed, payer answers collected, sandbox connected, baseline measured.
- Weeks 3–8: X12 translators and adapter built and tested against the sandbox; shadow run on historical claims.
- Weeks 9–12: live run on the pilot route with human approval; readout against the success measures.

Timeline length is a placeholder until the client's sandbox and payer answers are known.

## Risks

- **Payer rules differ from the guide.** The N142 rule and the UTN format are open. Mitigation: per-payer configuration, confirmed in writing before go-live.
- **Pilot-route validation not done.** The 837P and 837I builders and the 277CA and 835 readers exist and are tested on synthetic files, but not yet against a payer's test files or companion guide. Mitigation: the first phase is validating those formats on the pilot route; no live claims before it passes the sandbox.
- **PHI exposure.** Mitigation: allowlisted agent context, BAA, and a security review before any real data.

## Commercials

[Fixed fee for the pilot, or fee plus success component, to be set.]

## Next step

A 60-minute scoping call to confirm the payer route, the owner, and the data access. Then a written scope and price for approval.
