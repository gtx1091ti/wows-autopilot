import unittest
from dataclasses import replace
from math import radians,hypot
from wows_autopilot.motion_hypothesis_filter import assess
from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis,EnemySteeringHypothesis,rollout
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState
from wows_autopilot.path_intercept import TargetPath
from wows_autopilot.control_rollout import MotionParameters

class MotionHypothesisFilterTests(unittest.TestCase):
    def setUp(self):
        p=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        self.h=EnemyPropulsionHypothesis('full','s/1',0,2,p,PropulsionState(20,1.78,4),4,0,0,'synthetic','hypothesis',7001)

    def observations(self,h,duration):
        result=rollout((0,0),h,duration);speed=TargetPath(result['states'])
        heading=TargetPath([(0,h.heading_radians,0)]+[(r[0],radians(r[3]),0) for r in result['steering_states']]) if h.steering else None
        return [{'sequence':n,'game_clock':n*.5,'position_km':result['path'].at(n*.5),
            'speed_knots':speed.at(n*.5)[0],'heading_radians':heading.at(n*.5)[0] if heading else h.heading_radians+h.turn_rate_rad_s*n*.5} for n in range(int(duration*2)+1)]

    def run_filter(self,observations,candidates):
        return assess(observations,candidates,context='s/1',target_id=2,ship_parameter_id=7001,
            speed_source='synthetic',speed_tolerance_knots=.2,position_tolerance_m=2,heading_tolerance_degrees=.2)

    def test_acceleration_history_rejects_braking_but_never_claims_direct_state(self):
        rows=self.observations(self.h,6);brake=replace(self.h,name='brake',commanded_gear=0)
        result=self.run_filter(rows,[self.h,brake])
        self.assertEqual(result['state'],'single_compatible_candidate')
        self.assertEqual(result['compatible_hypotheses'][0].source_frame,12)
        self.assertFalse(result['engine_state_directly_observed'])
        self.assertIsNone(result['selected_hypothesis'])

    def test_indistinguishable_low_speed_gears_remain_ambiguous(self):
        full=replace(self.h,state=PropulsionState(),name='full')
        three_quarters=replace(full,name='three_quarters',commanded_gear=3)
        result=self.run_filter(self.observations(full,2),[full,three_quarters])
        self.assertEqual(result['state'],'ambiguous_candidates')
        self.assertEqual(len(result['compatible_hypotheses']),2)

    def test_wrong_ship_and_unexplained_motion_are_not_silently_accepted(self):
        rows=self.observations(self.h,6)
        with self.assertRaises(ValueError):self.run_filter(rows,[replace(self.h,parameters_ship_id=7002)])
        for r in rows:r['speed_knots']+=20
        self.assertEqual(self.run_filter(rows,[self.h])['state'],'no_candidate_explains_history')

    def test_hidden_control_labels_are_not_used_in_matching(self):
        rows=self.observations(self.h,6);a=self.run_filter(rows,[self.h])
        for r in rows:r['telegraph']=-1;r['rudder_command']=2
        b=self.run_filter(rows,[self.h]);self.assertEqual(a['diagnostics'],b['diagnostics'])

    def test_recent_turn_is_not_hidden_by_low_average_heading_error(self):
        rows=self.observations(self.h,6);rows[-1]['heading_radians']=.12
        result=assess(rows,[self.h],context='s/1',target_id=2,ship_parameter_id=7001,speed_source='synthetic')
        self.assertLess(result['diagnostics'][0]['heading_rmse_degrees'],3)
        self.assertEqual(result['state'],'no_candidate_explains_history')

    def test_turning_deceleration_is_not_misidentified_as_straight_braking(self):
        steering=EnemySteeringHypothesis(MotionParameters(full_rudder_speed_loss=.25),1,((0,2),),'synthetic turn response',7001)
        turning=replace(self.h,name='full_power_turn',state=PropulsionState(self.h.parameters.max_forward,self.h.parameters.power_forward,4),steering=steering)
        braking=replace(turning,name='straight_braking',commanded_gear=0,steering=replace(steering,initial_rudder_fraction=0,rudder_commands=((0,0),)))
        truth=rollout((0,0),turning,6);speed=TargetPath(truth['states'])
        heading=TargetPath([(0,0,0)]+[(r[0],radians(r[3]),0) for r in truth['steering_states']])
        rows=[{'sequence':n,'game_clock':n*.5,'position_km':truth['path'].at(n*.5),
            'speed_knots':speed.at(n*.5)[0],'heading_radians':heading.at(n*.5)[0]} for n in range(13)]
        result=assess(rows,[turning,braking],context='s/1',target_id=2,ship_parameter_id=7001,
            speed_source='synthetic',speed_tolerance_knots=5,position_tolerance_m=200,heading_tolerance_degrees=3)
        self.assertLess(rows[-1]['speed_knots'],rows[0]['speed_knots'])
        rejected=next(r for r in result['diagnostics'] if r['name']=='straight_braking')
        self.assertLess(rejected['speed_rmse_knots'],5)
        self.assertGreater(rejected['heading_rmse_degrees'],3)
        self.assertEqual([h.name for h in result['compatible_hypotheses']],['full_power_turn'])

    def test_unaligned_hud_velocity_cannot_be_treated_as_physical_state(self):
        with self.assertRaisesRegex(ValueError,'HUD'):
            assess(self.observations(self.h,6),[self.h],context='s/1',target_id=2,ship_parameter_id=7001,speed_source='hud_display')

    def test_recent_throttle_change_updates_current_command_without_reusing_old_state(self):
        changed=replace(self.h,name='recent_stop',gear_commands=((0,4),(3,0),(8,2)))
        rows=self.observations(changed,6)
        result=self.run_filter(rows,[self.h,changed])
        self.assertEqual([h.name for h in result['compatible_hypotheses']],['recent_stop'])
        current=result['compatible_hypotheses'][0]
        self.assertEqual(current.commanded_gear,0)
        self.assertEqual(current.gear_commands,((0,0),(2,2)))
        self.assertLess(current.state.power,0)

    def test_simultaneous_braking_and_rudder_change_are_retained_as_one_candidate(self):
        steering=EnemySteeringHypothesis(MotionParameters(full_rudder_speed_loss=.25),0,((0,0),(3,2)),'synthetic turn response',7001)
        combined=replace(self.h,name='brake_and_turn',gear_commands=((0,4),(3,0)),steering=steering)
        only_braking=replace(combined,name='brake_only',steering=replace(steering,rudder_commands=((0,0),)))
        only_turning=replace(combined,name='turn_only',gear_commands=None)
        result=self.run_filter(self.observations(combined,8),[combined,only_braking,only_turning])
        self.assertEqual([h.name for h in result['compatible_hypotheses']],['brake_and_turn'])
        current=result['compatible_hypotheses'][0]
        self.assertEqual(current.commanded_gear,0)
        self.assertEqual(current.steering.rudder_commands[0],(0,2))

    def test_interval_speed_is_compared_as_an_interval_and_not_installed_as_current_speed(self):
        rows=self.observations(self.h,6);truth=rollout((0,0),self.h,6)
        for row in rows[1:]:
            start=max(0,row['game_clock']-1.5);a=truth['path'].at(start);b=row['position_km']
            row['speed_knots']=hypot(b[0]-a[0],b[1]-a[1])/(row['game_clock']-start)/.0026854
            row['speed_window']={'start_game_clock':start,'start_position_km':a,'km_per_second_per_knot':.0026854}
        result=assess(rows,[self.h],context='s/1',target_id=2,ship_parameter_id=7001,
            speed_source='position_window_difference',speed_tolerance_knots=.001)
        self.assertEqual(result['state'],'single_compatible_candidate')
        actual=truth['final_propulsion_state'].speed
        self.assertAlmostEqual(result['compatible_hypotheses'][0].state.speed,actual)
        self.assertGreater(abs(actual-rows[-1]['speed_knots']),.1)
        wrong=assess(rows,[self.h],context='s/1',target_id=2,ship_parameter_id=7001,
            speed_source='position_difference',speed_tolerance_knots=.001)
        self.assertEqual(wrong['state'],'no_candidate_explains_history')

    def test_current_turn_rate_rejects_a_turn_hidden_inside_heading_tolerance(self):
        rows=self.observations(self.h,6);turning=replace(self.h,name='turn',turn_rate_rad_s=.006)
        baseline=assess(rows,[turning],context='s/1',target_id=2,ship_parameter_id=7001,speed_source='synthetic')
        self.assertEqual(baseline['state'],'single_compatible_candidate')
        for row in rows:
            row['turn_rate_rad_s']=0.
            row['turn_rate_window']={'start_game_clock':row['game_clock']-1.5,'start_heading_radians':0.}
        result=assess(rows,[self.h,turning],context='s/1',target_id=2,ship_parameter_id=7001,speed_source='synthetic')
        self.assertEqual([h.name for h in result['compatible_hypotheses']],['full'])
        wrong=next(d for d in result['diagnostics'] if d['name']=='turn')
        self.assertLess(wrong['latest_heading_error_degrees'],3.)
        self.assertGreater(wrong['latest_turn_rate_error_deg_s'],.25)
