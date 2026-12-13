import unittest
from dataclasses import replace
from wows_autopilot.control_rollout import MotionState
from wows_autopilot.tactical_rehearsal import Turret,TurretBank,heading_corridor,assess_exposure,exposure,salvo_gate,switch_rehearsal,evaluate
from tools.rehearse_tactics import load,contact


class TacticalRehearsalTests(unittest.TestCase):
    def test_limited_rear_turret_cannot_teleport_across_forbidden_rotation(self):
        mount=Turret('rear',180.,(-147.,147.),(),6.,2)
        bank=TurretBank([mount],40.)
        self.assertEqual(bank.angles['rear'],-140.)
        status=bank.advance(-40.,1.)[0]
        self.assertEqual(bank.angles['rear'],-134.)
        self.assertFalse(status['aligned'])
        self.assertAlmostEqual(status['remaining_traverse_s'],274/6)

    def test_firing_dead_zone_is_not_invented_as_a_mechanical_rotation_stop(self):
        mount=Turret('full',180.,(0.,0.),((146.,-146.),),6.,2)
        bank=TurretBank([mount],40.)
        for _ in range(7):status=bank.advance(-40.,1.)[0]
        self.assertLess(bank.angles['full'],-140.)
        self.assertFalse(mount.can_bear(0.))

    def test_out_of_arc_turret_pretrains_to_edge_but_cannot_fire(self):
        mount=Turret('rear',180.,(-147.,147.),(),6.,2)
        bank=TurretBank([mount],25.)
        self.assertEqual(bank.angles['rear'],-147.)
        self.assertFalse(bank.status(25.)[0]['in_arc'])
        self.assertFalse(bank.status(25.)[0]['aligned'])

    def test_hull_rotation_consumes_turret_tracking_rate(self):
        mount=Turret('full',0.,(0.,0.),(),6.,2)
        bank=TurretBank([mount],0.)
        for n in range(1,11):status=bank.advance(-8*n,1.)[0]
        self.assertFalse(status['aligned'])

    def test_90_degree_crossfire_has_no_common_30_degree_axis(self):
        state=MotionState(0,0,45,20,0,0)
        self.assertEqual(heading_corridor(state,[contact('a',0,8),contact('b',90,8)],0),[])

    def test_front_and_rear_opponents_share_axis_but_not_armor_immunity(self):
        state=MotionState(0,0,0,20,0,0)
        headings=heading_corridor(state,[contact('a',0,8),contact('b',180,8)],0)
        self.assertIn(0,headings);self.assertIn(180,headings)
        self.assertNotIn(90,headings)

    def test_distant_battleship_is_not_dropped_at_old_12_km_cutoff(self):
        state=MotionState(0,0,0,20,0,0)
        report=assess_exposure(state,[contact('a',90,16)],0)
        self.assertEqual(report['violations'],['a'])

    def test_unknown_shell_path_keeps_enemy_in_threat_set(self):
        state=MotionState(0,0,0,20,0,0)
        enemy=contact('a',90,10,incoming_lane_clear_override=None)
        enemy['incoming_lane_clear']=None
        self.assertTrue(exposure(state,[enemy],0))
        enemy['incoming_lane_clear']=False
        self.assertFalse(exposure(state,[enemy],0))

    def test_one_observed_enemy_shot_does_not_prove_reload_gap(self):
        state=MotionState(0,0,0,20,0,0)
        enemy=contact('a',38,10,earliest_possible_impact_s=40.,incoming_shells_accounted=True)
        self.assertEqual(assess_exposure(state,[enemy],5)['violations'],['a'])
        enemy['all_main_mounts_timing_known']=True
        self.assertEqual(assess_exposure(state,[enemy],5)['violations'],[])
        self.assertEqual(assess_exposure(state,[enemy],39)['violations'],['a'])

    def test_known_reload_does_not_erase_in_flight_shells(self):
        state=MotionState(0,0,0,20,0,0)
        enemy=contact('a',38,10,earliest_possible_impact_s=40.,incoming_shells_accounted=True,
                      all_main_mounts_timing_known=True,incoming_impact_windows_s=[[8.,10.]])
        self.assertEqual(assess_exposure(state,[enemy],7)['violations'],['a'])

    def test_unspotted_bounded_region_constrains_heading(self):
        state=MotionState(0,0,0,20,0,0)
        enemy=contact('a',0,8,max_assumed_speed_km_s=.15)
        enemy.update(currently_visible=False,velocity_known=False,position_uncertainty_km=2.)
        self.assertLess(len(heading_corridor(state,[enemy],10)),len(heading_corridor(state,[contact('a',0,8)],10)))

    def test_camera_borrow_and_partial_readiness_block_full_salvo(self):
        base=dict(camera_owner='main',lock_confirmed=True,fresh_solution=True,path_clear=True,exposure_supported=True,
                  ready_and_aligned_mounts=['a','b'],expected_mounts=['a','b','c','d'])
        self.assertEqual(salvo_gate(**base)['decision'],'hold')
        partial=salvo_gate(**base,full_battery=False)
        self.assertEqual(partial['decision'],'salvo_all_currently_ready_mounts')
        self.assertFalse(partial['weapon_release_authorized'])
        self.assertEqual(salvo_gate(**dict(base,camera_owner='secondary'),full_battery=False)['decision'],'hold')
        self.assertEqual(salvo_gate(**dict(base,lock_confirmed=False),full_battery=False)['decision'],'hold')
        self.assertEqual(salvo_gate(**dict(base,path_clear=None),full_battery=False)['decision'],'hold')

    def test_real_mount_data_exposes_cross_side_reload_cost(self):
        _,mounts,_=load()
        near=switch_rehearsal(mounts,40.,60.)
        far=switch_rehearsal(mounts,40.,-40.)
        self.assertLess(near['all_mounts_on_target_s'],5.)
        self.assertGreater(far['all_mounts_on_target_s'],40.)
        self.assertGreater(far['additional_wait_after_reload_s'],15.)

    def test_safe_instant_does_not_approve_unsafe_remainder_of_maneuver(self):
        _,mounts,envelope=load()
        target=contact('ca',40,10,kind='Cruiser');threat=contact('bb',0,14)
        initial=MotionState(0,0,0,20,0,0)
        trace=[(n*.25,replace(initial,heading_deg=90 if n>=12 else 0),'hold') for n in range(17)]
        result=evaluate(trace,[threat,target],target,target,mounts,envelope)
        self.assertIsNotNone(result['candidate_salvo'])
        self.assertIsNone(result['planned_salvo'])
        self.assertEqual(result['first_exposure_violation']['t'],3.)

    def test_unknown_own_shell_clearance_cannot_earn_a_salvo(self):
        _,mounts,envelope=load()
        target=contact('ca',40,10,kind='Cruiser');target['line_of_fire_known_clear']=None
        state=MotionState(0,0,0,20,0,0)
        result=evaluate([(n*.25,state,'hold') for n in range(9)],[target],target,target,mounts,envelope)
        self.assertIsNone(result['planned_salvo'])
        self.assertEqual(result['mean_secondary_nominal_access'],0.)


if __name__=='__main__':unittest.main()
