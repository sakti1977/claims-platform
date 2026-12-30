"""Outbox worker: sends staged deliveries and settles unconfirmed ones.

Run passes through runner.py, which holds a lock per ledger file, so overlapping
schedules cannot run two passes at once.

- A staged delivery is sent with Ledger.dispatch, which re-checks human approval and the
  active rule generation. A send the ledger refuses is recorded and does not use up an
  attempt.
- A delivery whose provider is not enrolled with the payer's door stays staged and is only
  counted ("door_closed"). It goes out on the first pass after the enrollment is active.
- A send that fails after the payload may have reached the gateway leaves the delivery
  'unknown'. An unknown delivery is never sent again. The worker only asks the gateway
  whether it stored the payload (Ledger.reconcile).
- Failed attempts retry with exponential backoff. After max_attempts the delivery is
  escalated, and a person must check the gateway and then call reopen().
"""
import time

from claims import DoorClosed

BASE_BACKOFF_SECONDS = 60
MAX_BACKOFF_SECONDS = 3600


def backoff_seconds(attempts):
    """Delay before the next try, after the given number of failed attempts."""
    return min(MAX_BACKOFF_SECONDS, BASE_BACKOFF_SECONDS * 2 ** max(attempts - 1, 0))


class OutboxWorker:
    def __init__(self, ledger, gateway, *, max_attempts=5, clock=time.time):
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.ledger = ledger
        self.gateway = gateway
        self.max_attempts = max_attempts
        self.clock = clock

    def run_once(self):
        """Process every due delivery once. Returns counts for this pass."""
        now = self.clock()
        report = {"sent": 0, "waiting": 0, "blocked": 0, "retry": 0, "escalated": 0,
                  "door_closed": 0}
        for item in self._candidates():
            if item["next_attempt"] > now:
                report["waiting"] += 1
            elif item["state"] == "staged":
                self._send(item, now, report)
            else:
                self._settle(item, now, report)
        return report

    def escalations(self):
        """Deliveries that need a person: the gateway never confirmed them."""
        return [dict(row) for row in self.ledger.db.execute(
            "SELECT delivery, attempts, last_error FROM outbox WHERE escalated=1 ORDER BY delivery"
        )]

    def reopen(self, delivery_id, *, actor=None):
        """Return an escalated delivery to the queue, after a person has checked the gateway."""
        self.ledger._check(actor, "reopen", f"delivery:{delivery_id}")
        with self.ledger.transaction():
            changed = self.ledger.db.execute(
                "UPDATE outbox SET escalated=0, attempts=0, next_attempt=0 WHERE delivery=? AND escalated=1",
                (delivery_id,),
            ).rowcount
            if changed:
                self.ledger._record(actor, "reopen", f"delivery:{delivery_id}", {})

    def _candidates(self):
        return [dict(row) for row in self.ledger.db.execute(
            """SELECT delivery.id AS id, delivery.state AS state,
            COALESCE(outbox.attempts, 0) AS attempts,
            COALESCE(outbox.next_attempt, 0) AS next_attempt
            FROM delivery LEFT JOIN outbox ON outbox.delivery = delivery.id
            WHERE delivery.state IN ('staged', 'unknown')
            AND COALESCE(outbox.escalated, 0) = 0
            ORDER BY delivery.id"""
        )]

    def _state(self, delivery_id):
        return self.ledger.db.execute(
            "SELECT state FROM delivery WHERE id=?", (delivery_id,)
        ).fetchone()[0]

    def _send(self, item, now, report):
        delivery_id = item["id"]
        try:
            self.ledger.dispatch(delivery_id, self.gateway)
        except DoorClosed:
            self._clear(delivery_id)  # drop an older refusal; the claim itself is ready
            report["door_closed"] += 1
            return
        except Exception as exc:
            if self._state(delivery_id) == "staged":
                # Refused before anything was sent (approval missing, rule generation changed).
                self._write(delivery_id, item["attempts"], 0, str(exc), escalated=0)
                report["blocked"] += 1
                return
            # The payload may have reached the gateway, so the delivery is now unknown.
            self._failed(item, now, f"send failed: {exc}", report)
            return
        if self._state(delivery_id) == "received":
            self._clear(delivery_id)
            report["sent"] += 1
        else:
            self._failed(item, now, "gateway receipt did not match the payload", report)

    def _settle(self, item, now, report):
        try:
            confirmed = self.ledger.reconcile(item["id"], self.gateway)
        except Exception as exc:
            self._failed(item, now, f"status check failed: {exc}", report)
            return
        if confirmed:
            self._clear(item["id"])
            report["sent"] += 1
        else:
            self._failed(item, now, "gateway has no receipt for this payload", report)

    def _failed(self, item, now, error, report):
        attempts = item["attempts"] + 1
        if attempts >= self.max_attempts:
            self._write(item["id"], attempts, 0, error, escalated=1)
            report["escalated"] += 1
        else:
            self._write(item["id"], attempts, now + backoff_seconds(attempts), error, escalated=0)
            report["retry"] += 1

    def _write(self, delivery_id, attempts, next_attempt, error, *, escalated):
        self.ledger.db.execute(
            """INSERT INTO outbox(delivery, attempts, next_attempt, last_error, escalated)
            VALUES (?,?,?,?,?)
            ON CONFLICT(delivery) DO UPDATE SET
            attempts=excluded.attempts, next_attempt=excluded.next_attempt,
            last_error=excluded.last_error, escalated=excluded.escalated""",
            (delivery_id, attempts, next_attempt, error, escalated),
        )

    def _clear(self, delivery_id):
        self.ledger.db.execute("DELETE FROM outbox WHERE delivery=?", (delivery_id,))
