# What remains

Status as of 2 December 2026. This list is the single place that says what is still open, why it matters, and where in the repo it lives. Items marked **Decision** need a person to choose; **Build** needs code; **Measure** needs client data.

Verified locally: 299 root tests (pytest) and 103 WISeR tests pass; `python -m unittest discover` runs 196 tests. CI covers 3.10 to 3.13.

## A. Regulatory and payer decisions

| # | Item | Why it matters | Where | Type |
|---|---|---|---|---|
| A1 | UTN character format is unresolved. Sources conflict on digits versus alphanumeric, and the JF rule on the leading zero and third character is jurisdiction-specific. The code checks length only. | A wrong format rule can hold valid claims or pass invalid ones. | `docs/cms_verification.md` (open item 1); `wiser/utn.py` | Decision |
| A2 | Epidural LCD dependency is routed to review and not encoded. It needs LCDs L39015, L39240 and L36920. | Epidural claims can be scoped wrongly until encoded. | `docs/cms_verification.md` (open item 3); `wiser/test_cms_verification.py` (comment near line 28) | Build |
| A3 | N142 remittance rule: payer guides and the X12 remark code disagree on resubmitting denied claims. | Decides whether a denial is corrected by replacement or by a new original. | `docs/adoption_questions.md` section 1; `docs/cms_verification.md` (open item 4) | Decision, per payer |
| A4 | The Appendix B transcription came from a PDF text extraction. Each code still needs checking against the source PDF. | A transcription error changes which claims are in scope. | `wiser/appendix_b.py` (header note) | Measure |
| A5 | The associated-code appendix is Appendix C, not B. The code does not depend on it, but the docs need a check. | Low risk; avoids a wrong citation. | `docs/cms_verification.md` (open item 2) | Doc check |
| A6 | Each payer must answer the adoption questions: resubmission, voids, acknowledgments, filing windows, and the UTN format for its jurisdiction. | Payer answers set the configuration; they are not shared code. | `docs/adoption_questions.md` | Decision, per payer |

## B. Engineering build

| # | Item | Why it matters | Where | Type |
|---|---|---|---|---|
| B1 | Real X12 5010 translators. **Done:** ISA/GS/ST/SE/GE/IEA envelopes with count and control checks, and 999 build and parse (`x12.py`); 837P professional claim builder for one subscriber, with NPI check digit, ICD-10 and line validation, and frequency and REF*F8 handling (`x12_837p.py`). **Wired in as an opt-in:** `Ledger(path, formatter=ledger_formatter)` sends each delivery as an ISA/GS-wrapped 837P; the default still sends the synthetic body. Intake checks the 837P fields (`validate`), so an incomplete claim is refused before it is stored. Dispatch re-checks them. 277CA and 835 parsing (`x12_responses.py`): a 277CA is read as accepted (A2) or rejected (A3, A6, A7, A8), and an 835 gives its claim amounts, payer claim number and adjusted lines. Each claim is matched to its delivery by patient control number and payer. Unmatched claims are saved. 837I institutional claim builder (`x12_837i.py`): 005010X223A2 with type of bill, statement dates, CL1, principal and other diagnoses, optional MS-DRG, and revenue-coded SV2 lines, plus replacement and void frequencies. Opt-in through `ledger_institutional_formatter`. Revenue-only lines are skipped by the code-based scrub edits and the WISeR gate. **Still open:** 837I attending, operating and admitting providers, admission date, condition and occurrence codes, and ICD-10-PCS procedure codes; validation against the licensed 5010 guide and a payer companion guide; and checking the 277CA, 835 and 837I segment positions against a real payer file. | Nothing can be sent to or read from a real payer yet. | `x12.py`, `x12_837p.py`; `claims.py` (`format_demo_837` still produces the synthetic body used by dispatch); `docs/design.md` "Production integration scope" | Build |
| B12 | **Done.** Replacements and voids used our delivery ID in `REF*F8`. `Ledger.receive` now accepts `payer_claim_number` on a 277CA or 835, `dispatch` writes the newest one for the superseded claim, and a correction waits (stays staged) until that number is known. Covered by 5 tests that fail on the old behavior. | Payers can match corrections to the original claim. | `claims.py` (`receive`, `dispatch`, `_payer_claim_number`); `test_replacement_void.py` | Done |
| B2 | **Built. Vendor selected: Optum; confirmation deferred.** `gateway_http.py` implements the gateway contract over HTTP: a 409 with the same digest counts as success, a 4xx is a refusal, and a 5xx, timeout or network error is an unknown outcome that the ledger reconciles rather than resends. `runner.py --gateway http` runs it, with the token in `CLAIMS_GATEWAY_TOKEN`. Tested through a real local HTTP server. **Still open:** Optum publishes no payload digest, so the confirmation rule has to change: a send is confirmed by a Claim Status lookup that matches our control number and the traceId returned in the submission's `meta`. That rule is weaker than a digest and needs a decision. Also open: the sandbox request (client ID and secret, which only the user can request), and the endpoints and field names, which are still placeholders. | Cannot send to Optum until the rule is agreed and the sandbox is tested. | `gateway_http.py`, `runner.py` | Build (done apart from vendor confirmation) |
| B3 | EHR intake adapters. Intake today takes a dictionary. | Each hospital EHR needs its own mapping. | `claims.py` (`Ledger.intake`); `docs/design.md` | Build |
| B4 | **Built, pending a decision on the role map.** An append-only `audit` table (schema version 4, with triggers that refuse UPDATE and DELETE) records each approval, link, dismissal, reopen, publish and activation, with actor, time and detail, in the same transaction as the action. `Ledger(roles=...)` enforces a role for each gated action and records each refusal. With no role map, actions are recorded but not refused. **Still open:** who holds which role is a decision for the client; there is no login or identity provider, so actors are whatever the caller passes; a single shared role map in production; and the timestamp source is the host clock. | Actors are trusted names, not authenticated users. | `claims.py` (`ROLE_FOR_ACTION`, `_check`, `_record`, `audit_log`), `worker.py` (`reopen`) | Build (done apart from identity)
| B5 | Worker scheduling. **Done:** `worker.py` drains the outbox, retries with backoff, never resends an unconfirmed delivery, and escalates. `runner.py` runs one pass per invocation under an exclusive lock, so overlapping timer firings are skipped rather than racing; the lock is released if the process dies. Example systemd units are in `deploy/`. **Still open:** the runner only wires the simulated gateway, so the timer cannot send to a real clearinghouse until B2 exists. Lock is Linux and macOS only. | Scheduling is not yet proven under a real timer. | `runner.py`, `worker.py`, `deploy/` | Build (done apart from B2)
| B6 | **Done.** Reconciliation for unmatched responses. A 277CA or 835 that arrives before its claim is sent is now matched when the claim is dispatched, by payer and patient control number (unless a person dismissed it). `Ledger.review_queue()` lists what is still unmatched with its candidate deliveries; `link_response` attaches one to a sent delivery, and a different patient control number needs a stated reason; `dismiss_response` closes one with a reason. Decisions are recorded in the `review` table (schema version 3). **Still open:** who works the queue and in what tool (no UI); a timestamp and audit trail for each decision (B4). | Unmatched responses no longer wait without a human path. | `claims.py` (`review_queue`, `link_response`, `dismiss_response`, `_link_responses`) | Build (done)
| B7 | **Partly done.** `metrics.py` gives a read-only `snapshot()`: deliveries by state, unconfirmed sends, escalations, retrying deliveries, review queue, age of the oldest held or staged claim, and receipt time. Timestamps (`created_at`, `received_at`) come from schema version 5; deliveries from before that have no timestamp and are counted as untimed. `alerts()` takes an optional held-age limit. Filing deadlines (`timely_filing.py`, demo rules only) give days left for held and staged claims, and count claims with no verified rule; `alerts()` takes an optional warning window for filing deadlines. Tested, with mutation checks. **Still open:** an agreed held-age limit (a business decision), and export of these counts to a monitoring system. | The production targets for held-claim age and receipt time can now be tracked, once a limit is agreed. | `metrics.py`, `test_metrics.py`, `migrations` step 5 in `claims.py`; targets in `docs/design.md` | Build (partly done) |
| B8 | Load test against the 50 and 150 claims per second targets. | The targets are engineering goals, not measured results. | `docs/design.md` (production targets) | Measure |
| B9 | Effective-dated edit imports from authoritative sources. Bundles are versioned, but nothing imports them. | Rule updates are manual today. | `claims.py` (rule bundles, `publish` and `activate`) | Build |
| B10 | Agent layer beyond the policy. `agent_policy.py` and `agent_context.py` are deterministic; there is no production model call path. | The agent design is not yet tested in use. | `agent_policy.py`; `agent_context.py` | Build |
| B11 | **Done.** Apache 2.0 licence (`LICENSE`, PR #21). | Settled. | Repo root | Done |

## C. Measurements the sample cannot provide

| # | Item | Why it matters | Where | Type |
|---|---|---|---|---|
| C1 | Clean claim rate. The sample uses 85%, which is a placeholder. | It sizes the manual-review queue. Measure it with one definition. | `docs/assumptions.md` | Measure, client data |
| C2 | Model tier accuracy and cost. The tier mapping in `classify()` has not been measured. | A cheap tier is only safe where accuracy is measured. The docstring now says so. | `model_router.py`; `docs/assumptions.md` (router section) | Measure |
| C3 | Dates in the 2026 standards section of the agent chapter (MCP, A2A, ADK and others) are not verified. | Wrong dates in a published chapter damage credibility. | Google Doc "The Architecture of AI Agents" (not in this repo) | Doc check |

## D. Compliance and commercial

| # | Item | Why it matters | Where | Type |
|---|---|---|---|---|
| D1 | HIPAA and security review. PHI handling is designed as an allowlist, not reviewed. | Required before any real claim data is used. | `agent_context.py` (allowlist) | Decision |
| D2 | Business associate agreement and data-handling terms with each pilot client. | Required before real data. | Not in the repo | Decision |
| D3 | Pilot scope and price. | The client needs a fixed scope to approve. | `docs/pilot-one-pager.md` | Decision |

## Done in this pass

- Removed the four local SQLite files from the working tree. They were gitignored and are now in `/home/claude/archive/claims-platform-local-db/`, outside the repo.
- Removed `__pycache__` and `.pytest_cache` folders.
- Extended `.gitignore` for pytest, `*.pyc`, egg-info and macOS files.
- Added `requirements-dev.txt` and a CI workflow that runs both suites on Python 3.10 to 3.13.
- Corrected the README unit test count (20 to 37) and linked the new docs.
- Corrected the `model_router.py` docstring. It said an eval harness checks the tier mapping. No such check exists; `test_agent_claims.py` tests trap scenarios only.
- Added schema versioning (`migrations.py`). The ledger records `PRAGMA user_version`, upgrades files in place, and refuses files it cannot read, with a message. The outbox table is version 2.
- Added the outbox worker (`worker.py`) with 9 tests. A mutation check that disabled escalation made two of them fail, so the tests exercise the logic.
- Added X12 envelopes and 999 handling (`x12.py`) with 12 tests. A 999 links to the delivery it acknowledges through `Ledger.receive`.
