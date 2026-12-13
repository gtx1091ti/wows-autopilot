import unittest
from wows_autopilot.firing_arcs import available
class FiringArcTests(unittest.TestCase):
    def test_aft_turret_orientation_and_wrapped_bow_dead_zone(self):
        mount={'horizSector':[0,0],'deadZone':[[146,-146]]}
        self.assertFalse(available(20,mount,180))
        self.assertTrue(available(35,mount,180))
        self.assertTrue(available(-35,mount,180))
    def test_secondary_mount_rotation_cannot_be_ignored(self):
        mount={'horizSector':[-124,1],'deadZone':[]}
        self.assertFalse(available(30,mount,180))
        self.assertTrue(available(57,mount,180))
