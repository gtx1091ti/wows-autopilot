import unittest
from dataclasses import replace
from math import sin,cos,radians
from wows_autopilot.control_rollout import MotionState,MotionParameters,Controls,ControlRolloutPlanner
from wows_autopilot.maneuver_fire_window import MainFireWindow,evaluate_main_window


class Envelope:
    def at(self,bearing):
        angle=abs((bearing+180)%360-180)
        return {'main':1. if 34<=angle<=146 else .5,'secondary':.75}


class ManeuverFireWindowTests(unittest.TestCase):
    def setUp(self):
        self.contacts=[{'id':'B','kind':'Battleship','x':10*sin(radians(25)),
                        'north':10*cos(radians(25)),'vx':0,'vn':0}]
        self.window=MainFireWindow('B','window-A',42,2,8,20,18,'synthetic reload-ready fixture',True)
        self.trajectory=[(i*.25,MotionState(0,0,350 if 2<=i*.25<=8 else 0,0,0,0)) for i in range(1,121)]

    def evaluate(self,**kwargs):
        return evaluate_main_window(self.trajectory,self.contacts,Envelope(),kwargs.pop('window',self.window),**kwargs)

    def test_open_access_and_recovery_both_required(self):
        result=self.evaluate(path_clear=lambda *args:True)
        self.assertTrue(result['conditional_window_supported']);self.assertEqual(result['access_interval'],(2.,3.))
        self.assertFalse(result['weapon_release_authorized'])
        self.trajectory=[(t,replace(s,heading_deg=350)) for t,s in self.trajectory]
        self.assertIn('recovery_not_demonstrated',self.evaluate(path_clear=lambda *args:True)['missing'])

    def test_returning_angle_without_settling_rudder_is_not_recovery(self):
        self.trajectory=[(t,replace(s,yaw_rate_deg_s=1) if t>=20 else s) for t,s in self.trajectory]
        self.assertFalse(self.evaluate(path_clear=lambda *args:True)['conditional_window_supported'])

    def test_short_horizon_and_unknown_readiness_do_not_earn_fire_credit(self):
        self.assertIn('readiness_not_established',self.evaluate(window=replace(self.window,ready_at_window_start=None),path_clear=lambda *args:True)['missing'])
        self.trajectory=self.trajectory[:40]
        self.assertIn('recovery_horizon_not_covered',self.evaluate(path_clear=lambda *args:True)['missing'])

    def test_clearance_must_follow_candidate_path_and_time(self):
        seen=[]
        def clear(state,target,time):seen.append((state,target,time));return False
        result=self.evaluate(path_clear=clear)
        self.assertTrue(seen);self.assertIsNone(result['access_interval']);self.assertGreater(result['blocked_path_samples'],0)
        self.assertIn('trajectory_specific_line_of_fire_unknown',self.evaluate()['missing'])

    def test_recovery_checks_all_nearby_battleships(self):
        self.contacts.append({'id':'crossfire','kind':'Battleship','x':8,'north':0,'vx':0,'vn':0})
        result=self.evaluate(path_clear=lambda *args:True)
        self.assertIsNotNone(result['access_interval']);self.assertFalse(result['recovery_confirmed_in_model'])
        self.assertIn('crossfire',result['recovery_checks'][0]['violating_battleship_ids'])

    def test_main_target_independent_of_secondary_focus(self):
        self.contacts.insert(0,{'id':'D','kind':'Destroyer','x':0,'north':4,'vx':0,'vn':0})
        result=self.evaluate(path_clear=lambda *args:True)
        self.assertEqual(result['target_id'],'B');self.assertTrue(result['conditional_window_supported'])

    def test_unknown_motion_and_sparse_samples_cannot_prove_window(self):
        self.contacts[0]['velocity_known']=False
        self.assertIn('contact_motion_unknown',self.evaluate(path_clear=lambda *args:True)['missing'])
        self.contacts[0]['velocity_known']=True
        self.trajectory=self.trajectory[::4]
        self.assertIsNone(self.evaluate(path_clear=lambda *args:True)['access_interval'])

    def test_unknown_window_keeps_same_navigation_choice(self):
        planner=ControlRolloutPlanner(MotionParameters(),Envelope())
        state=MotionState(0,0,0,15,0,0);current=Controls(2,0)
        before=planner.decide(state,current,(0,10),self.contacts)
        after=planner.decide(state,current,(0,10),self.contacts,main_window=self.window)
        self.assertEqual(before['control'],after['control']);self.assertEqual(before['score'],after['score'])
        self.assertEqual(after['conditional_main_window_candidate_count'],0)
