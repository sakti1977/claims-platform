"""Build the only view of a claim that an agent prompt may contain.

Allowlist, not blocklist: a field reaches the model only if it is listed here. Patient
identifiers, names, dates of birth and member IDs never appear in the output.
"""

ALLOWED_TOP_LEVEL = ("type", "service_date", "payer", "adjustment")
ALLOWED_LINE_FIELDS = ("code", "units")


def build_agent_context(claim, findings):
    """Return a PHI-free summary: codes, counts, totals and scrub findings only."""
    lines = [{k: line[k] for k in ALLOWED_LINE_FIELDS} for line in claim["lines"]]
    context = {k: claim[k] for k in ALLOWED_TOP_LEVEL if k in claim}
    context["line_count"] = len(lines)
    context["lines"] = lines
    context["total_cents"] = sum(line["cents"] for line in claim["lines"])
    context["findings"] = list(findings)
    return context
