"""Deterministic agent policy: the agent proposes, the ledger decides what it may do.

The agent never writes to the ledger directly. It asks for a dry-run scrub, and the
policy returns one of three actions. Every commit still goes through Ledger.dispatch,
which enforces the human gate and the active-bundle check.
"""
from claims import requires_human_gate

HOLD = "hold"
COMMIT_CANDIDATE = "commit_candidate"
ESCALATE = "escalate"


def decide(ledger, claim_id, proposed):
    """Return (action, findings) for a proposed correction to a claim."""
    findings = ledger.dry_run_scrub(claim_id, proposed)
    if findings:
        return HOLD, findings
    if requires_human_gate(proposed):
        return ESCALATE, []
    return COMMIT_CANDIDATE, []
