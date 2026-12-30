"""Recenter commands during the 14_Atlantic and 52_Britain close passes."""
from dataclasses import replace
from math import pi
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from tests.test_knife_duty import boat, sea
from tests.test_navigation_validation import arena, ship, world, frame
from wows_autopilot.control_rollout import Controls
from wows_autopilot.helm_release import recover_release
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.ship_identity import (KLEBER, KLEBER_FAMILY, MARCEAU, NAPOLI, SCHLIEFFEN,
                                          LATOUCHE_TREVILLE)
from wows_autopilot.surface_course import collision_course


class ReleaseCases(TestCase):
    def check(self, *, ally=False, near=False, actual=KLEBER, blocked=False, key='e',
              paired=False, goal=0, see_new=True):
        model,_,pose=boat(actual)
        # Synthetic 52_Britain frame 167 with default equipment. Put the
        # crossing 10% closer so all unmodified DD hulls see it inside 16 s.
        pose=replace(pose,heading_deg=156.2733,speed_knots=50.8706,
                     rudder_fraction=-.206,yaw_rate_deg_s=1.2656,
                     engine_power=5.9003,course_slip_deg=-1.0838)
        me=replace(ship(heading=pose.heading_deg),parameter_id=actual)
        dx,dn=(2.8105*.9,-3.5679*.9) if not near else (.84,-1.1)
        other=replace(ship(2,own=False,team=1 if ally else 2,xy=(.5+dx/40.,.5-dn/40.),
                           velocity=(-.0018*42/40,-.0025*42/40),heading=323.2617),parameter_id=KLEBER)
        w=replace(world(me,others=(other,),width=40,height=40,gear=4,rudder=-1,
                        speed=pose.speed_knots),rudder_radians=pose.rudder_fraction*pi/6.)
        binding=NS(field=sea().field,source='field',last_seq=w.sequence,occupied=None,field_id='test')
        if blocked:binding.field.field.fill(-.1)
        group={'steps':[key],'issue':[key]}
        if paired:group['steps']=['s',key]
        args=(w,frame(w),pose,Controls(4,goal),model.parameters,arena(40,40),[],100.066)
        kwargs=dict(dynamics=model,terrain_binding=binding,parallel_helm=group)
        if see_new:return validate_navigation(*args,**kwargs)
        with patch('wows_autopilot.navigation_validation.recover_release'):
            return validate_navigation(*args,**kwargs)

    def test_recenter_with_distant_crossing_checks_late_and_early_arrivals(self):
        for hull in KLEBER_FAMILY:
            with self.subTest(hull=hull):
                before=self.check(actual=hull,see_new=False)
                after=self.check(actual=hull)
                self.assertFalse(before['allowed'])
                self.assertTrue(after['allowed'],after.get('hazards'))
                self.assertEqual(after['authorized_axis_keys'],['e'])
                review=after['ship_continuation']
                self.assertGreater(review['first_warning_s'],review['required_response_s'])
                self.assertTrue(review['recheck_before_next_input'])
                self.assertEqual(len(after['trajectories']),6)
                for b in after['trajectories']:
                    self.assertEqual(b['points'][-1]['seconds'],16.)
                    self.assertEqual(len(b['points']),65)
                    self.assertFalse(b['hazards'])

    def test_no_recovery_for_friends_bad_shore_or_unconfirmed_other_axis(self):
        for key in ('ally','blocked','paired','near'):
            with self.subTest(scenario=key):
                z=self.check(**{key:True})
                self.assertNotIn('ship_continuation',z)
                self.assertEqual(z['allowed'],self.check(see_new=False,**{key:True})['allowed'])

    def test_all_hulls_retain_original_position_and_velocity_semantics(self):
        for pid in (*KLEBER_FAMILY,MARCEAU,NAPOLI,LATOUCHE_TREVILLE,SCHLIEFFEN):
            s=replace(ship(2,own=False,team=2,velocity=None),parameter_id=pid,
                      reacquired_course_km_s=(.04,-.05),reacquired_uncertainty_km=.032)
            self.assertEqual(collision_course(s,40.,40.),((.04,-.05),.032))
            self.assertIsNone(s.map_velocity_xy)
            self.assertEqual(collision_course(replace(s,map_velocity_xy=(0.,0.)),40.,40.),((0.,0.),0.))

    def test_direct_threat_invalidates_a_future_exit(self):
        for reason in ('observed_torpedo_path','public_obstacle','map_boundary',
                       'visible_ship_path','navigation_observation_unavailable'):
            proof=dict(proposed_key='q',hazards=[dict(kind=reason,team_relation='enemy',
                       velocity_known=True,first_seconds=2.,trajectory='parallel_together')])
            model,_,own=boat(KLEBER)
            recover_release(proof,current=Controls(4,1),desired=Controls(4,0),
                         group=dict(issue=['q'],steps=['q']),model=model,start=own,binding=None,
                         contacts=[],tracks=[],scan=None,horizon=16.,ship_gap=.061,torpedo_gap=0.,
                         hold_minimum={},hold_torpedo_worst=None)
            self.assertTrue(proof['hazards'])
            self.assertNotIn('ship_continuation',proof)
