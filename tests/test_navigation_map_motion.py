import unittest

from wows_autopilot.foundation_replay_bridge import MapContactMotion


K = .0026854


class MapMotionTests(unittest.TestCase):
    def setUp(self):
        self.track = MapContactMotion()

    def sample(self, t, along, heading=0, previous=None, base=30):
        return self.track.observe(t, 0, along*K, heading, 45, base, previous)

    def test_early_motion_is_not_a_measured_velocity(self):
        self.assertEqual(self.sample(0, 0)[:2], (0, 0))
        speed, yaw, info = self.sample(.5, 10, previous=0)
        self.assertAlmostEqual(speed, 20)
        self.assertEqual(yaw, 0)
        self.assertEqual(info['state'], 'provisional_map_drift')
        self.assertFalse(info['speedIsMeasured'])
        self.assertIsNone(info['eastKmPerSecond'])
        self.assertIsNone(info['northKmPerSecond'])
        self.assertTrue(self.sample(1.5, 30, previous=.5)[2]['speedIsMeasured'])

    def test_no_fabricated_motion_from_a_duplicate_or_extreme_jump(self):
        self.sample(0, 0)
        self.assertEqual(self.sample(.5, 0, previous=0)[0], 0)
        self.assertEqual(self.sample(.5, 0, previous=.5)[2]['continuousSamples'], 2)
        speed, _, info = self.sample(1, 90, previous=.5)
        self.assertEqual(speed, 0)
        self.assertFalse(info['stationaryConfirmed'])
        self.assertFalse(info['speedIsMeasured'])

    def test_signed_and_ship_specific_provisional_limit(self):
        self.sample(0, 0)
        self.assertAlmostEqual(self.sample(.5, -21, base=25)[0], -30)
        self.assertAlmostEqual(self.sample(1, -42, base=40)[0], -42)

    def test_brief_loss_keeps_hint_but_discards_old_yaw_and_old_samples(self):
        self.sample(0, 0, 270)
        self.sample(2, 40, 285, previous=0)
        speed, yaw, info = self.sample(4, 80, 359, previous=3.5)
        self.assertAlmostEqual(speed, 20)
        self.assertEqual(yaw, 0)
        self.assertEqual(info['continuousSamples'], 1)
        self.assertEqual(info['state'], 'gap_drift_hint')
        self.assertFalse(info['speedIsMeasured'])
        speed, _, info = self.sample(4.5, 85, 359, previous=4)
        self.assertGreater(speed, 10)
        self.assertLess(speed, 20)
        self.assertEqual(info['state'], 'blended_map_drift')
        self.assertAlmostEqual(self.sample(5, 80, 0, previous=4.5)[0], 20)
        speed, yaw, info = self.sample(5.5, 95, 2, previous=5)
        self.assertAlmostEqual(speed, 10)
        self.assertAlmostEqual(yaw, 2)
        self.assertEqual(info['continuousSpanSeconds'], 1.5)
        self.assertTrue(info['speedIsMeasured'])

    def test_capture_pause_without_intermediate_frames_restarts_track(self):
        self.sample(0, 0)
        self.sample(2, 20, previous=0)
        speed, yaw, info = self.sample(20, 400, 90, previous=2)
        self.assertEqual((speed, yaw), (0, 0))
        self.assertFalse(info['speedIsMeasured'])
        self.assertEqual(info['continuousSamples'], 1)

    def test_continuous_mature_samples_are_not_limited_by_provisional_cap(self):
        self.sample(0, 0, 358)
        speed, yaw, info = self.sample(2, 74, 2, previous=0, base=25)
        self.assertAlmostEqual(speed, 37)
        self.assertAlmostEqual(yaw, 2)
        self.assertTrue(info['speedIsMeasured'])
        self.assertAlmostEqual(info['northKmPerSecond'], 37*K)

