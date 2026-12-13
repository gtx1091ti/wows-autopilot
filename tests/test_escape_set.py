"""WP5 braking-window gear and WP8 escape set (run with the stage package first on sys.path)."""
import json,sys,unittest
from pathlib import Path
from types import SimpleNamespace
STAGE=Path(__file__).resolve().parents[1];ROOT=STAGE
sys.path.insert(0,str(STAGE))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot import escape_set
from wows_autopilot.path_following import MetricRoute,RouteHelmController
import numpy as np


def model():
    c=json.loads((ROOT/'output/controlled-motion-candidate-v8.json').read_text(encoding='utf8'))
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),c)
    return HeadingCaptureController(p,kinematics=c['parameters'])


def cruising(m,gear,heading=0.):
    s=MotionState(0.,0.,heading,0.,0.,0.,0.)
    for _ in range(400):s=m.advance(s,Controls(gear,0),.5)
    return s


class Bound:
    maximum_speed_knots=32.
    def __call__(self,state,brake_gear):
        if brake_gear!=0:return None
        v=abs(state.speed_knots)
        return .02 if v<=18 else .055 if v<=32 else None


class EscapeSetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.m=model()

    def test_turn_only_at_speed_stop_only_at_low_speed(self):
        kinds={k for k,_ in escape_set.maneuvers(4,30.)}
        self.assertEqual(kinds,{'turn'})
        gears={c.telegraph for _,c in escape_set.maneuvers(4,30.)}
        self.assertEqual(gears,{4,2})
        self.assertIn('stop',{k for k,_ in escape_set.maneuvers(1,8.)})

    def test_open_water_has_a_complete_turn_escape(self):
        s=cruising(self.m,3)
        best,options=escape_set.check_escape(self.m,s,Controls(3,0),lambda t,x:1.)
        self.assertIsNotNone(best);self.assertEqual(best['kind'],'turn')
        self.assertTrue(all(o['complete'] for o in options if o['kind']=='turn'))
        self.assertLessEqual(best['duration_s'],escape_set.ESCAPE_HORIZON_S)

    def test_walls_on_both_sides_leave_no_escape(self):
        s=cruising(self.m,3)
        best,options=escape_set.check_escape(self.m,s,Controls(3,0),lambda t,x:.3-abs(x.x))
        self.assertIsNone(best)
        self.assertIsNotNone(escape_set.least_bad_escape(options))

    def test_uncovered_uncertainty_is_not_an_escape(self):
        s=cruising(self.m,3)
        best,_=escape_set.check_escape(self.m,s,Controls(3,0),lambda t,x:-float('inf'))
        self.assertIsNone(best)


class BrakingWindowTests(unittest.TestCase):
    def test_gear_three_window_is_too_narrow_gear_two_fits(self):
        m=model();route=MetricRoute(np.array([[0.,0.],[0.,10.]]))
        r=RouteHelmController(route,m,gear=4,stopping_error_bound=Bound(),escape_schedule=False)
        self.assertEqual(r.window_gear_limit(),2)

    def test_overshoot_stops_instead_of_cruising(self):
        m=model();route=MetricRoute(np.array([[0.,0.],[0.,3.]]))
        r=RouteHelmController(route,m,gear=3,stopping_error_bound=Bound(),escape_schedule=False)
        from dataclasses import replace
        s=replace(cruising(m,2),x=0.,north=3.4,heading_deg=0.)
        r.progress=route.total
        d=r.decide(s,Controls(2,0),now=0.)
        self.assertTrue(r.stopping);self.assertIsNotNone(r.overshoot)
        self.assertEqual(r.brake_trigger.get('overshoot'),True)


class EmergencyRouteTests(unittest.TestCase):
    def test_no_feasible_path_and_no_clear_escape_keeps_the_stop_verdict(self):
        # Land everywhere ahead within 150 m and a 60 m wall on both sides: no gear has a path and
        # no complete escape keeps clearance, so the controller must not command a manoeuvre.
        m=model();route=MetricRoute(np.array([[0.,0.],[0.,10.]]))
        from dataclasses import replace
        boxed=lambda s:min(.3-abs(s.x),.6-s.north)
        r=RouteHelmController(route,m,gear=3,clearance=boxed)
        d=r.decide(replace(cruising(m,3),x=0.,north=0.),Controls(3,0),now=0.)
        self.assertTrue(d['no_feasible_trajectory']);self.assertEqual(d['desired'],Controls(0,0))
        self.assertFalse(d.get('escape_emergency',False))

    def test_emergency_escape_only_commands_a_clear_complete_turn(self):
        from dataclasses import replace
        m=model();route=MetricRoute(np.array([[0.,0.],[0.,10.]]));s=replace(cruising(m,3),x=0.,north=0.)
        pier=lambda q:1. if abs(q.x)>.25 or q.north<1.0 else -1.
        e=RouteHelmController(route,m,gear=3,clearance=pier)._emergency_escape(s,Controls(3,0),None,3)
        self.assertIsNotNone(e);self.assertTrue(e['escape_option']['feasible']);self.assertEqual(abs(e['desired'].rudder),2)
        boxed=lambda q:min(.3-abs(q.x),.6-q.north)
        self.assertIsNone(RouteHelmController(route,m,gear=3,clearance=boxed)._emergency_escape(s,Controls(3,0),None,3))

if __name__=='__main__':unittest.main()
