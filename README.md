# Claims Platform

A Python reference implementation for durable hospital claims intake, payer-rule scrubbing, clearinghouse dispatch, and response reconciliation.

## Why this project exists

The platform is designed around common healthcare claims failure modes: repeated submissions, conflicting claim revisions, payer rules that change during processing, and clearinghouse timeouts after a file has already been accepted.

The repository provides a runnable SQLite reference implementation. Synthetic data is used throughout.

## What it demonstrates

- Immutable, revisioned claim intake
- Idempotent handling of identical replays
- Detection of conflicting payloads for the same claim revision
- Versioned payer-rule bundles and effective-dated edits
- Stale-work fencing when payer routing changes
- A durable dispatch outbox with payload digests
- Recovery from lost clearinghouse receipts
- Matching of 999, 277CA, and 835 response events
- A read-only evidence surface for exception triage

## Workflow

```mermaid
flowchart TD
    EHR[Hospital EHR] -->|Claim revision| Ledger[Claim and rule ledger]
    Ledger --> Scrub[Deterministic scrubber]
    Rules[Versioned payer rules] --> Scrub
    Scrub -->|Findings| Held[Held for exception review]
    Scrub -->|No findings| Outbox[Durable outbox]
    Outbox -->|Synthetic 837| Gateway[Clearinghouse simulator]
    Gateway -->|999 / 277CA / 835| Inbound[Response processor]
    Inbound --> Ledger
```

A clean claim can be staged and dispatched immediately. A held claim remains available for a corrected revision. Responses are deduplicated and matched back to the delivery, while unmatched events remain saved for reconciliation.

## Core scenarios

The scenario tests cover:

- Duplicate intake and conflicting replay payloads
- Lost receipts after a successful clearinghouse send
- Repeated and unmatched response events
- Payer-rule changes and rollback of staged work
- Effective-dated unit and code-pair edits
- Stale dispatch prevention after rule activation
- Human approval bound to the reviewed claim revision
- Responses that arrive before a send are linked when it is recorded
- Agent guide: dry-run scrub, policy decisions, model routing, PHI-free context
- WISeR claim checks, denial queues, and remedies
- Medicare claims held when the contract is wrong or cannot be decided
- Ready claims waiting for a provider's EDI enrollment, released when it is approved

## Quick start

### Requirements

- Python 3.10 or newer
- No third-party runtime dependencies for the SQLite implementation

### Run the test suite

```sh
pip install pytest
python -m pytest -q          # root suite: ledger, agent guide, scenario tests
python -m pytest -q wiser    # WISeR claim checks, denial queues, remedies
```

`python -m unittest -v` runs the root scenario and agent guide tests (248 tests). It does not discover the `wiser/` tests, so run those with pytest.

CI runs both pytest suites on Python 3.10 to 3.13 for every push and pull request (`.github/workflows/tests.yml`).

### Try the SQLite implementation

```python
from claims import Ledger, SimulatedClearinghouse

ledger = Ledger("ledger.db")
clearinghouse = SimulatedClearinghouse("gateway.db")

ledger.publish("v1", {})
ledger.activate("demo-payer", "v1")

claim_id = ledger.intake({
    "hospital": "demo-hospital",
    "source": "claim-001",
    "revision": 1,
    "payer": "demo-payer",
    "type": "I",
    "service_date": "2026-11-01",
    "lines": [{"code": "DEMO1", "units": 1, "cents": 12000}],
})

findings, delivery_id = ledger.stage(claim_id)
if not findings:
    ledger.dispatch(delivery_id, clearinghouse)
```

## Interactive workflow

Open [the claims workflow replay](docs/claims-workflow.html) directly in a browser to explore:

- A successful clean claim
- A clearinghouse timeout with a lost receipt
- A payer-rule rollback that invalidates staged work

## Repository layout

- `claims.py` — SQLite claim ledger, scrubber, human approval gate, outbox, response processor, and clearinghouse simulator
- `agent_policy.py` — dry-run decision: hold, commit candidate, or escalate
- `model_router.py` — routes held claims to a model tier by complexity
- `agent_context.py` — allowlisted, PHI-free view of a claim for agent prompts
- `wiser/` — WISeR UTN, scope, denial, and remedy checks on synthetic claims; `wiser/ledger_gate.py` runs the WISeR verdict inside the ledger's scrub, so a WISeR problem holds the claim; `wiser/denial_gate.py` routes 835 remittance lines to work queues and validates them on arrival
- `migrations.py` — schema versions in `PRAGMA user_version`; steps run in order, and a file it cannot upgrade is refused with a message
- `worker.py` — outbox worker: sends staged deliveries, settles unknown ones without resending, retries with backoff, and escalates to a person
- `x12.py` — ISA/GS/ST envelopes with count and control-number checks, and 999 build and parse linked to the ledger
- `x12_837p.py` — 837P professional claim builder for one subscriber: NPI check digit, ICD-10 and line validation, original, replacement and void frequencies, and REF*F8 for the payer claim number. Pass `Ledger(path, formatter=ledger_formatter)` to send it: each delivery becomes an ISA/GS-wrapped 837P. The default formatter still sends the synthetic body. Intake refuses a claim that fails the 837P checks, before it is stored.
- `x12_837i.py` — 837I institutional claim builder (005010X223A2): type of bill and frequency in CLM05, statement dates, CL1, principal and other diagnoses, optional MS-DRG, and revenue-coded SV2 lines. Opt-in through `ledger_institutional_formatter`; intake refuses an incomplete claim. Tested in `test_x12_837i.py`. Not covered: attending and operating providers, admission date, ICD-10-PCS procedure codes.
- `review` queue (`Ledger.review_queue`, `link_response`, `dismiss_response`) — unmatched 277CA and 835 responses wait here with their candidate deliveries until a person links one to a sent delivery or dismisses it with a reason. Dispatch matches a waiting response by payer and patient control number.
- `audit` table — append-only record of each approval, link, dismissal, reopen, publish and activation, with actor, time and detail. `Ledger(roles=...)` refuses gated actions for actors without the role and records the refusal. Actors are caller-supplied names; there is no identity provider yet.
- `runner.py` — runs one outbox pass per invocation under a lock (`<db>.worker.lock`), for a systemd timer or cron. Example units are in `deploy/`. Gateways: the simulated one, or `http` (`gateway_http.py`), which needs a clearinghouse that returns the SHA-256 of what it stored and has not yet been confirmed with a vendor.
- `gateway_http.py` — HTTP gateway adapter. Confirms a send by digest, treats 5xx and timeouts as unknown outcomes, and takes an injected transport. Tested through a real local HTTP server in `test_gateway_http.py`.
- `medicare_routing.py` — picks the Medicare contract for a claim (regional or equipment) from the service code, the service state and the patient's permanent address. Pass `Ledger(path, checks=[medicare_check])`: a claim whose payer starts with `MEDICARE` is held when it is addressed to the wrong contract or lacks the evidence to decide. The code list is the CMS DMEPOS Jurisdiction List in `data/`, chosen by service date. `readdress(claim)` corrects a wrong equipment region before intake, and `address_check(lookup)` holds an equipment claim whose patient state differs from an outside record. Tested in `test_medicare_routing.py`.
- Enrollment doors (`Ledger.set_enrollment`, `waiting_at_doors`) — a provider must have an active EDI enrollment for the front end a Medicare payer is reached through. Until then its claims stay staged and ready, metrics raises one alert per door with the value waiting and the first filing deadline, and the first worker pass after approval sends them. All equipment regions share one door, `MEDICARE-CEDI`. Tested in `test_enrollment.py`.
- `x12_responses.py` — parses 277CA acknowledgments (A2 accepted; A3, A6, A7, A8 rejected) and 835 remittances (amounts, payer claim number, adjusted lines), and matches each claim to its delivery by patient control number. Unmatched claims are saved for review. Tested in `test_x12_responses.py` on synthetic interchanges.
- `test_claims.py`, `test_agent_claims.py`, `test_guide_models.py` — scenario tests
- `test_migrations.py`, `test_worker.py`, `test_x12.py` — tests for the three modules above
- `docs/design.md` — implementation details and production design targets
- `docs/claims-workflow.html` — interactive workflow replay

## Design notes

- Claim revisions are keyed by hospital, source ID, and revision; conflicting payloads are rejected.
- Corrections follow the payer outcome. A claim rejected at 277CA is resubmitted as a new original. After the 835, a correction is a replacement (frequency 7). `void()` (frequency 8) needs an 835 and a human approval. Replacements and voids name the payer's claim control number in REF*F8. The number comes from the newest 277CA or 835 for the superseded claim (`payer_claim_number`). A correction waits until that number is known. Files created before schema versioning are refused with a message if they lack the delivery sequencing columns; recreate those. Versioned files upgrade in place when the ledger opens.
- Payer rule bundles are stored as immutable versions and activated through payer routing records.
- Each scrub captures the rule version and route generation.
- Dispatch is fenced against stale rule generations before sending.
- The outbox stores the exact synthetic payload before transport.
- Response events are saved even when no delivery can be matched.
- `Ledger.explain()` exposes read-only rule evidence for future human or AI-assisted triage.
- `OutboxWorker(ledger, gateway).run_once()` sends staged deliveries. A delivery whose send was not confirmed is never sent again; the worker only checks the gateway. After `max_attempts`, it is escalated for a person. Run one worker per ledger file, on a schedule.

## Scale and production targets

The reference project models a proposed workload of 1.5 million claims per month across 40 hospital EHRs, or roughly 50,000 claims per day.

| Measure | Proposed pilot target |
| --- | --- |
| Intake, scrub, and outbound staging | 50 claims/sec sustained; 150 claims/sec for 15 minutes |
| Intake availability | 99.95% monthly |
| Durable intake to scrub decision | p95 ≤30 seconds; p99 ≤2 minutes |
| Clean claim to clearinghouse receipt | p95 ≤5 minutes |
| Inbound response to match or review | p95 ≤60 seconds |
| Payer-rule rollback | ≤5 minutes with stale staged work fenced |
| First-pass payer acceptance | ≥98% on covered routes within two business days |

These are engineering targets, not measured benchmark results.

## Scope and limitations

This repository is a reference and simulation. It does not include production EHR adapters, licensed X12 tooling, real payer mappings, authentication, deployment infrastructure, or a complete 5010 implementation. X12 support covers envelopes and 999 acknowledgments, 837P and 837I claim builders, and 277CA and 835 readers. None of it is validated against the licensed 5010 guide or a payer's companion guide, and the segment positions have not been checked against a real payer file.

Use the implementation to study transaction boundaries and failure handling. Replace the synthetic envelope and response dictionaries with validated production translators and regulated partner integrations before real-world use.

## License

Copyright 2026 Sakti Bagchi. Licensed under the Apache License, Version 2.0; see [LICENSE](LICENSE).

## Further reading

- [Design and production targets](docs/design.md)
- [Claims workflow replay](docs/claims-workflow.html)
- [What remains, and where it lives](docs/REMAINING.md)
- [Pilot scope one-pager](docs/pilot-one-pager.md)
- [Payer adoption questions](docs/adoption_questions.md) and [sample assumptions](docs/assumptions.md)
