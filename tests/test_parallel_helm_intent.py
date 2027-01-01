"""A rejected throttle must not contaminate a safe helm retry (19_OC_PREY 318-326)."""
from dataclasses import replace
from unittest import TestCase

from tests.test_navigation_validation import arena, frame, ship, world
from wows_autopilot.control_rollout import Controls, MotionParameters, MotionState
from wows_autopilot.navigation_validation import validate_navigation


class IndependentAxisTests(TestCase):
    def test_gap_recheck_requires_current_identity_and_verified_straight_torpedo(self):
        from wows_autopilot.navigation_validation import steering_context
        state = world()
        packet = frame(state)
        raw = dict(ownerTeamId=2, uiId=5, shotId=8, position=dict(x=25,z=-9), type='normal')
        track = dict(id=[5,8], x=18.75, north=17.73, vx=.12, vn=.03, type='normal',
                     uncertainty_km=.05, observations=2, velocity_known=True)
        def check(frame_value, tracks):
            return steering_context(state, frame_value, MotionState(18, 18, 0, 0, 0, 0, 0),
                                    MotionParameters(), arena(), tracks, 100.)
        packet['visible_torpedoes'] = [raw]
        self.assertTrue(check(packet, [track])['tracks'][0]['linear'])
        self.assertFalse(check(packet, [])['torpedo_snapshot_complete'])
        for change in [dict(type='guided'), dict(observations=1), dict(type=None)]:
            self.assertNotIn('linear', check(packet, [dict(track, **change)])['tracks'][0])
        self.assertFalse(check(packet, [dict(track, velocity_known=False)])['torpedo_snapshot_complete'])
        self.assertFalse(check(packet, [dict(track, x=19)])['torpedo_snapshot_complete'])
        self.assertTrue(check(dict(packet, visible_torpedoes=[]), [])['torpedo_snapshot_complete'])
        packet.pop('visible_torpedoes')
        self.assertFalse(check(packet, [])['torpedo_snapshot_complete'])

    def verify(self, issue, steps, desired, hull=3539908432):
        me = replace(ship(), parameter_id=hull)
        w = world(me, speed=14, gear=1, rudder=-1)
        sample = frame(w)
        sample['probe_sampling'] = {'cruise_transition_enabled': True}
        return validate_navigation(w, sample, MotionState(18, 18, 0, 14, -.5, 0, .4),
                                   desired, MotionParameters(), arena(), (), 100.,
                                   parallel_helm={'issue': issue, 'steps': steps})

    def test_single_rudder_retry_matches_the_same_helm_with_constant_engine(self):
        for ship_id in (3539908432,4074714928,4074649424,3445503824):
            with self.subTest(ship=ship_id):
                joint = self.verify(['w','e'], ['w','e'], Controls(3,2), ship_id)
                self.assertIn('parallel_only_w', [q['mode'] for q in joint['trajectories']])
                step = self.verify(['e'], ['e'], Controls(3,2), ship_id)
                same = self.verify(['e'], ['e'], Controls(1,2), ship_id)
                self.assertEqual(step['desired_controls'], {'telegraph':3, 'rudder':2})
                self.assertEqual(step['proposed_key'], 'e')
                self.assertEqual(step['post_pulse_controls'], {'telegraph':1, 'rudder':0})
                self.assertEqual(step['authorized_axis_keys'], ['e'])
                self.assertEqual(step['trajectories'], same['trajectories'])

    def test_single_engine_retry_cannot_borrow_a_later_helm_input(self):
        go = self.verify(['w'], ['w'], Controls(3,2))
        direct = self.verify(['w'], ['w'], Controls(3,-1))
        self.assertEqual(go['reachable_controls'], {'telegraph':3,'rudder':-1})
        self.assertEqual(go['trajectories'], direct['trajectories'])

    def test_unconfirmed_command_and_wrong_direction(self):
        pending = self.verify(['e'], ['w','e'], Controls(3,2))
        self.assertIn('parallel_only_w', [q['mode'] for q in pending['trajectories']])
        self.assertEqual(pending['authorized_axis_keys'], ['e'])
        self.assertFalse(self.verify(['q'], ['q'], Controls(3,2))['allowed'])
        self.assertFalse(self.verify(['e','e'], ['e'], Controls(3,2))['allowed'])
