import unittest
from dataclasses import replace
from wows_autopilot.control_rollout import Controls,MotionState,ControlRolloutPlanner
from wows_autopilot.maneuver_fire_window import MainFireWindow,evaluate_main_window
from wows_autopilot.maneuver_continuity import ManeuverContinuity,MainShotEvidence


class ManeuverContinuityTests(unittest.TestCase):
    def setUp(self):
        self.window=MainFireWindow(7,'A',42,2,16,30,18,'synthetic readiness',True)
        self.session=ManeuverContinuity('battle',100,self.window)

    def test_replanning_does_not_extend_fire_or_recovery_deadline(self):
        first=self.session.observe('battle',1,100)
        later=self.session.observe('battle',2,106)
        self.assertEqual((first.earliest_s,first.latest_s,first.recovery_by_s),(2,16,30))
        self.assertEqual((later.earliest_s,later.latest_s,later.recovery_by_s),(0,10,24))
        self.assertEqual(self.session.describe()['recover_by'],130)

    def test_shot_confirmation_consumes_window_but_preserves_recovery_deadline(self):
        shot=MainShotEvidence('battle',1,110,7,42,'shot-1','synthetic main discharge event')
        request=self.session.observe('battle',1,110,shot=shot)
        self.assertFalse(request.seek_fire);self.assertEqual(request.recovery_by_s,20)
        request=self.session.observe('battle',2,111)
        self.assertFalse(request.seek_fire);self.assertEqual(request.recovery_by_s,19)

    def test_expiry_and_cancel_switch_to_recovery_without_new_shot_window(self):
        self.assertFalse(self.session.observe('battle',1,116).seek_fire)
        self.assertIsNone(self.session.observe('battle',2,130))
        other=ManeuverContinuity('battle',100,self.window)
        self.assertFalse(other.observe('battle',1,105,cancel_attack=True).seek_fire)

    def test_wrong_shot_identity_and_duplicate_frame_rejected(self):
        shot=MainShotEvidence('battle',1,110,8,42,'shot-1','synthetic')
        with self.assertRaises(ValueError):self.session.observe('battle',1,110,shot=shot)
        with self.assertRaises(ValueError):self.session.observe('battle',1,110)

    def test_context_change_invalidates_old_controls(self):
        with self.assertRaises(ValueError):self.session.observe('new-battle',1,100)
        self.assertIsNone(self.session.remaining(101))

    def test_continuation_slices_elapsed_program_instead_of_restarting(self):
        self.session.observe('battle',1,100)
        decision={'state':'candidate_selected','engagement':{'main_fire_window':{'window_id':'A','target_id':7,'ammo_id':42,
                  'seek_fire':True,'relative_deadlines':{'recovery_by_s':30}}},
                  'program':[{'controls':{'telegraph':2,'rudder':-1},'seconds':8},
                             {'controls':{'telegraph':2,'rudder':1},'seconds':12},
                             {'controls':{'telegraph':2,'rudder':0},'seconds':10}]}
        self.session.remember(decision,100)
        self.assertEqual(self.session.remaining(109),[(Controls(2,1),11),(Controls(2,0),10)])
        self.session.observe('battle',2,101)
        with self.assertRaises(ValueError):self.session.remember(decision,101)

    def test_continuation_is_evaluated_as_candidate_not_blindly_executed(self):
        planner=ControlRolloutPlanner();s=MotionState(0,0,0,0,0,0)
        decision=planner.decide(s,Controls(0,0),(0,10),blocked=lambda x,n:n>.05,
                                continuation_program=[(Controls(4,0),30)])
        self.assertEqual(decision['candidate_count'],61)
        self.assertEqual(decision['risks']['terrain_or_ship'],0)
        self.assertFalse(decision['execute'])

    def test_recovery_can_be_evaluated_after_attack_target_is_lost(self):
        request=self.session.observe('battle',1,110,cancel_attack=True)
        trajectory=[(i*.25,MotionState(0,0,0,0,0,0)) for i in range(1,121)]
        result=evaluate_main_window(trajectory,[],None,request)
        self.assertTrue(result['recovery_confirmed_in_model']);self.assertFalse(result['conditional_window_supported'])

    def test_unknown_enemy_motion_does_not_hide_own_rudder_recovery(self):
        request=self.session.observe('battle',1,110,cancel_attack=True)
        trajectory=[(i*.25,MotionState(0,0,0,0,0,0)) for i in range(1,121)]
        contacts=[{'id':7,'kind':'Battleship','x':0,'north':10,'vx':None,'vn':None,'velocity_known':False}]
        result=evaluate_main_window(trajectory,contacts,None,request)
        self.assertTrue(result['steering_settled_in_model'])
        self.assertTrue(result['recovery_motion_uncertain'])
        self.assertFalse(result['recovery_confirmed_in_model'])

    def test_recovery_priority_never_trades_away_tracked_broadside(self):
        request=replace(self.window,earliest_s=0,latest_s=0,recovery_by_s=2,seek_fire=False)
        contacts=[{'id':7,'kind':'Battleship','x':8,'north':0,'vx':0,'vn':0,'currently_visible':True}]
        decision=ControlRolloutPlanner().decide(MotionState(0,0,0,15,0,0),Controls(2,0),(0,10),contacts,
            control_domain=(Controls(2,0),Controls(2,2)),main_window=request)
        self.assertEqual(decision['control']['rudder'],2)
        self.assertTrue(decision['risks']['recovery_deadline_missed_in_model'])

    def test_uncertain_broadside_is_retained_while_own_rotation_recovers(self):
        request=replace(self.window,earliest_s=0,latest_s=0,recovery_by_s=2,seek_fire=False)
        contacts=[{'id':7,'kind':'Battleship','x':0,'north':10,'vx':0,'vn':0,'currently_visible':False,
                   'velocity_known':False,'position_uncertainty_km':8,'max_assumed_speed_km_s':.01}]
        decision=ControlRolloutPlanner().decide(MotionState(0,0,0,15,0,0),Controls(2,0),(0,10),contacts,
            control_domain=(Controls(2,0),Controls(2,2)),main_window=request)
        self.assertEqual(decision['control']['rudder'],0)
        self.assertFalse(decision['risks']['recovery_deadline_missed_in_model'])
        self.assertGreater(decision['risks']['unobserved_region_broadside'],0)
        self.assertFalse(decision['engagement']['main_fire_window']['recovery_confirmed_in_model'])

    def test_collision_and_observed_torpedoes_take_priority_over_settling(self):
        request=replace(self.window,earliest_s=0,latest_s=0,recovery_by_s=2,seek_fire=False)
        initial=MotionState(0,0,0,15,0,0);domain=(Controls(2,0),Controls(2,2))
        for hazards,key in (({'blocked':lambda x,n:n>.5 and abs(x)<.02},'terrain_or_ship'),
                            ({'torpedoes':[{'x':0,'north':3,'vx':0,'vn':-.1,'velocity_known':True,'uncertainty_km':.05}]},'torpedo')):
            decision=ControlRolloutPlanner().decide(initial,Controls(2,0),(0,10),control_domain=domain,
                                                    main_window=request,audit_candidates=True,**hazards)
            score_index=0 if key=='terrain_or_ship' else 1
            settling=[c['score'][score_index] for c in decision['candidate_audit'] if c['steering_settled_in_model']]
            self.assertTrue(settling)
            self.assertLess(decision['risks'][key],min(settling))
            self.assertTrue(decision['risks']['recovery_deadline_missed_in_model'])
