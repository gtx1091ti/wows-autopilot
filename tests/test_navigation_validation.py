import copy
from dataclasses import replace
import unittest

from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.control_rollout import Controls, MotionParameters, MotionState
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.world_state import Battlefield, ShipState


def ship(identity=1, *, own=True, team=1, xy=(.5, .5), heading=0, velocity=(0., 0.)):
    return ShipState(identity, team, own, 'Battleship', True, 76100, 76100,
        (0., 0.), xy, heading, None, None, False, None, map_velocity_xy=velocity)


def world(own=None, *, others=(), width=36, height=36, speed=0, gear=0, rudder=0):
    return Battlefield('session', 1, 10, 100., 0., 'test-map', 'ST_Test', 1,
        speed, gear, rudder, 0., .03, (own or ship(), *others), (), (), width, height)


def arena(width=36, height=36):
    return {'mapName': 'test-map', 'calibrationId': 'test-map-layout', 'source': 'synthetic test geometry',
        'frame': 'centered_east_north_km', 'widthKm': width, 'heightKm': height,
        'obstacles': [], 'searchWaypoints': [{'x': 0, 'n': 0}]}


def frame(value):
    return {'schema': 2, 'battle_started': True, 'session': value.source_session,
        'battle_serial': value.battle_serial, 'sequence': value.sequence, 'game_clock': value.game_clock,
        'visible_torpedoes': []}


class NavigationValidationTests(unittest.TestCase):
    def test_existing_obstacle_overlap_allows_stop_then_reverse_without_waiving_new_hazards(self):
        m=arena();m['obstacles']=[{'x':0.,'n':.2,'radiusKm':.3}]
        motion=MotionState(18,18,0,0,0,0,0)
        braking=self.check(world(gear=1),map_value=m,desired=Controls(-1,0),motion=motion)
        self.assertTrue(braking['allowed'],braking['hazards'])
        self.assertEqual(braking['proposed_key'],'s')
        self.assertTrue(braking['trajectories'][0]['braking_in_initial_overlap'])
        reverse=self.check(world(gear=0),map_value=m,desired=Controls(-1,0),motion=motion)
        self.assertTrue(reverse['allowed'],reverse['hazards'])
        self.assertTrue(all(t['increasing_initial_clearance'] for t in reverse['trajectories']))
        inward=self.check(world(gear=0),map_value=m,desired=Controls(4,0),motion=motion)
        self.assertFalse(inward['allowed'])
        self.assertTrue(any(h['kind']=='public_obstacle' for h in inward['hazards']))
        m['obstacles'].append({'x':0.,'n':-1.,'radiusKm':.1})
        blocked=self.check(world(gear=0),map_value=m,desired=Controls(-1,0),motion=motion)
        self.assertFalse(blocked['allowed'])
        self.assertTrue(any(h['kind']=='public_obstacle' and h['id']==1 for h in blocked['hazards']))

    def test_existing_margin_violation_can_be_escaped_but_not_worsened(self):
        map_value=arena()
        map_value['obstacles']=[{'x':0.,'n':-.25,'radiusKm':.1}]
        away=self.check(world(),map_value=map_value,desired=Controls(4,0))
        self.assertTrue(away['allowed'])
        self.assertTrue(all(branch['increasing_initial_clearance'] for branch in away['trajectories']))
        inward=self.check(world(ship(heading=180)),map_value=map_value,desired=Controls(4,0))
        self.assertFalse(inward['allowed'])
        self.assertTrue(any(h['kind']=='public_obstacle' for h in inward['hazards']))

    def check(self, value=None, *, desired=Controls(4, 2), raw=None, map_value=None, tracks=(), motion=None, now=100.):
        value = value or world()
        return validate_navigation(value, raw or frame(value), motion or MotionState(-100, -100, 180, 30, .7, 0, 0),
            desired, MotionParameters(), map_value or arena(), tracks, now)

    def test_bound_native_position_is_shared_by_observer_validator_and_torpedoes(self):
        from dataclasses import replace
        from wows_autopilot.motion_observer import MotionObserver
        from wows_autopilot.torpedo_tracking import TorpedoTracker
        from wows_autopilot.world_state import own_navigation_position
        proof=dict(method='owned_projection_affine_axes',verified=True,state='verified',context=['session',1],
            own_ui_id=1,map_name='test-map',native_unit_km=.03,width_km=42,height_km=36,
            origin_native_km={'x':.6,'z':-.3})
        own=replace(ship(),native_xz=(22,-9),metric_xz_km=(.66,-.27))
        value=replace(world(own,width=42),map_calibration=proof)
        state,_=MotionObserver(MotionParameters(),42,36).update(value)
        self.assertAlmostEqual(state.x,21.06)
        self.assertAlmostEqual(state.north,18.03)
        checked=self.check(value,map_value=arena(42))
        self.assertEqual(checked['position_source'],'native_affine')
        self.assertAlmostEqual(checked['observed_motion']['x'],state.x)
        self.assertAlmostEqual(checked['observed_motion']['north'],state.north)
        raw=frame(value);raw['visible_torpedoes']=[dict(ownerTeamId=2,uiId=5,shotId=8,position=dict(x=25,z=-9))]
        track=TorpedoTracker().update(value,raw,42,36)[0]
        self.assertAlmostEqual(track['x'],state.x+.09)
        self.assertAlmostEqual(track['north'],state.north)
        for bad in [dict(context=['session',2]),dict(verified=False),dict(width_km=36),dict(own_ui_id=5)]:
            v=replace(value,map_calibration={**proof,**bad})
            self.assertEqual(own_navigation_position(v,own,42,36),(21.,18.,'map_marker'))

    def test_latest_observed_pose_replaces_old_decision_pose_and_returns_bound_key(self):
        value = world(ship(xy=(.25, .75), heading=90), speed=12, gear=2)
        result = self.check(value)
        self.assertTrue(result['allowed'])
        # Live battle 4 wire order: with way on (gear 2) the rudder step precedes the telegraph step.
        self.assertEqual(result['proposed_key'], 'e')
        self.assertEqual(result['observed_motion']['x'], 9)
        self.assertEqual(result['observed_motion']['north'], 9)
        self.assertEqual(result['observed_motion']['heading_deg'], 90)
        self.assertEqual(result['observed_motion']['speed_knots'], 12)
        self.assertEqual(result['context'], ['session', 1])
        self.assertEqual(result['source_sequence'], 10)
        self.assertEqual(result['validation_game_clock'], 100)
        self.assertFalse(result['execute'])
        self.assertFalse(result['exact_safety_proven'])

    def test_no_control_change_still_revalidates_and_can_clear_previous_hold(self):
        result = self.check(desired=Controls(0, 0))
        self.assertTrue(result['allowed'])
        self.assertIsNone(result['proposed_key'])
        self.assertEqual(len(result['trajectories']), 2)

    def test_observation_age_is_carried_before_new_control_takes_effect(self):
        value = world(speed=34, gear=4)
        immediate = self.check(value, desired=Controls(0, 0), now=100.)
        delayed = self.check(value, desired=Controls(0, 0), now=100.5)
        self.assertEqual(delayed['observed_motion'], immediate['observed_motion'])
        self.assertGreater(delayed['actuation_motion_estimate']['north'], immediate['actuation_motion_estimate']['north'])
        self.assertEqual(delayed['observation_age_seconds'], .5)
        self.assertEqual(delayed['trajectories'][0]['points'][-1]['seconds'], 16)

    def test_key_matches_actual_feedback_arbiter_for_all_control_pairs(self):
        feedback = ControlFeedback()
        for current, desired in ((Controls(0, 0), Controls(4, 2)), (Controls(4, 0), Controls(4, -2)),
                                 (Controls(-1, -2), Controls(0, 2)), (Controls(1, 2), Controls(1, 0))):
            value = world(gear=current.telegraph, rudder=current.rudder)
            result = self.check(value, desired=desired)
            self.assertEqual(result['proposed_key'], feedback.preview_key(current, desired, 10, 100))

    def test_convergence_accounts_for_one_step_per_second_instead_of_instant_full_controls(self):
        result = self.check()
        hold, converge = result['trajectories']
        self.assertEqual(result['post_pulse_controls'], {'telegraph': 1, 'rudder': 0})
        self.assertLess(hold['points'][-1]['speed_knots'], converge['points'][-1]['speed_knots'])
        first_second = [p for p in converge['points'] if p['seconds'] <= 1.]
        self.assertTrue(all(p['rudder_fraction'] == 0 for p in first_second))

    def test_both_boundary_dimensions_are_used_and_position_is_not_clamped(self):
        value = world(ship(xy=(.5, .01)), width=48, height=36, speed=34, gear=4)
        result = self.check(value, map_value=arena(48, 36), desired=Controls(4, 0))
        self.assertFalse(result['allowed'])
        self.assertAlmostEqual(result['observed_motion']['north'], 35.64)
        self.assertEqual(result['observed_motion']['x'], 24)
        self.assertTrue(any(h['kind'] == 'map_boundary' for h in result['hazards']))
        self.assertGreater(result['trajectories'][0]['points'][-1]['north'], 36)

    def test_latest_location_can_invalidate_a_previously_clear_route(self):
        self.assertTrue(self.check(desired=Controls(4, 0))['allowed'])
        latest = world(ship(xy=(.5, .015)), speed=30, gear=4)
        result = self.check(latest, desired=Controls(4, 0))
        self.assertFalse(result['allowed'])
        self.assertTrue(result['replan_required'])

    def test_public_circle_is_converted_from_centered_to_absolute_coordinates(self):
        map_value = arena()
        map_value['obstacles'] = [{'x': 0., 'n': 1., 'radiusKm': .1}]
        result = self.check(world(speed=34, gear=4), map_value=map_value, desired=Controls(4, 0))
        self.assertFalse(result['allowed'])
        self.assertTrue(any(h['kind'] == 'public_obstacle' for h in result['hazards']))

    def test_allies_are_included_in_ship_collision_check(self):
        ally = ship(2, own=False, team=1, xy=(.5, .5-.7/36))
        result = self.check(world(others=(ally,), speed=34, gear=4), desired=Controls(4, 0))
        self.assertFalse(result['allowed'])
        self.assertTrue(any(h.get('team_relation') == 'ally' for h in result['hazards']))

    def test_unknown_visible_ship_velocity_is_not_treated_as_stationary_truth(self):
        nearby = ship(2, own=False, team=2, xy=(.5+2/36, .5), velocity=None)
        result = self.check(world(others=(nearby,)), desired=Controls(0, 0))
        self.assertFalse(result['allowed'])
        self.assertTrue(any(h.get('velocity_known') is False for h in result['hazards']))

    def torpedo_case(self, *, known=True, stale=False):
        value = world()
        raw = frame(value)
        raw['visible_torpedoes'] = [{'uiId': 7, 'shotId': 8, 'ownerTeamId': 2,
            'position': {'x': 1/.03, 'z': 0}}]
        track = {'id': [7, 8], 'x': 19.5 if stale else 19., 'north': 18.,
            'vx': -.2 if known else None, 'vn': 0. if known else None,
            'velocity_known': known, 'uncertainty_km': .05}
        return value, raw, track

    def test_observed_torpedo_intercepts_stationary_own_ship(self):
        value, raw, track = self.torpedo_case()
        result = self.check(value, raw=raw, tracks=(track,), desired=Controls(0, 0))
        self.assertFalse(result['allowed'])
        self.assertTrue(any(h['kind'] == 'observed_torpedo_path' for h in result['hazards']))

    def test_unknown_torpedo_velocity_is_recorded_without_inventing_motion_or_vetoing(self):
        # Live battle 15: holding has the same unknown; a missing observation never vetoes a change of orders.
        value, raw, track = self.torpedo_case(known=False)
        result = self.check(value, raw=raw, tracks=(track,), desired=Controls(0, 0))
        self.assertTrue(result['allowed'], result['hazards'])
        self.assertIn('observed_torpedo_velocity_unresolved', [g['kind'] for g in result['observation_gaps']])
        self.assertIsNone(result['metrics']['torpedo_clearance_km'] if 'metrics' in result else None)

    def test_missing_or_stale_current_torpedo_track_is_an_observation_gap(self):
        value, raw, track = self.torpedo_case(stale=True)
        missing = self.check(value, raw=raw, desired=Controls(0, 0))
        stale = self.check(value, raw=raw, tracks=(track,), desired=Controls(0, 0))
        self.assertIn('visible_torpedo_track_missing', [g['kind'] for g in missing['observation_gaps']])
        self.assertIn('torpedo_track_position_stale', [g['kind'] for g in stale['observation_gaps']])
        for result in (missing, stale):
            self.assertNotIn(result.get('observation_gaps')[0]['kind'], [h['kind'] for h in result['hazards']])

    def test_shared_js_and_python_torpedo_rulings(self):
        import json
        import subprocess
        from pathlib import Path
        from wows_autopilot.navigation_validation import steering_context
        from wows_autopilot.motion_runtime import load_shared_motion
        root=Path(__file__).resolve().parents[1]
        model,bundle=load_shared_motion(root)
        w,f,track=self.torpedo_case()
        state=MotionState(18,18,0,0,0,0,0)
        cases=[]
        second=dict(track,id=[9,10],x=18.,north=18.4,vx=0.,vn=0.)
        both=dict(f,visible_torpedoes=f['visible_torpedoes']+[
            dict(f['visible_torpedoes'][0],uiId=9,shotId=10,position={'x':0.,'z':.4/.03})])
        for desired,frame,tracks in ((Controls(0,0),f,[track]),(Controls(4,0),f,[track]),
                                     (Controls(4,0),both,[track,second])):
            proof=validate_navigation(w,frame,state,desired,model.parameters,arena(),tracks,100.,dynamics=model)
            ctx=steering_context(w,frame,state,model.parameters,arena(),tracks,100.)
            cases.append(dict(ctx=ctx,order=dict(telegraph=desired.telegraph,rudder=desired.rudder),expected=proof['allowed']))
        js="""const a=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const m=require('./wows_autopilot/shared_motion').createDynamics(a.bundle);
        const check=require('./wows_autopilot/platform_safety').steeringSafety;
        console.log(JSON.stringify(a.cases.map(c=>check(m,c.ctx,c.order).allowed)));"""
        result=subprocess.run(['node','-e',js],cwd=root,input=json.dumps(dict(bundle=bundle,cases=cases)),
                              text=True,capture_output=True,check=True)
        self.assertEqual([c['expected'] for c in cases],[False,True,False])
        self.assertEqual(json.loads(result.stdout),[False,True,False])

    def test_change_of_orders_no_worse_than_holding_against_torpedo_is_allowed(self):
        # Live battle 15 (1440-1455 s): every helm change was vetoed for a torpedo path that the latched rudder
        # crossed as well; the hull kept turning broadside and took two torpedoes.
        value, raw, track = self.torpedo_case()
        hold = self.check(value, raw=raw, tracks=(track,), desired=Controls(0, 0))
        self.assertFalse(hold['allowed'])
        moving = self.check(value, raw=raw, tracks=(track,), desired=Controls(4, 0))
        self.assertTrue(moving['allowed'], moving['hazards'])
        self.assertTrue(any(w['kind'] == 'observed_torpedo_path' and w['reason'] == 'change_of_orders_no_worse_than_holding'
                            for w in moving['waived_hazards']))

    def test_context_expiry_and_map_mismatch_reject(self):
        value = world()
        bad = frame(value)
        bad['sequence'] += 1
        for result in (self.check(value, raw=bad), self.check(now=100.76),
                       self.check(replace(value, map_width_km=48))):
            self.assertFalse(result['allowed'])
            self.assertEqual(result['status'], 'navigation_observation_unavailable')

    def test_inputs_are_not_mutated_and_no_new_target_is_selected(self):
        value = world()
        raw, map_value = frame(value), arena()
        saved = copy.deepcopy((raw, map_value))
        result = self.check(value, raw=raw, map_value=map_value)
        self.assertEqual((raw, map_value), saved)
        self.assertFalse(result['strategic_target_or_sector_changed'])
        self.assertNotIn('target_id', result)


if __name__ == '__main__':
    unittest.main()
