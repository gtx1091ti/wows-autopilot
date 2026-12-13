"""WP10 pursuit planner (run with the stage package first on sys.path)."""
import json,sys,unittest
from dataclasses import replace
from math import sin,cos,radians,hypot
from pathlib import Path
STAGE=Path(__file__).resolve().parents[1];ROOT=STAGE
sys.path.insert(0,str(STAGE))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot import pursuit as pu
K=.0026854


def setUpModule():
    global M
    c=json.loads((ROOT/'output/controlled-motion-candidate-v8.json').read_text(encoding='utf8'))
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),c)
    M=HeadingCaptureController(p,kinematics=c['parameters'])


def cruising(gear,heading):
    s=MotionState(0.,0.,0.,0.,0.,0.,0.)
    for _ in range(400):s=M.advance(s,Controls(gear,0),.5)
    return replace(s,x=0.,north=0.,heading_deg=heading)


def target(bearing,distance,course,knots):
    return {'x':distance*sin(radians(bearing)),'north':distance*cos(radians(bearing)),
            'vx':knots*K*sin(radians(course)),'vn':knots*K*cos(radians(course))}


class PursuitTests(unittest.TestCase):
    def test_intercept_is_exact_for_a_stationary_target(self):
        t,h=pu.intercept(0.,0.,.1,target(90,10,0,0),2.)
        self.assertAlmostEqual(t,80.,places=3);self.assertAlmostEqual(h,90.,places=6)

    def test_intercept_leads_a_crossing_target(self):
        _,h=pu.intercept(0.,0.,34*K,target(0,25,90,20),19.8)
        self.assertGreater(h,0.);self.assertLess(h,90.)

    def test_unreachable_target_reports_none(self):
        self.assertEqual(pu.intercept(0.,0.,10*K,target(0,25,0,30),19.8),(None,None))

    def test_lead_pursuit_is_no_slower_than_pure_pursuit_and_never_stops(self):
        s=cruising(4,0.);tg=target(90,26,0,24);pl=pu.PursuitPlanner(M)
        lead=pu.run_pursuit(M,s,Controls(4,0),tg,19.8,pu.lead_policy(pl,tg,19.8))
        pure=pu.run_pursuit(M,s,Controls(4,0),tg,19.8,pu.pure_pursuit_policy(pl,tg,19.8))
        self.assertTrue(lead['arrived']);self.assertLessEqual(lead['time_s'],pure['time_s']+.5)
        self.assertEqual(lead['stops'],0)
        lb=pu.straight_line_lower_bound(s,tg,19.8,pl.speed_kms(4));self.assertGreaterEqual(lead['time_s'],lb)

    def test_capture_settles_without_hunting(self):
        # After the turn the rudder settles at centre and speed reaches the gear-4 plateau.
        s=cruising(4,0.);tg=target(120,40,120,10);pl=pu.PursuitPlanner(M)
        policy=pu.lead_policy(pl,tg,19.8);applied=Controls(4,0);t=0.;rudders=[]
        for _ in range(240):
            d=policy(s,applied,t);applied=pu._one_step(applied,d);s=M.advance(s,applied,.5);t+=.5
            if t>60:rudders.append(applied.rudder)
        self.assertLessEqual(sum(1 for a,b in zip(rudders,rudders[1:]) if a!=b),4)
        self.assertGreater(s.speed_knots,33.)

    def test_planner_reports_its_choice(self):
        s=cruising(3,0.);tg=target(150,28,90,20);d=pu.PursuitPlanner(M,gears=(3,4)).decide(s,Controls(3,0),tg,19.8)
        self.assertIn(d['choice']['rudder_magnitude'],(1,2));self.assertFalse(d['execute'])
        self.assertTrue(all(o['eta_s'] is None or o['eta_s']>0 for o in d['options']))


if __name__=='__main__':unittest.main()
