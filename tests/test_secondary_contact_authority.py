from unittest import TestCase
from wows_autopilot.weapon_orders import Target, plan_weapon_orders


class SecondaryAuthorityTests(TestCase):
    def orders(self, primary, support, locked=None):
        targets=[Target(1,'Battleship',13,.7),Target(3,'Cruiser',8,.55)]
        return {o.weapon:o for o in plan_weapon_orders(targets,[], 'battle',1,10,
            main_target_override=primary,locked_secondary=locked,secondary_range=12.5,
            mark_limit_km=12.5,unified_priority=True,secondary_contacts=support)}

    def test_a_blocked_main_ray_cannot_delete_a_verified_secondary_lane(self):
        receiver=Target(2,'Cruiser',7,.6)
        q=self.orders(1,[receiver],locked=2)
        self.assertEqual((q['main'].target_id,q['secondary'].target_id),(1,2))
        self.assertEqual(q['secondary'].action,'keep_priority')
        q=self.orders(None,[receiver])
        self.assertIsNone(q['main'].target_id)
        self.assertEqual(q['secondary'].target_id,2)

    def test_a_common_eligible_target_still_combines_both_batteries(self):
        q=self.orders(3,[Target(2,'Cruiser',7,.6),Target(3,'Cruiser',8,.55)],locked=2)
        self.assertEqual((q['main'].target_id,q['secondary'].target_id),(3,3))
        q=self.orders(3,[])
        self.assertEqual(q['main'].target_id,3)
        self.assertEqual(q['secondary'].action,'hold')
        for bad in [dict(enemy=False),dict(alive=False),dict(visible=False)]:
            self.assertIsNone(self.orders(1,[Target(2,'Cruiser',7,.6,**bad)])['secondary'].target_id)
        self.assertIsNone(self.orders(None,[Target(2,'Cruiser',13,.6)])['secondary'].target_id)
