"""Read-only operational snapshot of a ledger, for dashboards and alerts (B7).

snapshot() only runs SELECT statements. It reports counts that a person or an alert
needs to act on: deliveries by state, sends the gateway never confirmed, escalations
waiting for a person, claims waiting for an enrollment, unmatched responses in the review queue, and timing for held and
staged deliveries and for receipts.

Timing uses the delivery timestamps added in schema version 5. Deliveries created before
that version have no timestamp, so they are counted as `untimed` and left out of the ages
rather than guessed.
"""
import json
from datetime import datetime, timezone

from medicare_routing import PAYER_PREFIX
from timely_filing import NoRule, filing_deadline, find_rule

DELIVERY_STATES = ("held", "staged", "unknown", "received")


def _day(text):
    return datetime.fromisoformat(text).date() if "T" in text else datetime.strptime(text, "%Y-%m-%d").date()


def _parse(text):
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _filing_days_left(claim, payer_names, today):
    """Days until this claim's filing deadline. Raises NoRule when no rule is verified."""
    payer = claim.get("payer")
    if payer not in payer_names and str(payer).startswith(PAYER_PREFIX):
        # Every Medicare contract follows the one national rule.
        rule = find_rule("Medicare", "medicare")
    else:
        rule = find_rule(
            payer_names.get(payer, payer),
            claim.get("product", "commercial"),
            claim.get("network"),
            claim.get("state"),
        )
    last = claim.get("last_service_date")
    deadline = filing_deadline(
        rule,
        service_date=_day(claim["service_date"]),
        last_service_date=_day(last) if last else None,
    )
    return (deadline - today).days


def snapshot(ledger, *, now=None, payer_names=None):
    """Return a dict of counts and timings. Every key is present even when zero or None.

    now: an ISO 8601 timestamp to measure ages against. Defaults to the current time.
    payer_names: maps ledger payer IDs to the payer names used in timely_filing rules.
    """
    db = ledger.db
    payer_names = payer_names or {}
    now_moment = _parse(now) if now else datetime.now(timezone.utc)
    states = {state: 0 for state in DELIVERY_STATES}
    for state, count in db.execute("SELECT state, COUNT(*) FROM delivery GROUP BY state"):
        states[state] = count
    escalated = db.execute("SELECT COUNT(*) FROM outbox WHERE escalated=1").fetchone()[0]
    retrying = db.execute(
        "SELECT COUNT(*) FROM outbox WHERE escalated=0 AND attempts>0"
    ).fetchone()[0]
    unmatched = db.execute(
        """SELECT COUNT(*) FROM response WHERE delivery IS NULL
        AND NOT EXISTS (SELECT 1 FROM review WHERE review.sender=response.sender
            AND review.event_id=response.event_id)"""
    ).fetchone()[0]

    open_rows = db.execute(
        "SELECT created_at FROM delivery WHERE state IN ('held','staged')"
    ).fetchall()
    open_times = [row[0] for row in open_rows if row[0]]
    oldest_open = None
    if open_times:
        oldest_open = (now_moment - _parse(min(open_times, key=_parse))).total_seconds()

    receipt_rows = db.execute(
        "SELECT created_at, received_at FROM delivery WHERE state='received' "
        "AND created_at IS NOT NULL AND received_at IS NOT NULL"
    ).fetchall()
    receipt_seconds = [(_parse(r) - _parse(c)).total_seconds() for c, r in receipt_rows]
    untimed = db.execute(
        "SELECT COUNT(*) FROM delivery WHERE created_at IS NULL"
    ).fetchone()[0]

    deadline_days = []
    no_rule = 0
    for (body,) in db.execute(
        """SELECT claim.body FROM delivery JOIN claim ON claim.id=delivery.claim
        WHERE delivery.state IN ('held','staged')"""
    ):
        claim = json.loads(body)
        try:
            deadline_days.append(_filing_days_left(claim, payer_names, now_moment.date()))
        except (NoRule, KeyError, ValueError):
            no_rule += 1

    # Only Medicare payers have doors, so the national filing rule applies to each one.
    closed_doors = [
        door | {"filing_days_left": _filing_days_left(
            {"payer": door["door"], "service_date": door["oldest_service_date"]},
            {}, now_moment.date())}
        for door in ledger.waiting_at_doors()
    ]

    return {
        "deliveries": states,
        "unknown_unconfirmed": states["unknown"],
        "escalated": escalated,
        "retrying": retrying,
        "review_queue": unmatched,
        "closed_doors": closed_doors,
        "oldest_open_seconds": oldest_open,
        "receipts_timed": len(receipt_seconds),
        "receipt_seconds_max": max(receipt_seconds) if receipt_seconds else None,
        "untimed": untimed,
        "filing_days_left_min": min(deadline_days) if deadline_days else None,
        "filing_deadlines_checked": len(deadline_days),
        "filing_no_rule": no_rule,
    }


def alerts(counts, *, held_age_limit_seconds=None, filing_warning_days=None):
    """Plain-language alerts for the counts. An empty list means nothing needs a person."""
    found = []
    if counts["escalated"]:
        found.append(f"{counts['escalated']} delivery(ies) escalated: check the gateway, then reopen.")
    if counts["unknown_unconfirmed"]:
        found.append(f"{counts['unknown_unconfirmed']} send(s) unconfirmed: reconciliation pending.")
    if counts["review_queue"]:
        found.append(f"{counts['review_queue']} unmatched response(s) waiting for review.")
    for door in counts["closed_doors"]:
        found.append(
            f"{door['door']} enrollment for {door['hospital']} is {door['status']}: "
            f"{door['claims']} ready claim(s) worth ${door['cents'] / 100:,.2f} cannot be sent. "
            f"First filing deadline in {door['filing_days_left']} day(s)."
        )
    if (held_age_limit_seconds is not None and counts["oldest_open_seconds"] is not None
            and counts["oldest_open_seconds"] > held_age_limit_seconds):
        found.append(
            f"Oldest held or staged claim is {int(counts['oldest_open_seconds'])} seconds old, "
            f"over the {int(held_age_limit_seconds)} second limit."
        )
    if (filing_warning_days is not None and counts["filing_days_left_min"] is not None
            and counts["filing_days_left_min"] <= filing_warning_days):
        found.append(
            f"A held or staged claim reaches its filing deadline in "
            f"{counts['filing_days_left_min']} day(s)."
        )
    if counts["filing_no_rule"]:
        found.append(
            f"{counts['filing_no_rule']} held or staged claim(s) have no verified filing rule."
        )
    return found
