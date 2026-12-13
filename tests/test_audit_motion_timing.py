import unittest

from tools.audit_motion_timing import split_history
from wows_autopilot.control_rollout import Controls


class TimingAuditTests(unittest.TestCase):
    def setUp(self):
        self.old = Controls(2, 0)
        self.new = Controls(3, -1)
        self.events = [(.25, 'q'), (.125, 'w')]

    def split(self, mode):
        return split_history(0, .5, self.old, self.new, self.events, mode)

    def test_axes_stay_independent(self):
        self.assertEqual(self.split('telegraph'), [(.125, self.old), (.375, Controls(3, 0))])
        self.assertEqual(self.split('rudder'), [(.25, self.old), (.25, Controls(2, -1))])

    def test_time_conservation_and_order(self):
        for mode in ('both', 'midpoint'):
            parts = self.split(mode)
            self.assertEqual(sum(dt for dt, _ in parts), .5)
            self.assertEqual([c for _, c in parts], [self.old, Controls(3, 0), self.new])
        self.assertEqual(self.split('midpoint')[0][0], .3125)

    def test_bad_ack_invalidates_both_axes(self):
        for events in (self.events[:1], self.events + [(.4, 'w')], [(.5, 'q'), (.2, 'w')]):
            self.assertIsNone(split_history(0, .5, self.old, self.new, events, 'telegraph'))
