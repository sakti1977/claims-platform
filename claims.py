import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from medicare_routing import door_for
from migrations import SchemaError, migrate


SCHEMA = """
CREATE TABLE IF NOT EXISTS bundle (
    version TEXT PRIMARY KEY, rules TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS route (
    payer TEXT PRIMARY KEY, version TEXT NOT NULL REFERENCES bundle(version),
    generation INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS claim (
    id INTEGER PRIMARY KEY, hospital TEXT NOT NULL, source TEXT NOT NULL,
    revision INTEGER NOT NULL, payer TEXT NOT NULL, body TEXT NOT NULL,
    UNIQUE(hospital, source, revision)
);
CREATE TABLE IF NOT EXISTS scrub (
    id INTEGER PRIMARY KEY, claim INTEGER NOT NULL REFERENCES claim(id),
    version TEXT NOT NULL, generation INTEGER NOT NULL, findings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery (
    id INTEGER PRIMARY KEY, claim INTEGER NOT NULL REFERENCES claim(id),
    hospital TEXT NOT NULL, source TEXT NOT NULL, payer TEXT NOT NULL,
    scrub INTEGER NOT NULL REFERENCES scrub(id), body TEXT,
    state TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'original'
        CHECK (kind IN ('original', 'replacement', 'void')),
    seq INTEGER NOT NULL DEFAULT 1,
    supersedes INTEGER REFERENCES delivery(id),
    UNIQUE(hospital, source, payer, seq)
);
CREATE TABLE IF NOT EXISTS response (
    sender TEXT NOT NULL, event_id TEXT NOT NULL, kind TEXT NOT NULL,
    body TEXT NOT NULL, delivery INTEGER REFERENCES delivery(id),
    PRIMARY KEY(sender, event_id)
);
CREATE TABLE IF NOT EXISTS approval (
    delivery INTEGER PRIMARY KEY REFERENCES delivery(id),
    approver TEXT NOT NULL,
    digest TEXT NOT NULL  -- hash of the claim body the approver actually reviewed
);
"""

# Version 2: retry state for the outbox worker (worker.py). Kept apart from delivery so
# the state machine in Ledger does not change.
OUTBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    delivery INTEGER PRIMARY KEY REFERENCES delivery(id),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL NOT NULL DEFAULT 0,
    last_error TEXT,
    escalated INTEGER NOT NULL DEFAULT 0
);
"""

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS review (
    sender TEXT NOT NULL, event_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('linked','dismissed')),
    reviewer TEXT NOT NULL, reason TEXT,
    delivery INTEGER REFERENCES delivery(id),
    PRIMARY KEY(sender, event_id)
);
"""

AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    actor TEXT,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""

# The role each gated action requires when a role map is in force.
ROLE_FOR_ACTION = {
    "approve": "approver",
    "link": "reviewer",
    "dismiss": "reviewer",
    "reopen": "operator",
    "publish": "admin",
    "activate": "admin",
    "enroll": "admin",
}

# Version 5: delivery timestamps for operational metrics (metrics.py). Rows that existed
# before this version keep NULL, and metrics reports them as having no known age.
DELIVERY_TIMES_SCHEMA = """
ALTER TABLE delivery ADD COLUMN created_at TEXT;
ALTER TABLE delivery ADD COLUMN received_at TEXT;
"""

# Version 6: EDI enrollment, one row per provider and door (medicare_routing.door_for). It is
# a fact about the provider, not the claim, so claims waiting for it stay staged.
ENROLLMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS enrollment (
    hospital TEXT NOT NULL, door TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','active','ended')),
    PRIMARY KEY(hospital, door)
);
"""

MIGRATIONS = [(1, SCHEMA), (2, OUTBOX_SCHEMA), (3, REVIEW_SCHEMA), (4, AUDIT_SCHEMA),
              (5, DELIVERY_TIMES_SCHEMA), (6, ENROLLMENT_SCHEMA)]


class DoorClosed(ValueError):
    """The claim is ready, but the provider has no active enrollment for its payer's door."""


def _check_legacy_shape(db):
    # Files written before schema versioning report user_version 0. A delivery table
    # without the sequencing columns cannot be upgraded in place, so refuse it clearly.
    columns = {row[1] for row in db.execute("PRAGMA table_info(delivery)")}
    if columns and not {"kind", "seq", "supersedes"} <= columns:
        raise SchemaError(
            "This ledger file predates delivery sequencing and cannot be upgraded in place. "
            "Recreate it; see the README."
        )


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class Ledger:
    def __init__(self, path, checks=(), denial_router=None, formatter=None, roles=None, clock=None):
        # checks: extra scrub rules, each a function claim -> list of finding strings.
        # denial_router: classifies 835 lines; it also validates them when they arrive.
        # formatter: builds the outbound transaction, called as
        #   formatter(delivery_id, claim, kind=..., replaces=...). Defaults to the
        #   synthetic body. Production passes x12_837p.ledger_formatter.
        # roles: actor -> set of roles. None means no authorization is enforced, but every
        # gated action is still recorded. Production passes a role map.
        # clock: returns the timestamp for audit rows (ISO 8601 text).
        self.checks = tuple(checks)
        self.denial_router = denial_router
        self.formatter = formatter
        self.roles = None if roles is None else {k: set(v) for k, v in roles.items()}
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
        # A formatter may carry a validate(claim) hook; intake runs it before storing.
        self.validator = getattr(formatter, "validate", None)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        migrate(self.db, MIGRATIONS, legacy_check=_check_legacy_shape)

    def _check(self, actor, action, target):
        """Refuse a gated action the actor lacks the role for. The refusal is recorded first."""
        if self.roles is None:
            return
        allowed = self.roles.get(actor, set()) if actor else set()
        if ROLE_FOR_ACTION[action] in allowed:
            return
        with self.transaction():
            self._record(actor, f"denied:{action}", target, {})
        raise PermissionError(f"{actor or 'anonymous'} may not {action} {target}")

    def _record(self, actor, action, target, detail):
        """Append an audit row. Call inside a transaction so the row and its action commit together."""
        self.db.execute(
            "INSERT INTO audit(at, actor, action, target, detail) VALUES (?,?,?,?,?)",
            (self.clock(), actor, action, target, json.dumps(detail, sort_keys=True)),
        )

    def audit_log(self, target=None):
        """Audit rows, oldest first. Filter by target (e.g. 'delivery:7') when given."""
        if target is None:
            rows = self.db.execute("SELECT * FROM audit ORDER BY id").fetchall()
        else:
            rows = self.db.execute("SELECT * FROM audit WHERE target=? ORDER BY id", (target,)).fetchall()
        return [dict(row) | {"detail": json.loads(row["detail"])} for row in rows]

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def publish(self, version, rules, *, actor=None):
        self._check(actor, "publish", f"bundle:{version}")
        with self.transaction():
            self.db.execute("INSERT INTO bundle VALUES (?, ?)", (version, encode(rules)))
            self._record(actor, "publish", f"bundle:{version}", {})

    def activate(self, payer, version, *, actor=None):
        self._check(actor, "activate", f"payer:{payer}")
        with self.transaction():
            self.db.execute(
                """INSERT INTO route VALUES (?, ?, 1)
                ON CONFLICT(payer) DO UPDATE
                SET version=excluded.version, generation=route.generation+1""",
                (payer, version),
            )
            self._record(actor, "activate", f"payer:{payer}", {"version": version})

    def set_enrollment(self, hospital, door, status, *, actor=None):
        """Record a provider's EDI enrollment: 'pending', 'active' or 'ended'.

        Making it active releases every waiting claim on the next worker pass.
        """
        target = f"enrollment:{hospital}:{door}"
        self._check(actor, "enroll", target)
        with self.transaction():
            self.db.execute(
                """INSERT INTO enrollment VALUES (?,?,?)
                ON CONFLICT(hospital, door) DO UPDATE SET status=excluded.status""",
                (hospital, door, status),
            )
            self._record(actor, "enroll", target, {"status": status})

    def closed_door(self, hospital, payer):
        """Why this provider cannot send to this payer yet: (door, status), or None if it can."""
        door = door_for(payer)
        if door is None:
            return None
        row = self.db.execute(
            "SELECT status FROM enrollment WHERE hospital=? AND door=?", (hospital, door)
        ).fetchone()
        status = row["status"] if row else "missing"
        return None if status == "active" else (door, status)

    def waiting_at_doors(self):
        """One entry per provider and closed door, with the claims that are ready behind it."""
        waiting = {}
        for row in self.db.execute(
            """SELECT delivery.hospital, delivery.payer, COUNT(*) AS claims,
            MIN(json_extract(claim.body,'$.service_date')) AS oldest,
            SUM((SELECT SUM(json_extract(line.value,'$.cents'))
                 FROM json_each(claim.body,'$.lines') AS line)) AS cents
            FROM delivery JOIN claim ON claim.id=delivery.claim
            WHERE delivery.state='staged' GROUP BY delivery.hospital, delivery.payer"""
        ).fetchall():
            closed = self.closed_door(row["hospital"], row["payer"])
            if closed is None:
                continue
            door, status = closed
            entry = waiting.setdefault((row["hospital"], door), {
                "hospital": row["hospital"], "door": door, "status": status,
                "claims": 0, "cents": 0, "oldest_service_date": row["oldest"],
            })
            entry["claims"] += row["claims"]
            entry["cents"] += row["cents"]
            entry["oldest_service_date"] = min(entry["oldest_service_date"], row["oldest"])
        return [waiting[key] for key in sorted(waiting)]

    def intake(self, claim):
        if self.validator is not None:
            self.validator(claim)
        key = (claim["hospital"], claim["source"], claim["revision"])
        body = encode(claim)
        with self.transaction():
            self.db.execute(
                """INSERT INTO claim(hospital,source,revision,payer,body)
                VALUES (?,?,?,?,?) ON CONFLICT(hospital,source,revision) DO NOTHING""",
                (*key, claim["payer"], body),
            )
            row = self.db.execute(
                "SELECT id,body FROM claim WHERE hospital=? AND source=? AND revision=?", key
            ).fetchone()
            if row["body"] != body:
                raise ValueError("Conflicting payload for existing source revision")
            return row["id"]

    def stage(self, claim_id):
        with self.transaction():
            row = self.db.execute(
                """SELECT claim.*, route.version, route.generation, bundle.rules
                FROM claim JOIN route USING(payer) JOIN bundle USING(version)
                WHERE claim.id=?""", (claim_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Claim or active payer bundle missing")
            claim = json.loads(row["body"])
            findings = self._findings(claim, json.loads(row["rules"]))
            run = self.db.execute(
                "INSERT INTO scrub(claim,version,generation,findings) VALUES (?,?,?,?)",
                (claim_id, row["version"], row["generation"], encode(findings)),
            ).lastrowid
            state = "held" if findings else "staged"
            head = self._chain_head(row["hospital"], row["source"], row["payer"])
            if head is None:
                return findings, self._insert_delivery(claim_id, row, run, state, "original", 1, None)
            if head["state"] == "unknown":
                raise ValueError("Reconcile the unresolved delivery before changing this claim")
            if head["state"] in ("staged", "held"):
                if head["kind"] == "void":
                    raise ValueError("A void is pending for this claim; dispatch it first")
                if row["revision"] < head["revision"]:
                    raise ValueError("Cannot stage an older revision")
                self.db.execute(
                    "UPDATE delivery SET claim=?, scrub=?, state=? WHERE id=?",
                    (claim_id, run, state, head["id"]),
                )
                return findings, head["id"]
            # The head was received by the gateway. Its payer outcome decides the next link.
            if head["kind"] == "void":
                if row["revision"] <= head["revision"]:
                    raise ValueError("Revision must be newer than the one voided")
                return findings, self._insert_delivery(
                    claim_id, row, run, state, "original", head["seq"] + 1, head["id"]
                )
            if row["body"] == head["claim_body"] and self._payer_outcome(head["id"]) != "rejected":
                return findings, head["id"]
            if row["revision"] <= head["revision"]:
                raise ValueError("Revision must be newer than the one already sent")
            outcome = self._payer_outcome(head["id"])
            if outcome == "rejected":
                # Rejected at 277CA: the payer never entered the claim, so resubmit as new.
                kind = "original"
            elif outcome == "adjudicated":
                kind = "replacement"
            else:
                raise ValueError("Wait for the 835 before replacing: the payer has not adjudicated this claim")
            return findings, self._insert_delivery(
                claim_id, row, run, state, kind, head["seq"] + 1, head["id"]
            )

    def void(self, delivery_id):
        # Cancels a received original or replacement with frequency code 8. The void
        # always needs a human approval before dispatch; it is not an edit evaluation.
        with self.transaction():
            target = self.db.execute(
                """SELECT delivery.*, route.version, route.generation
                FROM delivery JOIN route ON route.payer=delivery.payer WHERE delivery.id=?""",
                (delivery_id,),
            ).fetchone()
            if target is None:
                raise ValueError("Unknown delivery")
            head = self._chain_head(target["hospital"], target["source"], target["payer"])
            if head["id"] != target["id"] or target["state"] != "received":
                raise ValueError("Only the latest received delivery can be voided")
            if target["kind"] == "void":
                raise ValueError("This delivery is already a void")
            outcome = self._payer_outcome(target["id"])
            if outcome == "rejected":
                raise ValueError("A claim rejected at 277CA is not in the payer's system; correct and resubmit instead")
            if outcome != "adjudicated":
                raise ValueError("Void only after the payer adjudicates the claim (835)")
            run = self.db.execute(
                "INSERT INTO scrub(claim,version,generation,findings) VALUES (?,?,?,?)",
                (target["claim"], target["version"], target["generation"], encode([])),
            ).lastrowid
            return self._insert_delivery(
                target["claim"], target, run, "staged", "void", target["seq"] + 1, target["id"]
            )

    def _denial_routes(self, delivery_id):
        if self.denial_router is None:
            return []
        routes = []
        for row in self.db.execute(
            "SELECT body FROM response WHERE delivery=? AND kind='835' ORDER BY rowid",
            (delivery_id,),
        ):
            lines = json.loads(row["body"]).get("lines", [])
            routes.extend(self.denial_router(lines))
        return routes

    def _findings(self, claim, rules):
        findings = evaluate(claim, rules)
        for check in self.checks:
            findings.extend(check(claim))
        return findings

    def _payer_outcome(self, delivery_id):
        # Derived from linked responses. An 835 means adjudicated; otherwise the
        # 277CA status says whether the payer accepted the claim into processing.
        rows = self.db.execute(
            "SELECT kind, json_extract(body,'$.status') AS status FROM response WHERE delivery=?",
            (delivery_id,),
        ).fetchall()
        pairs = {(r["kind"], r["status"]) for r in rows}
        if any(kind == "835" for kind, _ in pairs):
            return "adjudicated"
        if ("277CA", "accepted") in pairs:
            return "accepted"
        if ("277CA", "rejected") in pairs:
            return "rejected"
        return "none"

    def _payer_claim_number(self, delivery_id):
        # The newest linked response that names the payer's claim control number.
        row = self.db.execute(
            """SELECT json_extract(body,'$.payer_claim_number') AS number FROM response
            WHERE delivery=? AND json_extract(body,'$.payer_claim_number') IS NOT NULL
            ORDER BY rowid DESC LIMIT 1""",
            (delivery_id,),
        ).fetchone()
        return row["number"] if row else None

    def _chain_head(self, hospital, source, payer):
        return self.db.execute(
            """SELECT delivery.*, claim.revision, claim.body AS claim_body
            FROM delivery JOIN claim ON claim.id=delivery.claim
            WHERE delivery.hospital=? AND delivery.source=? AND delivery.payer=?
            ORDER BY delivery.seq DESC LIMIT 1""",
            (hospital, source, payer),
        ).fetchone()

    def _insert_delivery(self, claim_id, row, run, state, kind, seq, supersedes):
        return self.db.execute(
            """INSERT INTO delivery(claim,hospital,source,payer,scrub,state,kind,seq,supersedes,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (claim_id, row["hospital"], row["source"], row["payer"], run, state,
             kind, seq, supersedes, self.clock()),
        ).lastrowid

    def dispatch(self, delivery_id, gateway, *, lose_receipt=False):
        with self.transaction():
            row = self.db.execute(
                """SELECT delivery.*, claim.body AS claim_body,
                scrub.generation AS checked, route.generation AS active
                FROM delivery JOIN claim ON claim.id=delivery.claim
                JOIN scrub ON scrub.id=delivery.scrub
                JOIN route ON route.payer=delivery.payer WHERE delivery.id=?""",
                (delivery_id,),
            ).fetchone()
            if row is None or row["state"] != "staged" or row["checked"] != row["active"]:
                raise ValueError("Delivery must be staged under the active rule bundle")
            closed = self.closed_door(row["hospital"], row["payer"])
            if closed is not None:
                raise DoorClosed(f"No active enrollment for {closed[0]} ({closed[1]})")
            claim = json.loads(row["claim_body"])
            needs_approval = requires_human_gate(claim) or row["kind"] == "void"
            if needs_approval and not self._approved(delivery_id, row["claim_body"]):
                raise ValueError("Human approval required before dispatch")
            # Only replacements and voids name a payer claim number; a resubmission
            # after a void is a new claim.
            # REF*F8 carries the payer's claim control number, never our delivery ID.
            replaces = None
            if row["kind"] != "original":
                replaces = self._payer_claim_number(row["supersedes"])
                if replaces is None:
                    raise ValueError(
                        "The payer claim number for the claim being replaced is unknown; "
                        "wait for the 277CA or 835 that carries it"
                    )
            build = self.formatter or format_demo_837
            body = build(delivery_id, claim, kind=row["kind"], replaces=replaces)
            self.db.execute(
                "UPDATE delivery SET body=?, state='unknown' WHERE id=?",
                (body, delivery_id),
            )
            self._link_responses(delivery_id, row["payer"])
        gateway.send(delivery_id, body, lose_receipt=lose_receipt)
        self.reconcile(delivery_id, gateway)

    def reconcile(self, delivery_id, gateway):
        receipt = gateway.status(delivery_id)
        with self.transaction():
            row = self.db.execute(
                "SELECT body,state,payer FROM delivery WHERE id=?", (delivery_id,)
            ).fetchone()
            if row and row["state"] == "unknown" and receipt and receipt == digest(row["body"]):
                self.db.execute(
                    "UPDATE delivery SET state='received', received_at=? WHERE id=?",
                    (self.clock(), delivery_id),
                )
                self._link_responses(delivery_id, row["payer"])
                return True
            return bool(row and row["state"] == "received")

    def _approved(self, delivery_id, claim_body):
        row = self.db.execute(
            "SELECT digest FROM approval WHERE delivery=?", (delivery_id,)
        ).fetchone()
        return row is not None and row["digest"] == digest(claim_body)

    def _link_responses(self, delivery_id, payer):
        # Responses that arrived before this delivery was sent are matched now: by reference
        # when the event carried one, and for 277CA and 835 by patient control number. A
        # response a person dismissed in the review queue is never matched automatically.
        self.db.execute(
            """UPDATE response SET delivery=?
            WHERE delivery IS NULL AND json_extract(body,'$.reference')=?
            AND json_extract(body,'$.payer')=?""",
            (delivery_id, delivery_id, payer),
        )
        self.db.execute(
            """UPDATE response SET delivery=?
            WHERE delivery IS NULL AND kind IN ('277CA','835')
            AND json_extract(body,'$.payer')=?
            AND json_extract(body,'$.patient_control')=(
                SELECT json_extract(claim.body,'$.patient_control') FROM delivery
                JOIN claim ON claim.id=delivery.claim WHERE delivery.id=?)
            AND NOT EXISTS (SELECT 1 FROM review WHERE review.sender=response.sender
                AND review.event_id=response.event_id AND review.status='dismissed')""",
            (delivery_id, payer, delivery_id),
        )

    def receive(self, event):
        kind = event["kind"]
        if kind not in {"999", "277CA", "835"}:
            raise ValueError("Unsupported response kind")
        if kind == "277CA" and event.get("status") not in {"accepted", "rejected"}:
            raise ValueError("277CA must carry status accepted or rejected")
        claim_number = event.get("payer_claim_number")
        if claim_number is not None and not PAYER_CLAIM_NUMBER.match(str(claim_number)):
            raise ValueError("payer_claim_number must be 1 to 50 letters, digits or hyphens")
        if kind == "835" and self.denial_router and event.get("lines"):
            self.denial_router(event["lines"])
        key = (event["sender"], event["id"])
        body = encode(event)
        with self.transaction():
            existing = self.db.execute(
                "SELECT * FROM response WHERE sender=? AND event_id=?", key
            ).fetchone()
            if existing and existing["body"] != body:
                raise ValueError("Conflicting response under existing event ID")
            candidate = self.db.execute(
                """SELECT id FROM delivery WHERE id=? AND payer=?
                AND state IN ('unknown','received')""", (event["reference"], event["payer"])
            ).fetchone()
            match = candidate["id"] if candidate else None
            self.db.execute(
                """INSERT INTO response VALUES (?,?,?,?,?)
                ON CONFLICT(sender,event_id) DO UPDATE SET delivery=excluded.delivery""",
                (*key, kind, body, match),
            )
            return match

    def approve(self, delivery_id, approver):
        # Approval binds to the exact claim body reviewed. A later revision re-staged
        # on the same delivery does not inherit it.
        self._check(approver, "approve", f"delivery:{delivery_id}")
        with self.transaction():
            row = self.db.execute(
                """SELECT claim.body FROM delivery JOIN claim ON claim.id=delivery.claim
                WHERE delivery.id=?""", (delivery_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Unknown delivery")
            self.db.execute(
                """INSERT INTO approval VALUES (?, ?, ?)
                ON CONFLICT(delivery) DO UPDATE
                SET approver=excluded.approver, digest=excluded.digest""",
                (delivery_id, approver, digest(row["body"])),
            )
            self._record(approver, "approve", f"delivery:{delivery_id}", {"digest": digest(row["body"])})

    def dry_run_scrub(self, claim_id, proposed):
        # Read-only: evaluates a proposed claim body under the active bundle, writes nothing.
        row = self.db.execute(
            """SELECT claim.payer, route.version, bundle.rules FROM claim
            JOIN route USING(payer) JOIN bundle USING(version) WHERE claim.id=?""",
            (claim_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Claim or active payer bundle missing")
        return self._findings(proposed, json.loads(row["rules"]))

    def find_unmatched_responses(self):
        rows = self.db.execute(
            "SELECT sender, event_id, kind FROM response WHERE delivery IS NULL ORDER BY rowid"
        ).fetchall()
        return [dict(row) for row in rows]

    def review_queue(self):
        """Unmatched responses still waiting for a person, with the sent or staged
        deliveries that share their payer and patient control number as candidates."""
        rows = self.db.execute(
            """SELECT sender, event_id, kind,
            json_extract(body,'$.payer') AS payer,
            json_extract(body,'$.patient_control') AS patient_control
            FROM response WHERE delivery IS NULL
            AND NOT EXISTS (SELECT 1 FROM review WHERE review.sender=response.sender
                AND review.event_id=response.event_id)
            ORDER BY rowid"""
        ).fetchall()
        queue = []
        for row in rows:
            item = dict(row)
            item["candidates"] = [dict(c) for c in self.db.execute(
                """SELECT delivery.id, delivery.state FROM delivery
                JOIN claim ON claim.id=delivery.claim
                WHERE delivery.payer=? AND json_extract(claim.body,'$.patient_control')=?
                ORDER BY delivery.id""",
                (item["payer"], item["patient_control"]),
            ).fetchall()]
            queue.append(item)
        return queue

    def link_response(self, sender, event_id, *, delivery_id, reviewer, reason=None):
        """A person attaches an unmatched response to a sent delivery (unknown or received).

        The payer must match. A patient control number that differs is common when a payer
        echoes the wrong number, so it is allowed only with a stated reason, which is kept in
        the review record."""
        if not reviewer:
            raise ValueError("A reviewer is required")
        self._check(reviewer, "link", f"response:{sender}/{event_id}")
        with self.transaction():
            resp = self.db.execute(
                "SELECT body, delivery FROM response WHERE sender=? AND event_id=?",
                (sender, event_id),
            ).fetchone()
            if resp is None:
                raise ValueError("Unknown response")
            if resp["delivery"] is not None:
                raise ValueError("Response is already linked")
            body = json.loads(resp["body"])
            target = self.db.execute(
                """SELECT delivery.payer, delivery.state,
                json_extract(claim.body,'$.patient_control') AS patient_control
                FROM delivery JOIN claim ON claim.id=delivery.claim WHERE delivery.id=?""",
                (delivery_id,),
            ).fetchone()
            if target is None:
                raise ValueError("Unknown delivery")
            if target["payer"] != body.get("payer"):
                raise ValueError("Delivery is for a different payer")
            if target["state"] not in ("unknown", "received"):
                raise ValueError("Delivery has not been sent")
            if target["patient_control"] != body.get("patient_control") and not reason:
                raise ValueError("Patient control number differs from the response; give a reason to link anyway")
            self.db.execute(
                "UPDATE response SET delivery=? WHERE sender=? AND event_id=?",
                (delivery_id, sender, event_id),
            )
            self.db.execute(
                """INSERT INTO review VALUES (?,?,'linked',?,?,?)
                ON CONFLICT(sender,event_id) DO UPDATE SET status='linked',
                reviewer=excluded.reviewer, reason=excluded.reason, delivery=excluded.delivery""",
                (sender, event_id, reviewer, reason, delivery_id),
            )
            self._record(reviewer, "link", f"response:{sender}/{event_id}",
                         {"delivery": delivery_id, "reason": reason})

    def dismiss_response(self, sender, event_id, *, reviewer, reason):
        """A person closes an unmatched response with a stated reason. It stays unlinked, and
        automatic matching skips it from then on."""
        if not reviewer or not reason:
            raise ValueError("A reviewer and a reason are required to dismiss a response")
        self._check(reviewer, "dismiss", f"response:{sender}/{event_id}")
        with self.transaction():
            resp = self.db.execute(
                "SELECT delivery FROM response WHERE sender=? AND event_id=?", (sender, event_id)
            ).fetchone()
            if resp is None:
                raise ValueError("Unknown response")
            if resp["delivery"] is not None:
                raise ValueError("Response is already linked")
            self.db.execute(
                """INSERT INTO review VALUES (?,?,'dismissed',?,?,NULL)
                ON CONFLICT(sender,event_id) DO UPDATE SET status='dismissed',
                reviewer=excluded.reviewer, reason=excluded.reason, delivery=NULL""",
                (sender, event_id, reviewer, reason),
            )
            self._record(reviewer, "dismiss", f"response:{sender}/{event_id}", {"reason": reason})

    def explain(self, delivery_id):
        row = self.db.execute(
            """SELECT delivery.state, delivery.kind, delivery.seq, delivery.supersedes,
            claim.body AS claim_body, scrub.version, scrub.findings
            FROM delivery JOIN claim ON claim.id=delivery.claim
            JOIN scrub ON scrub.id=delivery.scrub WHERE delivery.id=?""",
            (delivery_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown delivery")
        responses = self.db.execute(
            "SELECT sender, event_id, kind FROM response WHERE delivery=? ORDER BY rowid",
            (delivery_id,),
        ).fetchall()
        return {
            "state": row["state"],
            "kind": row["kind"],
            "sequence": row["seq"],
            "supersedes": row["supersedes"],
            "rule_version": row["version"],
            "findings": json.loads(row["findings"]),
            "human_approved": self._approved(delivery_id, row["claim_body"]),
            "payer_outcome": self._payer_outcome(delivery_id),
            "denial_routes": self._denial_routes(delivery_id),
            "payer_claim_number": self._payer_claim_number(delivery_id),
            "responses": [dict(r) for r in responses],
            "permission": "read-only evidence for exception triage",
        }


HUMAN_GATE_CENTS = 50_000  # claims at or above $500 need a human approver
PAYER_CLAIM_NUMBER = re.compile(r"^[A-Za-z0-9-]{1,50}$")  # safe to place in REF*F8
WRITE_OFF_TYPES = frozenset({"write_off"})


def requires_human_gate(claim):
    total = sum(line["cents"] for line in claim["lines"])
    return total >= HUMAN_GATE_CENTS or claim.get("adjustment") in WRITE_OFF_TYPES


def evaluate(claim, rules):
    findings = []
    for field in rules.get("required", []):
        if not claim.get(field):
            findings.append(f"Missing payer-required field: {field}")
    # Revenue-only institutional lines carry no HCPCS code and cannot match a code edit.
    codes = {line.get("code") for line in claim["lines"]}
    for rule in rules.get("edits", []):
        if not rule["start"] <= claim["service_date"] <= rule["end"]:
            continue
        if rule["type"] == "pair" and set(rule["codes"]) <= codes:
            findings.append(f'{rule["id"]}: code pair requires review')
        if rule["type"] == "units":
            units = sum(line["units"] for line in claim["lines"] if line.get("code") == rule["code"])
            if units > rule["limit"]:
                findings.append(f'{rule["id"]}: units exceed {rule["limit"]}')
    return findings


CLAIM_FREQUENCY = {"original": "1", "replacement": "7", "void": "8"}


def format_demo_837(delivery_id, claim, kind="original", replaces=None):
    # Synthetic subset only. The simulator accepts this exact representation.
    # CLM05-3 carries the claim frequency code; REF*F8 names the payer claim
    # number being replaced or voided.
    guide = {"I": "005010X223A2", "P": "005010X222A1"}[claim["type"]]
    total = sum(line["cents"] for line in claim["lines"]) / 100
    segments = [
        f"ST*837*{delivery_id:04d}*{guide}",
        f"BHT*0019*00*{delivery_id}*{claim['service_date'].replace('-', '')}*0000*CH",
        f"CLM*{delivery_id}*{total:.2f}***11:B:{CLAIM_FREQUENCY[kind]}",
    ]
    if replaces is not None:
        segments.append(f"REF*F8*{replaces}")
    return "~".join([*segments, f"SE*{len(segments) + 1}*{delivery_id:04d}"]) + "~"


def digest(body):
    return hashlib.sha256(body.encode()).hexdigest()


class SimulatedClearinghouse:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS receipt (id INTEGER PRIMARY KEY, hash TEXT)")

    def send(self, delivery_id, body, *, lose_receipt=False):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO receipt VALUES (?,?)", (delivery_id, digest(body)))
            if self.status(delivery_id) != digest(body):
                raise ValueError("Different payload under same clearinghouse key")
        if lose_receipt:
            raise TimeoutError("Clearinghouse stored file but receipt was lost")

    def status(self, delivery_id):
        row = self.db.execute("SELECT hash FROM receipt WHERE id=?", (delivery_id,)).fetchone()
        return row[0] if row else None

