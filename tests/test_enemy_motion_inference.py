import unittest
from dataclasses import replace
from math import radians
from types import SimpleNamespace as NS
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.propulsion import PropulsionParameters, PropulsionState
from wows_autopilot.enemy_propulsion import rollout
from wows_autopilot.enemy_motion_inference import (
    MotionProfileHypothesis, initial_rudder_candidates, build_candidates, transition_candidates, infer_motion, final_predictions)
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.path_intercept import TargetPath


class EnemyMotionInferenceTests(unittest.TestCase):
    def setUp(self):
        propulsion = PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        self.parameters = MotionParameters(propulsion=propulsion, full_rudder_speed_loss=.25)
        self.profile = MotionProfileHypothesis('synthetic', 7001, self.parameters, 'synthetic ship model')
        self.first = {'sequence':0, 'game_clock':0., 'speed_knots':20., 'heading_radians':0., 'position_km':(0.,0.)}
        self.identity = dict(context='s/1',target_id=2,ship_parameter_id=7001,initial_turn_rate_rad_s=0.)

    def observations(self, h, duration=6):
        outcome = rollout((0,0),h,duration)
        speed = TargetPath(outcome['states'])
        heading = TargetPath([(0,h.heading_radians,0)]+[(r[0],radians(r[3]),0) for r in outcome['steering_states']])
        return [dict(sequence=n,game_clock=n*.5,position_km=outcome['path'].at(n*.5),
            speed_knots=speed.at(n*.5)[0],heading_radians=heading.at(n*.5)[0]) for n in range(duration*2+1)]

    def test_positive_turn_rate_can_already_mean_countersteering(self):
        steady = initial_rudder_candidates(self.parameters,20,.03,0)
        recovering = initial_rudder_candidates(self.parameters,20,.03,-.02)
        self.assertGreater(max(steady),0)
        self.assertGreaterEqual(min(steady),0)
        self.assertLess(min(recovering),0)
        self.assertEqual(initial_rudder_candidates(self.parameters,0,0),(-1.,0.,1.))

    def test_partial_rudder_and_negative_engine_power_are_not_omitted(self):
        bank = build_candidates([self.first],[self.profile],**self.identity)
        self.assertEqual({h.steering.rudder_commands[0][1] for h in bank},{-2,-1,0,1,2})
        self.assertTrue(any(h.state.power<0 and h.commanded_gear==4 for h in bank))
        with self.assertRaisesRegex(ValueError,'different ship'):
            build_candidates([self.first],[replace(self.profile,ship_parameter_id=7002)],**self.identity)

    def test_control_changes_can_occur_at_different_times(self):
        bank = build_candidates([self.first],[self.profile],**self.identity)
        seed = next(h for h in bank if h.commanded_gear==4 and h.steering.rudder_commands==((0,0),))
        changes = transition_candidates([seed],6)
        self.assertTrue(any(h.gear_commands==((0,4),(2.,0)) and h.steering.rudder_commands==((0,0),(4.,1)) for h in changes))

    def test_fit_never_uses_control_labels_and_keeps_transition_ambiguity(self):
        bank = build_candidates([self.first],[self.profile],**self.identity)
        truth = next(h for h in bank if h.commanded_gear==4 and h.state.power==self.parameters.propulsion.power_forward and h.steering.rudder_commands==((0,1),))
        rows = self.observations(truth)
        result = infer_motion(rows,[self.profile],speed_source='synthetic',**self.identity)
        self.assertGreater(result['transition_candidate_count'],0)
        self.assertTrue(any(h.commanded_gear==4 and h.steering.rudder_commands[0][1]==1 for h in result['compatible_hypotheses']))
        for row in rows:
            row['telegraph']=-1
            row['rudder_command']=-2
        repeated = infer_motion(rows,[self.profile],speed_source='synthetic',cache_propulsion=False,**self.identity)
        self.assertEqual(result['diagnostics'],repeated['diagnostics'])
        self.assertEqual(result['compatible_hypotheses'],repeated['compatible_hypotheses'])
        self.assertGreater(result['propulsion_cache']['hits'],0)
        self.assertFalse(result['engine_state_directly_observed'])
        self.assertIsNone(result['selected_hypothesis'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_final_bridge_preserves_every_candidate_and_rejects_relabeling(self):
        bank = build_candidates([self.first],[self.profile],**self.identity)
        world = NS(source_session='s',battle_serial=1,sequence=0,game_clock=0.,native_unit_km=.03,
            ships=(NS(own=True,alive=True,entity_id=1,team_id=0),
                   NS(own=False,alive=True,entity_id=2,team_id=1,parameter_id=7001,metric_xz_km=(0,0))))
        result = dict(context='s/1',source_frame=0,observed_at=0.,target_id=2,compatible_hypotheses=bank[:30])
        dimensions = ShipDimensions(263,8,parameter_id=7001)
        projected = final_predictions(world,result,dimensions=dimensions,aim_part='upper_belt',horizon_s=6)
        self.assertEqual(len(projected['predictions']),30)
        self.assertIsNone(projected['selected_hypothesis'])
        self.assertTrue(all(p.impact_path is not None and p.heading_path is not None for p in projected['predictions']))
        distinct=tuple(replace(bank[0],name=str(i),heading_radians=i*.0001) for i in range(129))
        too_many = final_predictions(world,dict(result,compatible_hypotheses=distinct),dimensions=dimensions,aim_part='upper_belt')
        self.assertEqual(too_many['state'],'candidate_count_exceeds_final_budget')
        self.assertEqual(too_many['predictions'],())
        world.sequence=1
        with self.assertRaisesRegex(ValueError,'current world'):
            final_predictions(world,result,dimensions=dimensions,aim_part='upper_belt')


if __name__=='__main__':unittest.main()
