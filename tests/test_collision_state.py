import unittest
from wows_autopilot.collision_state import collision_danger_snapshot,warning_level


class CollisionStateTests(unittest.TestCase):
    def frame(self,rows):return {'game_version':'15,11,0,13699633','own_ship':{'uiId':7},'components':{'global':{'collisionDanger':rows}}}

    def test_absent_warning_is_not_safe_water_proof(self):
        r=collision_danger_snapshot(self.frame([]));self.assertTrue(r['absence_is_not_clearance_proof']);self.assertFalse(r['control_authority'])
        self.assertEqual(warning_level(r),0)
        self.assertIsNone(warning_level(collision_danger_snapshot({})))

    def test_enum_and_owner_are_separate(self):
        r=collision_danger_snapshot(self.frame([{'entity_id':9,'data':{'state':4}}]))
        self.assertEqual(r['observations'][0]['label'],'collision');self.assertFalse(r['own_binding_live_verified'])
        self.assertEqual(warning_level(r),4)

    def test_own_match_keeps_unknown_enum_unknown(self):
        r=collision_danger_snapshot(self.frame([{'entity_id':7,'data':{'state':0}}]))
        self.assertEqual(r['observations'][0]['label'],'unknown');self.assertTrue(r['own_binding_live_verified'])
        self.assertIsNone(warning_level(r))
