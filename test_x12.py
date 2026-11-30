import os
import tempfile
import unittest
from datetime import datetime

from claims import Ledger, SimulatedClearinghouse, format_demo_837
from x12 import (
    ISA_WIDTHS,
    build_999,
    envelope,
    parse_999,
    parse_envelope,
    receive_999,
)

WHEN = datetime(2026, 11, 1, 9, 30)
CLAIM = {"type": "I", "service_date": "2026-11-01", "lines": [{"code": "DEMO1", "units": 1, "cents": 12000}]}


def demo_body(delivery_id=1):
    return format_demo_837(delivery_id, CLAIM, kind="original")


class EnvelopeTests(unittest.TestCase):
    def test_round_trip_keeps_transaction_and_controls(self):
        text = envelope([demo_body()], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)
        parsed = parse_envelope(text)
        self.assertEqual(parsed["sender"], "DEMOSENDER")
        self.assertEqual(parsed["control"], 1)
        self.assertEqual(parsed["group_control"], "1")
        self.assertEqual(len(parsed["transactions"]), 1)
        self.assertEqual(parsed["transactions"][0][0], ["ST", "837", "0001", "005010X223A2"])

    def test_isa_fields_have_fixed_widths(self):
        text = envelope([demo_body()], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)
        fields = text.split("~")[0].split("*")
        self.assertEqual(len(fields), 17)
        for field, width in zip(fields[1:], ISA_WIDTHS):
            self.assertEqual(len(field), width)

    def test_wrong_segment_count_is_rejected_on_wrap(self):
        bad = demo_body().replace("SE*4*", "SE*5*", 1)
        with self.assertRaisesRegex(ValueError, "SE01"):
            envelope([bad], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)

    def test_interchange_control_mismatch_is_rejected(self):
        text = envelope([demo_body()], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)
        with self.assertRaises(ValueError):
            parse_envelope(text.replace("IEA*1*000000001", "IEA*1*000000002"))

    def test_group_control_mismatch_is_rejected(self):
        text = envelope([demo_body()], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)
        with self.assertRaises(ValueError):
            parse_envelope(text.replace("GE*1*1~", "GE*1*9~"))

    def test_reserved_separator_in_value_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "reserved separator"):
            envelope([demo_body()], sender="A*B", receiver="DEMOPAYER", when=WHEN, control=1)

    def test_overlong_isa_value_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "longer than 15"):
            envelope([demo_body()], sender="X" * 16, receiver="DEMOPAYER", when=WHEN, control=1)


class Acknowledgment999Tests(unittest.TestCase):
    def test_accepted_999_parses(self):
        ack = build_999(sender="DEMOPAYER", receiver="DEMOSENDER", when=WHEN, control=7,
                        st02="0001", acknowledged_st02="0001", code="A")
        tx = parse_envelope(ack)["transactions"][0]
        summary = parse_999(tx)
        self.assertEqual(summary["status"], "accepted")
        self.assertEqual(summary["acknowledged_st02"], "0001")

    def test_rejected_999_parses(self):
        ack = build_999(sender="DEMOPAYER", receiver="DEMOSENDER", when=WHEN, control=8,
                        st02="0002", acknowledged_st02="0002", code="R")
        summary = parse_999(parse_envelope(ack)["transactions"][0])
        self.assertEqual(summary["status"], "rejected")

    def test_999_links_to_the_delivery_it_acknowledges(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(os.path.join(tmp, "ledger.db"))
            gateway = SimulatedClearinghouse(os.path.join(tmp, "gateway.db"))
            ledger.publish("v1", {})
            ledger.activate("demo-payer", "v1")
            claim_id = ledger.intake({
                "hospital": "demo-hospital", "source": "claim-001", "revision": 1,
                "payer": "demo-payer", **CLAIM,
            })
            _, delivery_id = ledger.stage(claim_id)
            ledger.dispatch(delivery_id, gateway)
            ack = build_999(sender="DEMOPAYER", receiver="DEMOSENDER", when=WHEN, control=7,
                            st02="0001", acknowledged_st02=f"{delivery_id:04d}", code="A")
            self.assertEqual(receive_999(ledger, ack, sender="DEMOPAYER", payer="demo-payer"), [delivery_id])
            self.assertEqual(ledger.find_unmatched_responses(), [])

    def test_999_for_unknown_delivery_stays_unmatched(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(os.path.join(tmp, "ledger.db"))
            ack = build_999(sender="DEMOPAYER", receiver="DEMOSENDER", when=WHEN, control=7,
                            st02="0001", acknowledged_st02="0099", code="A")
            self.assertEqual(receive_999(ledger, ack, sender="DEMOPAYER", payer="demo-payer"), [None])
            self.assertEqual(len(ledger.find_unmatched_responses()), 1)

    def test_only_999_is_accepted_by_receive_999(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(os.path.join(tmp, "ledger.db"))
            text = envelope([demo_body()], sender="DEMOSENDER", receiver="DEMOPAYER", when=WHEN, control=1)
            with self.assertRaisesRegex(ValueError, "Only 999"):
                receive_999(ledger, text, sender="DEMOPAYER", payer="demo-payer")


if __name__ == "__main__":
    unittest.main()
