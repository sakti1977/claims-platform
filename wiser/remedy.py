"""Map a denial queue to the remedy an operator should take.

Only claim denials with appeal rights map to an appeal. A prior authorization non-affirmation
is not appealable (Guide v7.0, Section 10), so it has no queue. Anything without a matching
rule goes to manual review, never to a guessed remedy.
"""
from denial import Queue

REMEDY = {
    Queue.NONE: "No action",
    Queue.ADR_RESPONSE: "Respond to the additional documentation request within 45 days",
    Queue.CLAIM_CORRECTION: "Correct the UTN and resubmit the claim",
    Queue.FOLLOW_PRIMARY: "Resolve the primary WISeR service before this line",
    Queue.APPEAL_REVIEW: "Appeal the claim denial; confirm the service was furnished first",
    Queue.MANUAL_REVIEW: "Manual review: no rule matched",
}
APPEALABLE = frozenset({Queue.APPEAL_REVIEW})


def remedy_for(queue):
    return REMEDY.get(queue, REMEDY[Queue.MANUAL_REVIEW])


def may_appeal(queue):
    return queue in APPEALABLE
