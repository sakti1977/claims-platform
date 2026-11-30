"""Map a denial queue to the remedy an operator should take.

Non-affirmations are not appealable, so they never map to an appeal. Anything without a
matching rule goes to manual review, never to a guessed remedy.
"""
from denial import Queue

REMEDY = {
    Queue.NONE: "No action",
    Queue.NON_AFFIRMATION: "Resubmit with a valid UTN, or request peer-to-peer review",
    Queue.ADR_RESPONSE: "Respond to the additional documentation request within 45 days",
    Queue.CLAIM_CORRECTION: "Correct the UTN and resubmit the claim",
    Queue.FOLLOW_PRIMARY: "Resolve the primary WISeR service before this line",
    Queue.APPEAL_REVIEW: "Appeal after furnishing and denial",
    Queue.MANUAL_REVIEW: "Manual review: no rule matched",
}
APPEALABLE = frozenset({Queue.APPEAL_REVIEW})


def remedy_for(queue):
    return REMEDY.get(queue, REMEDY[Queue.MANUAL_REVIEW])


def may_appeal(queue):
    return queue in APPEALABLE
