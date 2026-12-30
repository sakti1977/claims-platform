import sqlite3
import tempfile
import unittest
from pathlib import Path

from claims import DoorClosed, Ledger, SimulatedClearinghouse
from medicare_routing import DME_CONTRACTS, door_for
from metrics import alerts, snapshot
from worker import OutboxWorker


class DoorForTest(unittest.TestCase):
    def test_all_equipment_regions_share_one_door(self):
        self.assertEqual({"MEDICARE-CEDI"}, {door_for(f"MEDICARE-{c}") for c in DME_CONTRACTS})

    def test_each_regional_contractor_is_its_own_door(self):
        self.assertEqual(["MEDICARE-J8", "MEDICARE-J15"],
                         [door_for("MEDICARE-J8"), door_for("MEDICARE-J15")])

    def test_other_payers_need_no_door(self):
        self.assertIsNone(door_for("demo-payer"))


class EnrollmentTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.ledger = Ledger(self.path / "ledger.db")
        self.gateway = SimulatedClearinghouse(self.path / "gateway.db")
        self.addCleanup(self.gateway.db.close)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        for payer in ("MEDICARE-J8", "MEDICARE-J15", "MEDICARE-DME-B", "MEDICARE-DME-C",
                      "demo-payer"):
            self.ledger.activate(payer, "v1")
        self.worker = OutboxWorker(self.ledger, self.gateway)
        self.counter = 0

    def stage(self, payer, *, hospital="harborline", service_date="2027-02-01"):
        self.counter += 1
        findings, delivery = self.ledger.stage(self.ledger.intake({
            "hospital": hospital, "source": f"c{self.counter}", "revision": 1, "payer": payer,
            "type": "P", "service_date": service_date,
            "lines": [{"code": "DEMO1", "units": 1, "cents": 100}],
        }))
        self.assertEqual([], findings)
        return delivery

    def state(self, delivery):
        return self.ledger.explain(delivery)["state"]

    def test_claims_wait_as_ready_and_go_out_when_the_door_opens(self):
        self.ledger.set_enrollment("harborline", "MEDICARE-J8", "pending")
        waiting = [self.stage("MEDICARE-J8") for _ in range(3)]
        report = self.worker.run_once()
        self.assertEqual((0, 0, 3), (report["sent"], report["blocked"], report["door_closed"]))
        self.assertEqual({"staged"}, {self.state(d) for d in waiting})
        self.ledger.set_enrollment("harborline", "MEDICARE-J8", "active")
        self.assertEqual(3, self.worker.run_once()["sent"])
        self.assertEqual({"received"}, {self.state(d) for d in waiting})

    def test_nothing_reaches_the_gateway_through_a_closed_door(self):
        for status in (None, "pending", "ended"):
            with self.subTest(status=status):
                if status:
                    self.ledger.set_enrollment("harborline", "MEDICARE-J8", status)
                delivery = self.stage("MEDICARE-J8")
                with self.assertRaises(DoorClosed):
                    self.ledger.dispatch(delivery, self.gateway)
                self.assertIsNone(self.gateway.status(delivery))

    def test_one_closed_door_does_not_stop_the_others(self):
        self.ledger.set_enrollment("harborline", "MEDICARE-J15", "active")
        self.stage("MEDICARE-J8")
        self.stage("MEDICARE-J15")
        self.stage("demo-payer")
        report = self.worker.run_once()
        self.assertEqual((2, 1), (report["sent"], report["door_closed"]))

    def test_one_equipment_enrollment_covers_every_region_but_not_j15(self):
        # CGS holds J15 and equipment regions B and C. The company name must not open a door.
        self.ledger.set_enrollment("harborline", "MEDICARE-CEDI", "active")
        for payer in ("MEDICARE-DME-B", "MEDICARE-DME-C", "MEDICARE-J15"):
            self.stage(payer)
        report = self.worker.run_once()
        self.assertEqual((2, 1), (report["sent"], report["door_closed"]))

    def test_enrollment_belongs_to_one_provider(self):
        self.ledger.set_enrollment("old-owner", "MEDICARE-J8", "active")
        self.stage("MEDICARE-J8", hospital="harborline")
        self.assertEqual(1, self.worker.run_once()["door_closed"])

    def test_one_line_per_door_not_one_per_claim(self):
        self.ledger.set_enrollment("harborline", "MEDICARE-J8", "pending")
        self.stage("MEDICARE-J8", service_date="2027-01-20")
        self.stage("MEDICARE-J8", service_date="2027-01-04")
        self.stage("MEDICARE-DME-B")
        self.stage("MEDICARE-DME-C")
        now = "2027-02-01T09:00:00+00:00"
        lines = [a for a in alerts(snapshot(self.ledger, now=now)) if "enrollment" in a]
        self.assertEqual([
            "MEDICARE-CEDI enrollment for harborline is missing: 2 ready claim(s) worth "
            "$2.00 cannot be sent. First filing deadline in 365 day(s).",
            "MEDICARE-J8 enrollment for harborline is pending: 2 ready claim(s) worth "
            "$2.00 cannot be sent. First filing deadline in 337 day(s).",
        ], lines)

    def test_the_first_waiting_claim_raises_the_alert(self):
        self.ledger.set_enrollment("harborline", "MEDICARE-J8", "pending")
        self.assertEqual([], alerts(snapshot(self.ledger)))
        self.stage("MEDICARE-J8")
        self.assertEqual(1, len(alerts(snapshot(self.ledger, now="2027-02-01T09:00:00+00:00"))))

    def test_value_counts_every_line_of_every_claim(self):
        self.ledger.stage(self.ledger.intake({
            "hospital": "harborline", "source": "two-lines", "revision": 1,
            "payer": "MEDICARE-J8", "type": "P", "service_date": "2027-02-01",
            "lines": [{"code": "A", "units": 1, "cents": 1000},
                      {"code": "B", "units": 1, "cents": 250}],
        }))
        self.stage("MEDICARE-J8")
        door = self.ledger.waiting_at_doors()[0]
        self.assertEqual((2, 1350), (door["claims"], door["cents"]))

    def test_medicare_claims_have_a_filing_deadline(self):
        self.stage("MEDICARE-J8", service_date="2027-01-04")
        counts = snapshot(self.ledger, now="2027-12-25T00:00:00+00:00")
        self.assertEqual((10, 0), (counts["filing_days_left_min"], counts["filing_no_rule"]))

    def test_change_is_audited_and_needs_the_role(self):
        self.ledger.set_enrollment("harborline", "MEDICARE-J8", "active", actor="meera")
        row = self.ledger.audit_log("enrollment:harborline:MEDICARE-J8")[0]
        self.assertEqual(("meera", "enroll", {"status": "active"}),
                         (row["actor"], row["action"], row["detail"]))
        self.ledger.roles = {"dev": {"reviewer"}}
        with self.assertRaises(PermissionError):
            self.ledger.set_enrollment("harborline", "MEDICARE-J8", "ended", actor="dev")

    def test_unknown_status_is_refused(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.set_enrollment("harborline", "MEDICARE-J8", "maybe")
        self.assertEqual(("MEDICARE-J8", "missing"),
                         self.ledger.closed_door("harborline", "MEDICARE-J8"))


if __name__ == "__main__":
    unittest.main()
