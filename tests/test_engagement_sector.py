import unittest
from dataclasses import replace
from wows_autopilot.engagement_sector import AttackSector,choose_sector_target,choose_lane,ConcealedReposition
from wows_autopilot.control_rollout import MotionState
from tools.rehearse_tactics import load,contact


class EngagementSectorTests(unittest.TestCase):
    def setUp(self):
        self.sector=AttackSector('east',50,30,1)
        self.a=dict(id='a',world_bearing=40,priority=1,traverse_s=0,visible=True,path_clear=True,all_required_mounts_can_bear=True)
        self.b=dict(self.a,id='b',world_bearing=-40,priority=100,traverse_s=46.75)

    def test_high_value_enemy_does_not_pull_turrets_across_ship(self):
        self.assertEqual(choose_sector_target(self.sector,0,[self.a,self.b])['target_id'],'a')

    def test_same_side_targets_can_switch_during_reload(self):
        b=dict(self.b,world_bearing=60,traverse_s=3.25)
        result=choose_sector_target(self.sector,0,[self.a,b],reload_remaining_s=20)
        self.assertEqual(result['target_id'],'b');self.assertEqual(result['additional_traverse_wait_s'],0)
        self.assertFalse(result['hull_turn_to_follow_target'])

    def test_unusable_full_salvo_does_not_force_cross_side_hull_exposure(self):
        result=choose_sector_target(self.sector,0,[dict(self.a,all_required_mounts_can_bear=False),self.b])
        self.assertEqual(result['target_id'],'a');self.assertEqual(result['reason'],'same_sector_partial_battery')

    def test_emergency_override_must_be_reachable_before_deadline(self):
        b=dict(self.b,imminent_threat=True,response_deadline_s=3)
        self.assertEqual(choose_sector_target(self.sector,0,[self.a,b])['target_id'],'a')
        b['traverse_s']=2
        self.assertEqual(choose_sector_target(self.sector,0,[self.a,b])['reason'],'emergency_override')

    def test_sector_world_wrapping_does_not_change_committed_side(self):
        sector=AttackSector('north',350,25,1)
        self.assertTrue(sector.includes(5,330))
        self.assertFalse(sector.includes(335,350))

    def test_unknown_traverse_and_unspotted_targets_are_not_fire_opportunities(self):
        self.assertIsNone(choose_sector_target(self.sector,0,[dict(self.a,traverse_s=None)])['target_id'])
        self.assertIsNone(choose_sector_target(self.sector,0,[dict(self.a,visible=False)])['target_id'])

    def test_lane_check_includes_threats_outside_attack_sector_and_map_bounds(self):
        _,_,envelope=load();state=MotionState(0,0,0,20,0,0)
        candidate=dict(id='lane',trace=[(0,state,'hold'),(1,replace(state,x=1),'hold')],sector=self.sector,
                       navigation_clear=True,escape_available=True)
        result=choose_lane([candidate],[contact('out-of-sector',-90,14)],envelope,map_bounds=(-18,18,-18,18))
        self.assertIsNone(result['selected_lane'])
        self.assertIn('threat_angle_exposure',result['candidates'][0]['rejected_by'])
        result=choose_lane([candidate],[],envelope,map_bounds=(-.5,.5,-.5,.5))
        self.assertIsNone(result['selected_lane'])
        self.assertIn('map_boundary',result['candidates'][0]['rejected_by'])

    def test_no_escape_or_different_start_pose_cannot_prove_route_choice(self):
        _,_,envelope=load();state=MotionState(0,0,0,20,0,0)
        c=dict(id='lane',trace=[(0,state,'hold'),(1,state,'hold')],sector=self.sector,navigation_clear=True,escape_available=None)
        self.assertIsNone(choose_lane([c],[],envelope,map_bounds=(-18,18,-18,18))['selected_lane'])
        with self.assertRaisesRegex(ValueError,'same own state'):
            choose_lane([c,dict(c,trace=[(0,replace(state,heading_deg=180),'hold')])],[],envelope,map_bounds=(-18,18,-18,18))

    def test_expired_or_unknown_detection_never_admits_hidden_turn(self):
        machine=ConcealedReposition('east');machine.request()
        for t,detected,age in [(0,False,.1),(20,False,2),(21,None,.1),(23,True,.1)]:
            r=machine.observe(t,detected=detected,observation_age_s=age,turn_forecast_clear=True,incoming_clear=True,escape_valid=True)
            self.assertFalse(r['large_turn_admitted']);self.assertTrue(r['cease_main_fire'])

    def test_respot_or_shooting_during_turn_revokes_hidden_maneuver(self):
        for failure in ({'detected':True},{'main_fired':True}):
            machine=ConcealedReposition('east');machine.request()
            base=dict(detected=False,observation_age_s=.1,turn_forecast_clear=True,incoming_clear=True,escape_valid=True)
            machine.observe(0,**base)
            self.assertTrue(machine.observe(2,**base)['large_turn_admitted'])
            result=machine.observe(3,**dict(base,**failure))
            self.assertEqual(result['phase'],'abort_turn');self.assertTrue(result['cease_main_fire'])

    def test_sector_changes_only_after_turn_and_pretrain_precedes_engagement(self):
        machine=ConcealedReposition('old');machine.request()
        base=dict(detected=False,observation_age_s=.1,turn_forecast_clear=True,incoming_clear=True,escape_valid=True)
        machine.observe(0,**base);machine.observe(2,**base)
        r=machine.observe(74,**base,turn_complete=True,next_sector='new')
        self.assertEqual(r['phase'],'pretrain');self.assertEqual(r['sector_id'],'new')
        self.assertTrue(r['cease_main_fire'])
        r=machine.observe(78,**base,turrets_ready=True)
        self.assertEqual(r['phase'],'engage');self.assertFalse(r['cease_main_fire'])


if __name__=='__main__':unittest.main()
