"""Read-only operational snapshot of a ledger, for dashboards and alerts (B7).

snapshot() only runs SELECT statements. It reports counts that a person or an alert
needs to act on: deliveries by state, sends the gateway never confirmed, escalations
waiting for a person, unmatched responses in the review queue, and timing for held and
staged deliveries and for receipts.

Timing uses the delivery timestamps added in schema version 5. Deliveries created before
that version have no timestamp, so they are counted as `untimed` and left out of the ages
rather than guessed.
"""
from datetime import datetime, timezone

DELIVERY_STATES = ("held", "staged", "unknown", "received")


def _parse(text):
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def snapshot(ledger, *, now=None):
    """Return a dict of counts and timings. Every key is present even when zero or None.

    now: an ISO 8601 timestamp to measure ages against. Defaults to the current time.
    """
    db = ledger.db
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

    return {
        "deliveries": states,
        "unknown_unconfirmed": states["unknown"],
        "escalated": escalated,
        "retrying": retrying,
        "review_queue": unmatched,
        "oldest_open_seconds": oldest_open,
        "receipts_timed": len(receipt_seconds),
        "receipt_seconds_max": max(receipt_seconds) if receipt_seconds else None,
        "untimed": untimed,
    }


def alerts(counts, *, held_age_limit_seconds=None):
    """Plain-language alerts for the counts. An empty list means nothing needs a person."""
    found = []
    if counts["escalated"]:
        found.append(f"{counts['escalated']} delivery(ies) escalated: check the gateway, then reopen.")
    if counts["unknown_unconfirmed"]:
        found.append(f"{counts['unknown_unconfirmed']} send(s) unconfirmed: reconciliation pending.")
    if counts["review_queue"]:
        found.append(f"{counts['review_queue']} unmatched response(s) waiting for review.")
    if (held_age_limit_seconds is not None and counts["oldest_open_seconds"] is not None
            and counts["oldest_open_seconds"] > held_age_limit_seconds):
        found.append(
            f"Oldest held or staged claim is {int(counts['oldest_open_seconds'])} seconds old, "
            f"over the {int(held_age_limit_seconds)} second limit."
        )
    return found
