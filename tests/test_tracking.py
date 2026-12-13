import unittest
from dataclasses import replace

from wows_autopilot.model import Contact
from wows_autopilot.tracking import ContactTracker


class TrackingTests(unittest.TestCase):
    def test_motion_uses_local_timestamped_observations(self):
        tracker = ContactTracker()
        one = Contact('a', 'DD', 1, 2, 100)
        tracker.update('b1', [one], 100)
        result = tracker.update('b1', [replace(one, x=1.1, observed_at=101)], 101)
        self.assertAlmostEqual(result[0].vx, .1)
        self.assertEqual(result[0].vy, 0)

    def test_ocr_teleport_downgrades_confidence(self):
        tracker = ContactTracker()
        one = Contact('a', 'DD', 1, 2, 100)
        tracker.update('b1', [one], 100)
        result = tracker.update('b1', [replace(one, x=8, observed_at=101)], 101)
        self.assertLess(result[0].confidence, .9)
        self.assertEqual(result[0].vx, 0)

    def test_hidden_absent_and_new_battle_do_not_leak_old_tracks(self):
        tracker = ContactTracker()
        one = Contact('a', 'DD', 1, 2, 100)
        tracker.update('b1', [one], 100)
        self.assertEqual(tracker.update('b1', [replace(one, visible=False)], 100), ())
        self.assertEqual(tracker.histories, {})
        tracker.update('b1', [one], 100)
        self.assertEqual(tracker.update('b1', [], 100), ())
        self.assertEqual(tracker.histories, {})
        tracker.update('b1', [one], 100)
        result = tracker.update('b2', [replace(one, x=2, observed_at=101)], 101)
        self.assertEqual(result[0].vx, 0)

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):
            ContactTracker().update('b1', [Contact('a', 'DD', 1, 2, 100)] * 2, 100)
