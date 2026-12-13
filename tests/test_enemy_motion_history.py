import unittest
from types import SimpleNamespace as NS
from wows_autopilot.enemy_motion_history import EnemyMotionHistory


class EnemyMotionHistoryTests(unittest.TestCase):
    def world(self,n,width=40,height=20):
        # Same normalized displacement; independent X/Z scale and inverted map Y.
        ship=NS(entity_id=2,parameter_id=7001,alive=True,map_xy=(.5+n*.001,.5-n*.001),
                metric_xz_km=(100+n*.04,200+n*.02),heading_degrees=45.)
        return NS(source_session='s',battle_serial=1,map_name='map',sequence=n,game_clock=n*.5,
                  map_width_km=width,map_height_km=height,ships=(ship,))

    def test_map_dimensions_and_causal_difference_determine_velocity(self):
        history=EnemyMotionHistory()
        for n in range(20):history.update(self.world(n),2)
        world=self.world(19);observations=history.observations(world,2)
        self.assertAlmostEqual(observations[-1]['speed_knots'],(.04**2+.02**2)**.5/.5/.0026854)
        self.assertEqual(observations[-1]['position_km'],world.ships[0].metric_xz_km)
        changed=self.world(19,80,40)
        rescaled=history.observations(changed,2)
        self.assertAlmostEqual(rescaled[-1]['speed_knots'],observations[-1]['speed_knots']*2)
        args=history.inference_arguments(world,2,())
        self.assertIsNotNone(args)
        self.assertEqual(args['speed_source'],'position_window_difference')
        self.assertAlmostEqual(args['initial_turn_acceleration_rad_s2'],0)

    def test_gap_or_context_change_clears_old_history(self):
        history=EnemyMotionHistory()
        for n in range(20):history.update(self.world(n),2)
        history.update(self.world(25),2)
        self.assertEqual(history.observations(self.world(25),2),[])
        world=self.world(26);world.battle_serial=2
        history.update(world,2)
        self.assertIsNone(history.inference_arguments(world,2,()))


if __name__=='__main__':unittest.main()
