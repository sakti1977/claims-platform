import unittest

from denial import LineAdjudication, Queue, classify_line


def adj(**kw):
    base = dict(hcpcs="63655", group_code="CO", in_scope=True, place_of_service="11")
    base.update(kw)
    return LineAdjudication(**base)


class DenialClassifierTests(unittest.TestCase):
    def test_no_denial(self):
        self.assertEqual(classify_line(adj(carc=None)).queue, Queue.NONE)

    def test_utn_mismatch_goes_to_claim_correction(self):
        r = classify_line(adj(carc="284", rarc="MA130"))
        self.assertEqual(r.queue, Queue.CLAIM_CORRECTION)

    def test_associated_service_goes_to_follow_primary(self):
        r = classify_line(adj(hcpcs="64582", carc="50", msn="16.26", place_of_service="22"))
        self.assertEqual(r.queue, Queue.FOLLOW_PRIMARY)
        self.assertEqual(r.flags, ())

    def test_associated_service_outside_pos_goes_to_manual_review(self):
        # BR 14205.33.1: CWF edits associated services only in POS 11, 12, 19, 22, 24
        r = classify_line(adj(carc="50", msn="16.26", place_of_service="21"))
        self.assertEqual(r.queue, Queue.MANUAL_REVIEW)
        self.assertIn("outside the CWF edit set", r.reason)

    def test_adr_non_response(self):
        r = classify_line(adj(carc="16", rarc="M62"))
        self.assertEqual(r.queue, Queue.ADR_RESPONSE)
        self.assertIn("45 days", r.remedy)

    def test_n210_claim_denial_is_appealable(self):
        # Transmittal 13652 BR 14205.16.1: "Alert: You may appeal this decision"
        r = classify_line(adj(carc="39", rarc="N210"))
        self.assertEqual(r.queue, Queue.APPEAL_REVIEW)
        self.assertIn("may appeal", r.remedy)
        self.assertIn("prior authorization decision itself is not appealable", r.remedy)

    def test_non_affirmation_furnished_without_abn_flagged(self):
        r = classify_line(adj(carc="39", rarc="N210", furnished=True, abn_on_file=False,
                              ga_modifier=False))
        self.assertEqual(r.queue, Queue.APPEAL_REVIEW)
        self.assertTrue(any("ABN" in f for f in r.flags))
        self.assertTrue(any("GA" in f for f in r.flags))

    def test_non_affirmation_furnished_with_abn_and_ga_no_flags(self):
        r = classify_line(adj(carc="39", rarc="N210", furnished=True, abn_on_file=True,
                              ga_modifier=True))
        self.assertEqual(r.flags, ("Service furnished after a non-affirmation: check ABN and GA modifier",))

    def test_post_payment_denial_on_furnished_in_scope_is_appealable(self):
        r = classify_line(adj(carc="197", furnished=True, in_scope=True))
        self.assertEqual(r.queue, Queue.APPEAL_REVIEW)

    def test_patient_responsibility_denial_is_not_appeal_review(self):
        r = classify_line(adj(group_code="PR", carc="1", furnished=True))
        self.assertEqual(r.queue, Queue.MANUAL_REVIEW)

    def test_unknown_code_goes_to_manual_review(self):
        r = classify_line(adj(carc="999", rarc=None, in_scope=False))
        self.assertEqual(r.queue, Queue.MANUAL_REVIEW)
        self.assertIn("do not assume", r.remedy)

    def test_rule_matching_needs_both_codes_for_rarc_rules(self):
        # CARC 39 alone (no N210) must not be treated as a confirmed appeal right.
        r = classify_line(adj(carc="39", rarc=None))
        self.assertEqual(r.queue, Queue.MANUAL_REVIEW)


    def test_carc50_without_pos_is_flagged_not_routed_as_confirmed(self):
        r = classify_line(adj(carc="50", msn="16.26", place_of_service=None))
        self.assertEqual(r.queue, Queue.FOLLOW_PRIMARY)
        self.assertTrue(any("Place of service not provided" in f for f in r.flags))


if __name__ == "__main__":
    unittest.main()
