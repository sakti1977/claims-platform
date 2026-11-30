import unittest

from denial import Queue
from remedy import APPEALABLE, may_appeal, remedy_for


class RemedyTest(unittest.TestCase):
    def test_non_affirmation_is_never_appealable(self):
        self.assertFalse(may_appeal(Queue.NON_AFFIRMATION))
        self.assertNotIn("Appeal", remedy_for(Queue.NON_AFFIRMATION))

    def test_only_post_payment_denials_appeal(self):
        self.assertEqual(frozenset({Queue.APPEAL_REVIEW}), APPEALABLE)
        self.assertTrue(may_appeal(Queue.APPEAL_REVIEW))

    def test_every_queue_has_a_remedy(self):
        for queue in Queue:
            self.assertTrue(remedy_for(queue))


if __name__ == "__main__":
    unittest.main(verbosity=2)
