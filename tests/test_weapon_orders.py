import unittest
from dataclasses import replace
from wows_autopilot.weapon_orders import Target,Opportunity,plan_weapon_orders,choose_view_task,check_release

class WeaponOrderTests(unittest.TestCase):
    def setUp(self):
        self.targets=[Target(1,'Destroyer',5,.2,urgent_torpedo_threat=True,threat_deadline_seconds=10),
                      Target(2,'Battleship',11,.7),Target(3,'Battleship',7,.9)]
        self.base=dict(source_frame=5,context='battle1',expires_at=11,observed_at=10,estimate_source='synthetic fixture',
                       in_range=True,line_of_fire_clear=True,mounts_ready=True,firing_solution_valid=True,
                       solution_id='fixture-solution',ammo_id=42,mount_ids=(1,2))
        self.op=[Opportunity('secondary',1,**self.base,disable_time_upper_seconds=6),
                 Opportunity('main',1,**self.base,damage_lower_bound=2000),
                 Opportunity('main',2,**self.base,damage_lower_bound=8000),
                 Opportunity('torpedoes',3,**self.base,damage_lower_bound=10000,friendly_path_clear=True)]

    def plan(self,op=None):return {o.weapon:o for o in plan_weapon_orders(self.targets,op or self.op,'battle1',5,10)}

    def test_independent_targets_when_urgent_threat_has_bounded_coverage(self):
        orders=self.plan()
        self.assertEqual([orders[w].target_id for w in ('secondary','main','torpedoes')],[1,2,3])
        self.assertTrue(all(not o.weapon_release_authorized for o in orders.values()))

    def test_new_strategic_target_replaces_old_mark_during_main_sector_hold(self):
        orders={o.weapon:o for o in plan_weapon_orders(self.targets,self.op,'battle1',5,10,
            locked_secondary=2,main_target_override=None,strategic_mark_target=1)}
        self.assertEqual(orders['main'].action,'hold')
        self.assertEqual((orders['secondary'].target_id,orders['secondary'].action),(1,'priority_lock'))

    def test_visible_marked_destroyer_keeps_secondary_fire_during_main_reorientation(self):
        destroyer=Target(1,'Destroyer',7.896, .85)
        battleship=Target(2,'Battleship',11,1.)
        def orders(targets,locked=1):
            return {o.weapon:o for o in plan_weapon_orders(targets,self.op,'battle1',5,10,
                locked_secondary=locked,secondary_range=12.5,main_target_override=2)}
        selected=orders([destroyer,battleship]);self.assertEqual(selected['main'].target_id,2)
        self.assertEqual((selected['secondary'].action,selected['secondary'].target_id),('keep_priority',1))
        for changed in (replace(destroyer,distance_km=12.51),replace(destroyer,visible=False),
                        replace(destroyer,alive=False)):
            self.assertEqual(orders([changed,battleship])['secondary'].target_id,2)
        rush=replace(battleship,kind='Cruiser',urgent_torpedo_threat=True,distance_km=2.)
        self.assertEqual(orders([destroyer,rush])['secondary'].target_id,2)

    def test_unknown_secondary_completion_keeps_main_guns_on_threat(self):
        op=[replace(o,disable_time_upper_seconds=None) if o.weapon=='secondary' else o for o in self.op]
        self.assertEqual(self.plan(op)['main'].target_id,1)

    def test_view_scheduling_does_not_retarget_weapons(self):
        orders=list(self.plan().values());before=tuple(orders)
        view=choose_view_task(orders,self.targets,10)
        self.assertEqual(view['target_id'],1);self.assertEqual(tuple(orders),before)

    def test_unknown_torpedo_path_and_unapproved_maneuver_block_release(self):
        op=[replace(o,friendly_path_clear=None,maneuver_required=True,maneuver_approved=False) if o.weapon=='torpedoes' else o for o in self.op]
        order=self.plan(op)['torpedoes']
        self.assertEqual(order.action,'prepare');self.assertTrue(order.request_global_maneuver)
        check=check_release(order,op[-1],self.targets[2],'battle1',5,10,True)
        self.assertFalse(check['eligible_for_execution'])

    def test_frame_context_and_target_changes_revoke_release(self):
        order=self.plan()['main'];op=self.op[2];target=self.targets[1]
        self.assertTrue(check_release(order,op,target,'battle1',5,10,True,42,(1,2))['eligible_for_execution'])
        for context,frame,t in [('other',5,target),('battle1',6,target),('battle1',5,replace(target,visible=False))]:
            self.assertFalse(check_release(order,op,t,context,frame,10,True,42,(1,2))['eligible_for_execution'])
        self.assertFalse(check_release(order,op,target,'battle1',5,12,True,42,(1,2))['eligible_for_execution'])

    def test_alignment_is_an_execution_guard_not_target_selection_input(self):
        order=self.plan()['main']
        self.assertFalse(check_release(order,self.op[2],self.targets[1],'battle1',5,10,False)['eligible_for_execution'])
        self.assertEqual(order.target_id,2)

    def test_ammo_mounts_and_clock_must_still_match(self):
        order=self.plan()['main'];op=self.op[2];target=self.targets[1]
        for now,ammo,mounts in [(9,42,(1,2)),(10,43,(1,2)),(10,42,(1,))]:
            self.assertFalse(check_release(order,op,target,'battle1',5,now,True,ammo,mounts)['eligible_for_execution'])

    def test_boolean_solution_flag_without_identity_is_not_a_release_solution(self):
        op=[replace(o,solution_id=None) if o.weapon=='main' else o for o in self.op]
        self.assertEqual(self.plan(op)['main'].action,'prepare')

    def test_future_fire_window_requests_preparation_without_early_release(self):
        op=[replace(o,window_start_at=10.8) if o.weapon=='main' else o for o in self.op]
        order=self.plan(op)['main']
        self.assertEqual(order.action,'prepare')
        self.assertIn('window_not_open',order.unresolved)

    def test_maneuver_approval_is_bound_to_plan_identity(self):
        op=[replace(o,maneuver_required=True,maneuver_approved=True,maneuver_id='plan-a') if o.weapon=='main' else o for o in self.op]
        order=self.plan(op)['main'];target=self.targets[1]
        self.assertFalse(check_release(order,op[2],target,'battle1',5,10,True,42,(1,2),'plan-b')['eligible_for_execution'])
        self.assertTrue(check_release(order,op[2],target,'battle1',5,10,True,42,(1,2),'plan-a')['eligible_for_execution'])
