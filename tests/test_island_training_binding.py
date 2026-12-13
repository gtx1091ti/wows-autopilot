import unittest
from tools.check_wp2b_map import compare
class IslandBindingTest(unittest.TestCase):
    def test_110517_runner_binding_matches_archived_formal_map(self):
        proof=compare()
        self.assertEqual(proof['identical_opening_frames'],20)
        self.assertEqual(proof['receipt']['width_km'],48)
        self.assertFalse(proof['receipt']['execute'])
