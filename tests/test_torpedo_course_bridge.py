"""Regression tests for the Python -> JS course assessment. No client IO."""
import shutil
import unittest
from unittest.mock import Mock

from tests.test_director_training_bridge import ROOT, observation, public_map
from wows_autopilot.director_training_bridge import DirectorTrainingBridge


@unittest.skipUnless(shutil.which('node'), 'Node runtime required')
class CourseTests(unittest.TestCase):
    def setUp(self):
        self.bridge = DirectorTrainingBridge(ROOT, public_map(), interval=1.5)
        self.addCleanup(self.bridge.close)
        self.bridge.torpedoes.update = Mock()
        self.seq = 0

    def tick(self, tracks):
        self.seq += 1
        self.bridge.torpedoes.update.return_value = tracks
        return self.bridge.observe(*observation(self.seq, 10 + self.seq * .10))

    def test_current_positions_uncertainty_and_first_clear_frame(self):
        # Centred own position in this fixture is (0,-16.2).
        known = dict(id=[7,10],x=18.6,north=1.8,vx=.16,vn=0.,velocity_known=True,uncertainty_km=.05)
        unknown = dict(id=[7,11],x=18.,north=28.,velocity_known=False,uncertainty_km=.05)
        first = self.tick([known,unknown])['proposal']
        self.assertFalse(first['strategy']['torpedoCourse']['blocking'])
        self.assertEqual(first['diagnostics']['director']['observedTorpedoes'], 1)
        self.assertEqual(first['diagnostics']['director']['unresolvedTorpedoes'], 1)
        close = self.tick([known,dict(unknown,north=2.8)])['proposal']['strategy']['torpedoCourse']
        self.assertTrue(close['uncertain'] and close['blocking'])
        uncertain = self.tick([dict(known,uncertainty_km=.55)])['proposal']['strategy']['torpedoCourse']
        self.assertTrue(uncertain['blocking'])
        self.assertEqual(uncertain['conflicts'], 1)
        clear = self.tick([])
        self.assertTrue(clear['refreshed'])
        self.assertNotIn('torpedoCourse',clear['proposal']['strategy'])
        self.assertFalse(self.tick([])['refreshed'])

    def test_crossing_uses_position_and_velocity_in_the_same_origin_and_clock(self):
        crossing = dict(id=[8,11],x=16.8,north=1.8,vx=.15,vn=0.,velocity_known=True,uncertainty_km=.05)
        a=self.tick([crossing])['proposal']['strategy']['torpedoCourse']
        self.assertTrue(a['blocking'])
        self.assertGreater(a['firstConflictSeconds'],5)
        self.assertLess(a['firstConflictSeconds'],8)
        b=self.tick([dict(crossing,vx=-.15)])['proposal']['strategy']['torpedoCourse']
        self.assertFalse(b['blocking'])
        self.assertIsNone(b['firstConflictSeconds'])
