"""Route agent work to a model tier by complexity.

Tiers are chosen by deterministic rules. The tier mapping is a design assumption: it has
not been measured for accuracy or cost. Do not treat the cheap tier as safe for production
work until it has been measured on the client's own claims. See docs/REMAINING.md.
"""

CHEAP = "claude-haiku-5-5"
STRONG = "claude-sonnet-5-5"

SIMPLE_EDIT = "SIMPLE_EDIT"
COMPLEX_REASONING = "COMPLEX_REASONING"
HUMAN_ESCALATION = "HUMAN_ESCALATION"


def classify(findings):
    """Map scrub findings to a complexity tier."""
    if not findings:
        return HUMAN_ESCALATION  # nothing held: no agent work should be happening
    if all(f.startswith("Missing payer-required field") for f in findings):
        return SIMPLE_EDIT
    return COMPLEX_REASONING


def route(findings):
    tier = classify(findings)
    if tier == SIMPLE_EDIT:
        return CHEAP
    if tier == COMPLEX_REASONING:
        return STRONG
    return None  # no model call; a human reviews
