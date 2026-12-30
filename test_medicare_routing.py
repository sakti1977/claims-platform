import copy
import tempfile
import unittest
from datetime import date
from pathlib import Path

import medicare_routing
from claims import Ledger, SimulatedClearinghouse
from medicare_routing import (
    AB_CONTRACTS, CODE_LISTS, DME_CONTRACTS, CannotRoute, address_check, load_code_list,
    medicare_check, readdress, route,
)

# Synthetic. Walter lives in Florida and is treated in Indiana and Ohio.
FLORIDA = {"address": {"line1": "1 DEMO ST", "city": "TAMPA", "state": "FL", "zip": "33601"}}


def claim(code="99213", **overrides):
    base = {
        "hospital": "harborline", "source": "walter", "revision": 1, "payer": "MEDICARE-J8",
        "type": "P", "service_date": "2027-01-04", "state": "IN",
        "billing": {"address": {"state": "OH"}}, "subscriber": copy.deepcopy(FLORIDA),
        "lines": [{"code": code, "units": 1, "cents": 10000}],
    }
    base.update(overrides)
    return base


class RouteTest(unittest.TestCase):
    def test_walters_three_claims_go_to_three_contracts_held_by_two_companies(self):
        visit = route(claim())
        hospital = route(claim(type="I"))
        wheelchair = route(claim("K0001"))
        self.assertEqual(["J8", "J15", "DME-C"],
                         [r.contract for r in (visit, hospital, wheelchair)])
        self.assertEqual(["WPS", "CGS", "CGS"],
                         [r.company for r in (visit, hospital, wheelchair)])

    def test_home_visit_is_not_equipment(self):
        self.assertEqual("J8", route(claim("99348", place_of_service="12")).contract)

    def test_wheelchair_in_an_office_is_still_equipment(self):
        self.assertEqual("DME-C", route(claim("K0001", place_of_service="11")).contract)

    def test_delivery_address_does_not_change_the_contract(self):
        sent_to_ohio = claim("K0001", delivery={"address": {"state": "OH"}})
        self.assertEqual("DME-C", route(sent_to_ohio).contract)

    def test_wheelchair_without_patient_address_cannot_be_routed(self):
        with self.assertRaisesRegex(CannotRoute, "permanent address is missing"):
            route(claim("K0001", subscriber={}))

    def test_visit_does_not_need_the_patient_address(self):
        self.assertEqual("J8", route(claim(subscriber={})).contract)

    def test_conditional_code_needs_a_decision(self):
        with self.assertRaisesRegex(CannotRoute, "A4206 is conditional.*incident to a physician"):
            route(claim("A4206"))

    def test_conditional_code_follows_the_decision(self):
        def decided(value):
            return route(claim(lines=[{"code": "A4206", "units": 1, "cents": 1,
                                       "jurisdiction": value}])).contract
        self.assertEqual("J8", decided("part_b"))
        self.assertEqual("DME-C", decided("dme"))

    def test_a_decision_cannot_override_an_unconditional_code(self):
        line = {"code": "K0001", "units": 1, "cents": 1, "jurisdiction": "part_b"}
        self.assertEqual("DME-C", route(claim(lines=[line])).contract)

    def test_mixed_claim_must_be_split(self):
        lines = [{"code": c, "units": 1, "cents": 1} for c in ("99213", "K0001")]
        with self.assertRaisesRegex(CannotRoute, "split it in two"):
            route(claim(lines=lines))

    def test_virginia_part_b_is_ambiguous_but_other_virginia_claims_are_not(self):
        with self.assertRaisesRegex(CannotRoute, "JL or JM"):
            route(claim(state="VA"))
        virginia = {"address": {"state": "VA"}}
        self.assertEqual("JM", route(claim(type="I", billing=virginia)).contract)
        self.assertEqual("DME-C", route(claim("K0001", subscriber=virginia)).contract)

    def test_missing_or_unknown_state(self):
        for state in (None, "ZZ"):
            with self.subTest(state=state), self.assertRaises(CannotRoute):
                route(claim(state=state))


class CodeListTest(unittest.TestCase):
    def test_every_list_loads(self):
        for _, name in CODE_LISTS:
            with self.subTest(name=name):
                self.assertGreater(len(load_code_list(name)), 392)

    def test_ranges_and_separate_codes(self):
        codes = load_code_list("dmepos_jurisdiction_2026_10.csv")
        # "K0001 - K0108" is a range; "E3000 , E3200" is two codes.
        self.assertEqual("equipment", codes["K0050"][0])
        self.assertIn("E3000", codes)
        self.assertIn("E3200", codes)
        self.assertNotIn("E3100", codes)

    def test_service_date_before_the_first_list_is_held_not_guessed(self):
        with self.assertRaisesRegex(CannotRoute, "no equipment code list"):
            route(claim("K0001", service_date="2026-09-30"))

    def test_line_service_date_picks_the_list(self):
        line = {"code": "K0001", "units": 1, "cents": 1, "service_date": "2026-09-30"}
        with self.assertRaisesRegex(CannotRoute, "2026-09-30"):
            route(claim(lines=[line]))

    def test_newest_applicable_list_wins(self):
        original = medicare_routing.CODE_LISTS
        self.addCleanup(setattr, medicare_routing, "CODE_LISTS", original)
        medicare_routing.CODE_LISTS = (*original, (date(2027, 4, 1), "not-yet-in-force.csv"))
        self.assertEqual("DME-C", route(claim("K0001")).contract)


class ContractTableTest(unittest.TestCase):
    def test_each_state_has_exactly_one_contract_of_each_kind(self):
        covered = []
        for table in (AB_CONTRACTS, DME_CONTRACTS):
            states = [s for _, names in table.values() for s in names.split()]
            self.assertEqual(len(states), len(set(states)))
            covered.append(set(states))
        self.assertEqual(*covered)
        self.assertEqual(56, len(covered[0]))  # 50 states, DC and 5 territories


class LedgerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        self.ledger = Ledger(path / "ledger.db", checks=[medicare_check])
        self.gateway = SimulatedClearinghouse(path / "gateway.db")
        self.addCleanup(self.gateway.db.close)
        self.addCleanup(self.ledger.db.close)
        self.ledger.publish("v1", {})
        for payer in ("MEDICARE-J8", "MEDICARE-J15", "MEDICARE-DME-C", "demo-payer"):
            self.ledger.activate(payer, "v1")
        self.ledger.set_enrollment("harborline", "MEDICARE-CEDI", "active")

    def stage(self, item):
        findings, delivery = self.ledger.stage(self.ledger.intake(item))
        return findings, delivery, self.ledger.explain(delivery)["state"]

    def test_wheelchair_addressed_by_site_is_held(self):
        findings, delivery, state = self.stage(claim("K0001", payer="MEDICARE-J15"))
        self.assertEqual("held", state)
        self.assertIn("belongs to MEDICARE-DME-C", findings[0])
        with self.assertRaises(ValueError):
            self.ledger.dispatch(delivery, self.gateway)

    def test_held_claim_is_released_by_a_revision_with_the_address(self):
        first = claim("K0001", payer="MEDICARE-DME-C", subscriber={})
        findings, held, state = self.stage(first)
        self.assertEqual("held", state)
        self.assertIn("permanent address is missing", findings[0])
        findings, delivery, state = self.stage(
            claim("K0001", payer="MEDICARE-DME-C", revision=2))
        self.assertEqual(([], held, "staged"), (findings, delivery, state))
        self.ledger.dispatch(delivery, self.gateway)
        self.assertEqual("received", self.ledger.explain(delivery)["state"])

    def test_other_payers_are_not_checked(self):
        self.assertEqual(([], "staged"), self.stage(claim("A4206", payer="demo-payer"))[::2])


class ReaddressTest(unittest.TestCase):
    def test_wrong_equipment_region_is_corrected_and_recorded(self):
        original = claim("K0001", payer="MEDICARE-DME-B")
        fixed = readdress(original)
        self.assertEqual(("MEDICARE-DME-C", "MEDICARE-DME-B"),
                         (fixed["payer"], fixed["readdressed_from"]))
        self.assertEqual([], medicare_check(fixed))
        self.assertEqual("MEDICARE-DME-B", original["payer"])

    def test_nothing_else_is_changed(self):
        unchanged = {
            "already right": claim("K0001", payer="MEDICARE-DME-C"),
            "wheelchair at a regional contractor": claim("K0001", payer="MEDICARE-J15"),
            "visit at an equipment region": claim(payer="MEDICARE-DME-B"),
            "no address": claim("K0001", payer="MEDICARE-DME-B", subscriber={}),
            "other payer": claim("K0001", payer="demo-payer"),
        }
        for name, item in unchanged.items():
            with self.subTest(name):
                self.assertEqual(item, readdress(item))


class AddressCheckTest(unittest.TestCase):
    def setUp(self):
        self.check = address_check({"WALTER": "FL"}.get)

    def wheelchair(self, state, payer, member="WALTER", **subscriber):
        return claim("K0001", payer=payer, subscriber={
            "member_id": member, "address": {"state": state}, **subscriber})

    def test_consistent_but_wrong_address_is_caught_only_by_the_record(self):
        wrong = self.wheelchair("OH", "MEDICARE-DME-B")
        self.assertEqual([], medicare_check(wrong))
        self.assertIn("the record says FL", self.check(wrong)[0])

    def test_matching_address_passes(self):
        self.assertEqual([], self.check(self.wheelchair("FL", "MEDICARE-DME-C")))

    def test_a_confirmed_move_passes(self):
        moved = self.wheelchair("OH", "MEDICARE-DME-B", address_confirmed=True)
        self.assertEqual([], self.check(moved))

    def test_patient_without_a_record_is_not_held(self):
        self.assertEqual([], self.check(self.wheelchair("OH", "MEDICARE-DME-B", member="NEW")))

    def test_visit_in_another_state_is_not_affected(self):
        visit = claim(subscriber={"member_id": "WALTER", "address": {"state": "OH"}})
        self.assertEqual([], self.check(visit))


if __name__ == "__main__":
    unittest.main()
