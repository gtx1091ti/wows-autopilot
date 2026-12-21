"""Verify the two-rack assumptions without enabling a new weapon profile."""
from dataclasses import replace
from math import inf
from unittest import TestCase

from experiments.destroyers.approach_review import approach, compare
from experiments.destroyers.convergence import axis_yaw, rack_yaw, observed_axis
from experiments.destroyers.crossing import MEASURED, crossing_wave
from experiments.destroyers.helm_response import HelmResponse
from experiments.destroyers.impact_bounds import tangent
from experiments.destroyers.entry_screen import Entry, intersection, select, evaluate, programs
from experiments.destroyers.knife_assay import (assumed_timing, check_edges, encounter,
    feasible_pair, BUDGET, CONTACTS, FOCUS)
from experiments.destroyers.motion import XY, difference, unit
from experiments.destroyers.observations import Observation
from experiments.destroyers.scenarios import KLEBER, MARCEAU, KIT, platform, open_sea
from experiments.destroyers.strike import starboard
from wows_autopilot.control_rollout import Controls


def example():
    ship,m,state=platform(KLEBER,KIT,True,False,True)
    visible=platform(KLEBER,KIT,True,True,True)[1]
    own=replace(state,speed_knots=56.04,heading_deg=356.)
    return Observation(0.,own,Controls(4,0),True,55.,HelmResponse(m),visible,ship,'synthetic')


class Convergence(TestCase):
    def test_project_and_intersect_in_both_frames(self):
        mounts=starboard(example().ship)
        for heading in (0.,14.,130.,310.,359.9):
            for relative in (23.,60.,90.,146.):
                for distance in (*FOCUS,1.1769):
                    rays=[]
                    a=heading+relative
                    for m in mounts:
                        loc=m.offset.rotated(heading)
                        y=rack_yaw(loc,a,distance)
                        self.assertAlmostEqual(a,axis_yaw(loc,y,distance),places=10)
                        rays.append((loc,y))
                    yaw,radius=observed_axis(*rays)
                    self.assertAlmostEqual(difference(yaw,a),0.,places=10)
                    self.assertAlmostEqual(distance,radius,places=10)
        self.assertIsNone(observed_axis((XY(0.,0.),90.),(XY(1.,0.),90.)))
        self.assertIsNone(observed_axis((XY(0.,0.),180.),(XY(1.,1.),270.)))
        with self.assertRaises(ValueError):
            axis_yaw(XY(1.,0.),45.,.01)
        self.assertEqual(rack_yaw(XY(.01,.02),60.,inf),60.)


class ConditionalPass(TestCase):
    def test_same_hull_is_not_measured_ammunition(self):
        trial=example()
        ship=trial.ship
        before=MEASURED.copy()
        timing=assumed_timing(ship.tubes)
        base=MEASURED[platform(MARCEAU)[0].tubes.ammo_id]
        self.assertEqual(ship.tubes.speed_kn,75.)
        self.assertEqual(assumed_timing(platform(MARCEAU)[0].tubes),base)
        self.assertGreater(timing.residual_s,base.residual_s)
        for i,delay in enumerate(base.effective_delays):
            ref=base.pivot_s+i*.2
            for assumed in (delay,ref+(delay-ref)*.8):
                self.assertLessEqual(abs(assumed-timing.effective_delays[i])+base.residual_s,
                                     timing.residual_s+1.e-12)
        path=trial.predictions(2.1)
        target=encounter(trial.motion,CONTACTS[0],True,.70)
        self.assertIsNotNone(feasible_pair(ship,path,target,timing))
        self.assertEqual(MEASURED,before)
        self.assertNotIn(ship.tubes.ammo_id,MEASURED)
        self.assertIsNone(crossing_wave(ship,starboard(ship),path,target,open_sea(),0.,BUDGET))
        with self.assertRaises(ValueError):
            assumed_timing(ship.tubes,-.01)

    def test_coverage_and_both_traverse_limits(self):
        obs=example()
        path=obs.predictions(2.1)
        ship=obs.ship
        timing=assumed_timing(ship.tubes)
        for kind,opposite,ahead in ((CONTACTS[0],True,.8),(CONTACTS[1],False,-.1),
                                    (CONTACTS[2],False,-.32)):
            target=encounter(obs.motion,kind,opposite,ahead)
            self.assertIsNone(feasible_pair(ship,path,target,timing,gaps=(.10,.17,.22)))
            pair=feasible_pair(ship,path,target,timing)
            self.assertIsNotNone(pair)
            self.assertLess(pair.rack_rate,min(m.dps for m in starboard(ship)))
            for sign in (-1,1):
                shot=replace(pair,a=pair.a+sign*.99*pair.reserve,b=pair.b-sign*.99*pair.reserve)
                ok,n=check_edges(ship,path,target,shot,timing)
                self.assertTrue(ok)
                self.assertEqual(n,384)
                for rack in starboard(ship):
                    for f1 in FOCUS:
                        for f2 in FOCUS:
                            h1=path.at(timing.pivot_s).heading_deg
                            h2=path.at(timing.pivot_s+pair.gap).heading_deg
                            y1=rack_yaw(rack.offset,difference(shot.a,h1),f1)
                            y2=rack_yaw(rack.offset,difference(shot.b,h2),f2)
                            self.assertLessEqual(rack.traverse(y1,y2)+2*BUDGET.yaw_error,
                                                 rack.dps*(pair.gap-BUDGET.time_error)+1.e-6)

    def test_curved_interior_and_outrunning_target(self):
        obs=example()
        path=obs.predictions(2.1)
        timing=assumed_timing(obs.ship.tubes)
        contact=encounter(obs.motion,CONTACTS[0],True,.8)
        curve=replace(contact,body=replace(contact.body,turn_dps=.45))
        ref,expanded=tangent(curve,path,0.,obs.ship.tubes,timing,BUDGET)
        self.assertGreater(expanded.lateral_error_km,timing.lateral_error_km)
        self.assertEqual(ref.body.turn_dps,0.)
        choice=feasible_pair(obs.ship,path,curve,timing)
        self.assertIsNotNone(choice)
        self.assertTrue(check_edges(obs.ship,path,curve,choice,timing)[0])
        far=replace(curve,body=replace(curve.body,point=XY(3.,0.)))
        fast=replace(curve,body=replace(curve.body,velocity=unit(40.)*.25))
        for invalid in (fast,far):
            self.assertIsNone(feasible_pair(obs.ship,path,invalid,timing))

    def test_screen_requires_a_joint_time_and_safe_exit(self):
        def sample(*w):
            return dict(status='scanned',windows=w)
        a=sample((.25,.6),(1.,1.20))
        b=sample((.50,1.05))
        self.assertEqual(intersection([a,b]),((.5,.6),(1.,1.05)))
        self.assertFalse(intersection([a,b,dict(status='unsafe_exit')]))
        self.assertFalse(intersection([a,sample((.65,.85))]))
        veto=Entry(1.,2.,(),None,'unsafe_exit')
        direct=Entry(1.,0.,((1.,1.4),),405.,None)
        turn=Entry(1.,2.8,((.6,1.),),383.,None)
        self.assertIsNone(select([veto]))
        self.assertEqual(select([veto,turn,direct]),direct)
        self.assertEqual(select([direct,replace(turn,windows=((.5,1.),))]).hold_s,2.8)

    def test_early_turn_survives_power_and_return_variants(self):
        obs=example()
        self.assertEqual(len(programs(obs)),9)
        order=evaluate(obs,CONTACTS[2],2.8)
        self.assertGreater(order.longest[1]-order.longest[0],.25)
        self.assertIsNone(evaluate(obs,CONTACTS[2],2.8,extra_s=.08).longest)
        self.assertIsNone(evaluate(obs,CONTACTS[2],0.).longest)

    def test_entry_angle_before_closing(self):
        obs=example()
        straight=approach(obs)
        early=approach(obs,hold=2.8)
        late=approach(obs,start=3.,hold=2.8)
        self.assertEqual(straight.at(0.),early.at(0.))
        self.assertEqual(late.at(0.),early.at(0.))
        self.assertAlmostEqual(early.models[0].parameters.propulsion.max_forward,55.)
        self.assertEqual({c.telegraph for c in early.settings},{4})
        self.assertGreater(compare(obs.ship,straight,CONTACTS[0])['pairs'],
                           compare(obs.ship,early,CONTACTS[0])['pairs'])
        for path in (straight,late):
            self.assertEqual(compare(obs.ship,path,CONTACTS[2])['pairs'],0)
        optimal=compare(obs.ship,early,CONTACTS[2])
        self.assertGreater(optimal['pairs'],20)
        self.assertGreater(optimal['best']['last_lead_m'],0.)
        self.assertGreater(optimal['best']['speed_kn'],50.)
        self.assertLess(abs(optimal['best']['yaw_dps']),2.5)
        self.assertEqual(compare(obs.ship,early,CONTACTS[2],error_s=.08)['pairs'],0)
        self.assertEqual(compare(obs.ship,early,CONTACTS[2],course_change=10.)['pairs'],0)
        self.assertEqual(compare(obs.ship,early,CONTACTS[2],beam=.25)['status'],'unsafe_exit')
        self.assertGreater(compare(obs.ship,early,CONTACTS[2],turn=-.5)['pairs'],0)
        self.assertEqual(compare(obs.ship,early,CONTACTS[2],turn=.5)['pairs'],0)
        self.assertGreater(compare(obs.ship,early,CONTACTS[1])['pairs'],
                           compare(obs.ship,straight,CONTACTS[1])['pairs'])
