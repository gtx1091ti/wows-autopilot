"""Real Ocean frame and planner result, synthetic HUD transitions and no OS input."""
from copy import deepcopy
import json
from math import radians
from pathlib import Path
import unittest
from unittest.mock import Mock

from wows_autopilot.training_torpedo_cycle import TrainingTorpedoCycle,can_enter,requested_groups


ROOT=Path(__file__).resolve().parents[1]


class TrainingCycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data=ROOT/'evidence/telemetry/trials/torpedo-training-near-J/probe-full.jsonl'
        with data.open('rb') as stream:
            cls.source=next(r for r in map(json.loads,stream) if r['sequence']==406)
        plans=json.loads((ROOT/'output/wp-reports/near-J-slot-replay.json').read_bytes())
        cls.proposal=next(r['proposal'] for r in plans if r['seq']==406)

    def setUp(self):
        self.frame=deepcopy(self.source)
        self.plan=deepcopy(self.proposal)
        self.detail=self.plan['strategy']['torpedoTerrainReview'][0]
        self.target=self.detail['id']
        self.io=Mock()
        self.cycle=TrainingTorpedoCycle()
        self.now=self.frame['game_clock']
        self.cycle.begin(self.detail,self.now)
        self.entities=self.frame['components']['visible_entities']
        self.ui=self.frame['components']['global']
        self.guns={v['data']['index']:v for v in self.ui['gun'] if v['data']['type']==2}
        self.markers={v['entity_id']:v['data'] for v in self.ui['gunTarget']}
        # The recorded near-J target had 8 370 HP left; ordinary cases use a healthy target.
        self.entities[self.target]['health']['value']=60000.

    def test_hud_binding_retains_actual_clone_id_and_rejects_foreign_profiles(self):
        from wows_autopilot.torpedo_hud import torpedo_ui_snapshot
        from wows_autopilot.ship_identity import VON_ZUCKERHOFF
        def snapshot():
            return torpedo_ui_snapshot(self.frame,self.frame['sequence'],8.0)['launchers']
        reference=snapshot()
        self.assertEqual(len(reference),4)
        self.assertTrue(all(row['mount'] for row in reference))
        binding=self.frame['own_ship']['parameter_binding']
        binding['parameter_id']=VON_ZUCKERHOFF
        self.assertEqual(snapshot(),reference)
        self.assertEqual(binding['parameter_id'],VON_ZUCKERHOFF)
        binding['parameter_id']=123456
        self.assertFalse(any(row['mount'] for row in snapshot()))
        binding['parameter_id']=VON_ZUCKERHOFF
        self.frame['game_version']='newer'
        self.assertFalse(any(row['mount'] for row in snapshot()))

    def test_uncertain_turn_stops_entry_and_cancels_before_click(self):
        self.detail['turnUncertain']=True
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        self.align()
        self.assertEqual(self.cycle.click_check(self.frame,self.plan,self.now),'uncertain_target_turn')
        self.assertEqual(self.step(),'return')
        self.assertEqual(self.cycle.reason,'uncertain_target_turn')
        self.io.training_torpedo_click.assert_not_called()

    def align(self):
        self.entities[self.target]['target']['flags']=4
        self.ui['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=2
        for index in (0,2):
            self.markers[self.guns[index]['entity_id']].update(rotated=False,invalid=True)
        for path in self.detail['launcherPaths']:
            gun=self.guns[path['index']]
            gun['data']['yaw']=radians(path['track']['mapBearingDeg'])
            self.markers[gun['entity_id']].update(rotated=True,invalid=False,unreachable=False)
        self.ui['camera'][0]['data'].update(yaw=self.guns[1]['data']['yaw'],isBinocular=False,isAnimating=False)

    def step(self,n=0,plan_age=0.):
        self.frame['sequence']=self.plan['sourceSequence']=406+n
        self.frame['game_clock']=self.now+n*.5
        self.plan['issuedAt']=self.frame['game_clock']-plan_age
        self.plan['expiresAt']=self.plan['issuedAt']+1
        return self.cycle.update(self.frame,self.plan,self.frame['game_clock'],self.io,15.)

    def turn_view(self,delta):
        """Launchers follow the camera (tube yaw = camera yaw + fixed parallax)."""
        self.ui['camera'][0]['data']['yaw']+=delta
        for index in (1,3):self.guns[index]['data']['yaw']+=delta

    def tick(self,start,seconds,dt=1/60):
        t=start
        while t<start+seconds:
            self.cycle.tick_camera(self.io,self.frame,t);t+=dt

    def test_real_offscreen_and_wrong_posture_do_not_claim_camera(self):
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        self.entities[self.target]['screenPosition'].update(behindCamera=False,extended=False,position={'x':960,'y':480})
        self.assertTrue(can_enter(self.frame,self.plan,self.target))
        self.entities[str(self.frame['own_ship']['uiId'])]['mapPosition']['yaw']=radians(250)
        self.assertFalse(can_enter(self.frame,self.plan,self.target))

    def test_close_binocular_marker_above_screen_needs_unique_lock(self):
        marker=self.entities[self.target]
        marker['screenPosition'].update(behindCamera=False,extended=False,position={'x':1095,'y':-141})
        self.ui['camera'][0]['data'].update(isBinocular=True,isAnimating=False)
        for entity in self.entities.values():
            if 'target' in entity:entity['target']['flags']=0
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        marker['target']['flags']=1
        self.assertTrue(can_enter(self.frame,self.plan,self.target))
        self.ui['camera'][0]['data']['isBinocular']=False
        self.assertFalse(can_enter(self.frame,self.plan,self.target))

    def test_each_click_waits_for_its_receipt_then_second_launcher_fires(self):
        self.align()
        self.assertEqual(self.step(),'waiting_reload')
        self.assertTrue(self.cycle.solution['shared'])
        self.io.training_torpedo_click.assert_called_once()
        # The game chooses which launcher the click releases; no second click before the receipt.
        self.tick(self.frame['game_clock'],.4)
        self.assertEqual(self.step(1),'waiting_reload')
        self.io.training_torpedo_click.assert_called_once()
        self.guns[1]['data']['state']=3
        self.assertEqual(self.step(2),'waiting_reload')
        self.assertEqual(self.io.training_torpedo_click.call_count,2)
        self.guns[3]['data']['state']=3
        self.assertEqual(self.step(3),'return')
        self.assertEqual(self.cycle.reason,'reload_confirmed')
        self.assertEqual(sorted(self.cycle.reloaded),[1,3])

    def test_budget_limits_the_second_click_and_entry(self):
        self.align()
        self.cycle.clicks_left=1
        self.assertEqual(self.step(),'waiting_reload')
        self.guns[1]['data']['state']=3
        self.assertEqual(self.step(1),'return')
        self.assertEqual(self.cycle.reason,'reload_confirmed')
        self.io.training_torpedo_click.assert_called_once()
        self.ui['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
        self.entities[self.target]['screenPosition'].update(behindCamera=False,extended=False,position={'x':960,'y':480})
        self.assertFalse(can_enter(self.frame,self.plan,self.target,clicks_left=0))
        self.assertTrue(can_enter(self.frame,self.plan,self.target,clicks_left=1,now=self.frame['game_clock']))

    def test_unreachable_is_not_a_launch_condition(self):
        self.align()
        for gun in self.guns.values():
            self.markers[gun['entity_id']]['unreachable']=True
        self.assertEqual(self.step(),'waiting_reload')
        self.io.training_torpedo_click.assert_called_once()

    def test_actual_vessel_length_and_launcher_range_limit(self):
        from wows_autopilot.training_torpedo_cycle import target_length_m,solve_intercept
        def length(pid):
            frame={'visible_ships':[{'uiId':7,'parameter_binding':{'parameter_id':pid}}]}
            return target_length_m(frame,7)
        self.assertAlmostEqual(length(4181669680),250.5)
        self.assertNotEqual(length(4181669840),length(4181669680))
        track={'projectileRangeKm':4.,'projectileSpeedKmS':.15,'path':[[0,0,3.],[30,0,4.5]]}
        self.assertIsNone(solve_intercept(track,(0.,0.),.5))
        track['projectileRangeKm']=5.
        self.assertAlmostEqual(solve_intercept(track,(0.,0.),.5)[2],4.5375,places=4)
        self.assertIsNone(solve_intercept(dict(point={'x':0,'n':5},projectileRangeKm=4.),(0.,0.),0.))

    def test_large_camera_sweep_does_not_restart_on_each_unfinished_observation(self):
        self.align()
        self.turn_view(-radians(15))
        self.assertEqual(self.step(),'adjust_view')
        key=self.cycle.camera.key
        self.turn_view(radians(1))
        self.frame['sequence']=self.plan['sourceSequence']=407
        when=self.now+1/60
        self.frame['game_clock']=self.plan['issuedAt']=when
        self.assertFalse(self.cycle.camera.finished(when))
        self.assertEqual(self.cycle.update(self.frame,self.plan,when,self.io,15.),'adjust_view')
        self.assertEqual(key,self.cycle.camera.key)
        self.io.training_torpedo_click.assert_not_called()

    def test_camera_servo_is_one_smooth_stroke_corrected_every_frame(self):
        self.align()
        self.turn_view(-radians(6))
        self.assertEqual(self.step(),'adjust_view')
        self.io.training_torpedo_click.assert_not_called()
        self.tick(self.frame['game_clock'],.3)
        packets=[call.args[0] for call in self.io.aim_step.call_args_list]
        self.assertGreater(len(packets),5)
        self.assertLessEqual(max(map(abs,packets)),40)
        self.assertTrue(all(p>0 for p in packets))
        key=self.cycle.camera.key
        # The next fresh frame corrects the same stroke instead of restarting it.
        self.turn_view(radians(3))
        self.assertEqual(self.step(1),'adjust_view')
        self.assertEqual(self.cycle.camera.key,key)

    def test_stale_plan_waits_without_input(self):
        self.align()
        self.assertEqual(self.step(plan_age=2.),'wait_fresh_plan')
        self.io.training_torpedo_click.assert_not_called()
        self.io.aim_step.assert_not_called()

    def test_missing_receipt_never_repeats(self):
        self.align()
        self.step()
        for i in range(1,6):self.step(i)
        self.assertEqual(self.cycle.reason,'missing_receipt')
        self.io.training_torpedo_click.assert_called_once()

    def test_broken_or_blocked_withdraws(self):
        self.align()
        self.guns[1]['data']['state']=8
        self.detail['launcherPaths'][1]['track']['waterPath']='land'
        self.assertEqual(self.step(),'return')
        self.io.training_torpedo_click.assert_not_called()

    def test_new_helm_pose_interrupts(self):
        self.align()
        self.turn_view(-.2)
        self.assertEqual(self.step(),'adjust_view')
        self.entities[str(self.frame['own_ship']['uiId'])]['mapPosition']['yaw']=radians(250)
        self.assertEqual(self.step(1),'return')
        self.io.training_torpedo_click.assert_not_called()

    def split_owner(self):
        # Fault Line 449-454. The bow-on Hipper remained the gun target
        # throughout a valid slot handoff to a nearby battleship.
        from types import SimpleNamespace as NS
        from wows_autopilot.training_scope import proposal_fingerprint
        from wows_autopilot.training_execution import ScopedTrainingInput
        from wows_autopilot.torpedo_slot_exchange import TorpedoSlotExchange
        from wows_autopilot.windows_input import BoundedInput
        from wows_autopilot.fleet_weapons import own_id
        from test_windows_input import FakeBackend
        gate=Mock()
        gate.frame=self.frame
        ship=self.frame['own_ship']
        contact=next(s for s in self.frame['visible_ships'] if str(s['uiId'])==self.target)
        ally=NS(own=True,team_id=ship['teamId'],entity_id=ship['uiId'],parameter_id=own_id(self.frame))
        self.rival=NS(own=False,team_id=contact['teamId'],entity_id=contact['uiId'],parameter_id=4276041424,
                      kind='Battleship',alive=True,map_xy=(.5,.6),distance_km=3.98)
        pos=self.entities[str(ally.entity_id)]['mapPosition']['position']
        ally.map_xy=(pos['x'],pos['y'])
        gate.world=NS(ships=[ally,self.rival],sequence=self.frame['sequence'],
                      native_unit_km=.03,map_width_km=36.,map_height_km=36.)
        gate.decision={'foundation':{'proposal':self.plan}}
        gate.accepted_focus=79721
        gate.scope.allowed_actions={'weapon_selection','torpedo_trial'}
        gate.times.side_effect=lambda:{'now_game':self.frame['game_clock']}
        gate.reserve.return_value={}
        self.plan['execution']['fireTarget']=str(gate.accepted_focus)
        queue=TorpedoSlotExchange()
        backend=FakeBackend()
        io=ScopedTrainingInput(gate,BoundedInput(backend))
        self.assertEqual(io.advance_torpedo_slot(queue,self.target),'waiting_torpedo')
        self.align()
        self.frame['sequence']+=1
        self.frame['game_clock']+=.2
        for v in self.entities.values():
            if v is not self.entities[self.target] and 'target' in v:v['target']['flags']=0
        self.plan['sourceSequence']=self.frame['sequence']
        self.plan['strategy']['focus']=str(gate.accepted_focus)
        self.assertEqual(io.advance_torpedo_slot(queue,self.target),'torpedo_selected')
        gate.lease=NS(source_sequence=self.frame['sequence'],issued_at=self.plan['issuedAt'],
                      proposal_sha256=proposal_fingerprint(self.plan))
        self.frame['sequence']+=1
        gate.world.sequence=self.frame['sequence']
        self.frame['game_clock']+=.2
        self.cycle.entry_launchers={1,3}
        self.cycle.last_frame=self.frame['sequence']
        backend.events.clear()
        return gate,queue,backend,io

    def test_marked_battleship_can_keep_its_own_confirmed_slot_while_guns_track_a_cruiser(self):
        gate,queue,backend,io=self.split_owner()
        io.training_torpedo_click(self.target,{1},check=self.cycle.click_check)
        self.assertEqual(backend.events,[('mouse_down','left'),('mouse_up','left')])
        self.assertTrue(gate.reserve.return_value['input_confirmed'])
        self.assertEqual(gate.accepted_focus,79721)
        detail=gate.recorded_input.call_args.kwargs
        self.assertEqual(detail['torpedo_target_id'],self.target)
        self.assertNotIn('target_id',detail)
        self.assertEqual(queue.target,self.target)

    def test_split_target_is_checked_again_at_the_last_pre_press_boundary(self):
        from wows_autopilot.windows_input import InputPreconditionRejected
        gate,queue,backend,io=self.split_owner()
        def cancel(*args):
            queue.cancelled=True
            return {}
        gate.reserve.side_effect=cancel
        with self.assertRaises(InputPreconditionRejected):
            io.training_torpedo_click(self.target,{1},check=self.cycle.click_check)
        self.assertEqual(backend.events,[])
        gate.reserve.assert_called_once_with('torpedo_trial')

    def test_split_target_rejects_fresh_but_unusable_trajectory_and_stale_intent(self):
        from wows_autopilot.training_scope import proposal_fingerprint
        from wows_autopilot.windows_input import InputPreconditionRejected
        gate,queue,backend,io=self.split_owner()
        def blocked():
            gate.lease.proposal_sha256=proposal_fingerprint(self.plan)
            with self.assertRaises(InputPreconditionRejected):
                io.training_torpedo_click(self.target,{1},check=self.cycle.click_check)
            self.assertFalse(backend.events)
        for field,value in [('side','port'),('turnUncertain',True),('crossSide',True),
                ('currentCentreLine','blocked'),('runningTorpedoes',1),('rangeKm',4.01),
                ('launcherPaths',[])]:
            old=self.detail.get(field)
            self.detail[field]=value
            blocked()
            self.detail[field]=old
        gate.lease.issued_at-=2
        blocked()
        gate.reserve.assert_not_called()

    def test_an_old_slot_or_another_hull_cannot_authorize_a_split_release(self):
        from wows_autopilot.windows_input import InputPreconditionRejected
        gate,queue,backend,io=self.split_owner()
        def reject():
            with self.assertRaises(InputPreconditionRejected):
                io.training_torpedo_click(self.target,{1},check=self.cycle.click_check)
            self.assertFalse(backend.events)
        for obj,key,bad in [(queue,'cancelled',True),(queue,'target','other'),(queue,'phase','completed'),
                (self.rival,'alive',False),(self.rival,'distance_km',4.005),
                (self.rival,'team_id',self.frame['own_ship']['teamId']),(self.rival,'parameter_id',7),
                (self.rival,'kind','Cruiser'),(self.rival,'map_xy',None),
                (gate,'torpedo_handoff',None),(gate.lease,'source_sequence',900),
                (self.cycle,'pending',(1,2)),(self.cycle,'entry_launchers',{3}),
                (gate.scope,'allowed_actions',{'weapon_selection'})]:
            with self.subTest(field=key,value=bad):
                saved=getattr(obj,key)
                setattr(obj,key,bad)
                reject()
                setattr(obj,key,saved)
        self.entities['79721']={'target':{'flags':4}}
        reject()
        del self.entities['79721']
        self.detail['rangeKm']=3.4
        reject()
        gate.reserve.assert_not_called()

    def test_scoped_click_rechecks_solution_before_press(self):
        from wows_autopilot.training_execution import ScopedTrainingInput
        from wows_autopilot.windows_input import BoundedInput, InputPreconditionRejected
        from test_windows_input import FakeBackend
        self.align()
        gate=Mock()
        gate.frame=self.frame
        gate.world=None
        gate.accepted_focus=int(self.target)
        gate.times.return_value={'now_game':self.now}
        gate.decision={'foundation':{'proposal':self.plan}}
        backend=FakeBackend()
        io=ScopedTrainingInput(gate,BoundedInput(backend))
        with self.assertRaises(InputPreconditionRejected):
            io.training_torpedo_click(self.target,{1},check=lambda *a:'launcher outside its hit tolerance')
        self.assertEqual(backend.events,[])
        gate.reserve.return_value={}
        io.training_torpedo_click(self.target,{1},check=lambda *a:None)
        self.assertEqual(backend.events,[('mouse_down','left'),('mouse_up','left')])
        self.assertTrue(gate.reserve.return_value['input_confirmed'])

    def test_retry_requires_independent_current_stance_samples_for_the_same_side(self):
        from types import SimpleNamespace
        from wows_autopilot.combat_runtime import CombatRuntime
        rt=object.__new__(CombatRuntime)
        rt._slot_recheck=('7',458,None,None)
        def ready(seq,side='port',target='7'):
            rt.world=SimpleNamespace(sequence=seq)
            return rt._slot_reentry_ready({'sourceSequence':seq,'issuedAt':seq*.5,'expiresAt':seq*.5+2},target,{'side':side})
        self.assertFalse(ready(461))
        self.assertFalse(ready(461))
        self.assertFalse(ready(466))
        self.assertFalse(ready(467,'starboard'))
        self.assertTrue(ready(469,'starboard'))
        self.assertTrue(ready(469,target='8'))

    def test_slot_tracks_only_its_own_stance_and_waits_for_receipt(self):
        from wows_autopilot.training_torpedo_cycle import helm_allowed
        self.align()
        self.plan['strategy']['torpedoPostureHull']={'tracking':True,'target':self.target,'turnDeg':2.5}
        self.detail['posture']={'applied':True,'forecast':{'feasible':False,'samples':[
            {'t':0,'ok':False,'arcOnly':True},{'t':1.5,'ok':True}]}}
        self.assertTrue(helm_allowed(self.plan,self.target,self.cycle))
        self.assertFalse(helm_allowed(self.plan,'not-owner',self.cycle))
        self.assertEqual(self.step(),'align_posture')
        self.io.training_torpedo_click.assert_not_called()
        self.cycle.pending=(self.now,self.now+1.)
        self.assertFalse(helm_allowed(self.plan,self.target,self.cycle))
        self.plan['strategy']['navigationGuard']={'reason':'restore_maneuvering_clearance'}
        self.assertTrue(helm_allowed(self.plan,self.target,self.cycle))

    def test_marginal_slot_window_is_not_an_entry_or_a_forced_exit(self):
        from wows_autopilot.training_torpedo_cycle import forecast_blocked
        self.detail['posture']={'forecast':{'feasible':True,'samples':[
            {'t':0,'ok':True,'arcMargin':1.9},{'t':1,'ok':True,'arcMargin':.1}]}}
        self.assertTrue(forecast_blocked(self.detail))
        self.assertFalse(forecast_blocked(self.detail,holding=True))
        self.detail['posture']['forecast']['samples'][1]['arcMargin']=2.
        self.assertFalse(forecast_blocked(self.detail))

    def test_forecast_blocked_exits_and_blocks_entry(self):
        self.align()
        self.turn_view(-3)
        # In the mode, a shortened hold alone does not flap the mode out ...
        self.detail['posture']={'forecast':{'feasible':False,'feasibleSeconds':2.,'samples':[{'t':0,'ok':True}]}}
        self.assertEqual(self.step(),'adjust_view')
        # ... "cannot fire now" does.
        self.detail['posture']['forecast']['samples']=[{'t':0,'ok':False}]
        self.assertEqual(self.step(1),'return')
        self.assertEqual(self.cycle.reason,'posture_forecast_blocked')
        self.io.training_torpedo_click.assert_not_called()
        self.ui['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
        self.entities[self.target]['screenPosition'].update(behindCamera=False,extended=False,position={'x':960,'y':480})
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        self.detail['posture']['forecast']['feasible']=True
        self.assertTrue(can_enter(self.frame,self.plan,self.target))

    def test_launcher_fault_after_entry_exits(self):
        self.align()
        self.turn_view(-.2)
        self.assertEqual(self.step(),'adjust_view')
        self.guns[3]['data']['state']=8
        self.assertEqual(self.step(1),'return')
        self.assertEqual(self.cycle.reason,'launcher_fault')
        self.io.training_torpedo_click.assert_not_called()

    def test_evasive_orders_keep_helm_authority(self):
        from wows_autopilot.training_torpedo_cycle import evasive_order
        self.assertFalse(evasive_order(self.plan,self.target))
        self.plan['strategy']['navigationGuard']={'reason':'observed_torpedo_path'}
        self.assertTrue(evasive_order(self.plan,self.target))
        self.plan['strategy']['navigationGuard']={'reason':'follow_clear_public_route'}
        self.detail['posture']={'evasiveNavigation':True}
        self.assertTrue(evasive_order(self.plan,self.target))
        self.detail['posture']={}
        self.assertFalse(evasive_order(self.plan,self.target))
        # User ruling 2026-12-13: a committed torpedo evasion program keeps the helm.
        self.plan['strategy']['torpedoEvasion']={'state':'committed','strategicOrderSuspended':True}
        self.assertTrue(evasive_order(self.plan,self.target))

    def test_low_hp_target_is_left_to_the_guns(self):
        self.align()
        self.entities[self.target]['health']={'value':9500.,'max':97200.}
        self.assertEqual(self.step(),'return')
        self.assertEqual(self.cycle.reason,'target_low_hp')
        self.io.training_torpedo_click.assert_not_called()
        self.ui['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
        self.entities[self.target]['screenPosition'].update(behindCamera=False,extended=False,position={'x':960,'y':480})
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        self.entities[self.target]['health']['value']=10500.
        self.assertTrue(can_enter(self.frame,self.plan,self.target))

    def test_close_live_target_ignores_hp_floor_but_not_an_inflight_group(self):
        entity=self.entities[self.target]
        entity['screenPosition'].update(behindCamera=False,extended=False,position={'x':960,'y':480})
        self.ui['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
        for km,hp,expected in ((2.5,1,True),(2.499,9999,True),(2.5001,9999,False),
                               (2.5001,10000,True),(.442,9837,True),(.304,0,False),
                               (None,500,False),(True,500,False),(0,500,False)):
            with self.subTest(km=km,hp=hp):
                entity['distance']['distanceToShip']=km
                entity['health']['value']=hp
                self.assertIs(can_enter(self.frame,self.plan,self.target),expected)
        entity['distance']['distanceToShip']=2.5
        self.detail['runningTorpedoes']=1
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        self.detail['runningTorpedoes']=0
        self.detail['posture']={'forecast':{'feasible':False}}
        self.assertFalse(can_enter(self.frame,self.plan,self.target))

    def test_active_slot_does_not_exit_only_because_close_target_dropped_below_floor(self):
        self.align()
        entity=self.entities[self.target]
        entity['health']['value']=9999
        entity['distance']['distanceToShip']=2.5
        self.assertNotEqual(self.step(),'return')
        self.assertNotEqual(self.cycle.reason,'target_low_hp')

    def test_running_salvo_bars_entry_but_not_its_second_launcher(self):
        self.ui['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
        self.entities[self.target]['screenPosition'].update(behindCamera=False,extended=False,position={'x':960,'y':480})
        self.assertTrue(can_enter(self.frame,self.plan,self.target))
        self.detail['runningTorpedoes']=4
        self.assertFalse(can_enter(self.frame,self.plan,self.target))
        self.align()
        self.assertEqual(self.step(),'waiting_reload')


class FittedBearingTests(unittest.TestCase):
    def test_frame_noise_is_averaged_and_drift_kept(self):
        from wows_autopilot.training_torpedo_cycle import fitted_bearing
        # Live battle 4 frames 1272-1280: 235.8, 235.4, 231.1, 233.7, 235.9 deg at 0.5 s.
        history = [(0., 235.8), (.5, 235.4), (1., 231.1), (1.5, 233.7), (2., 235.9)]
        fitted = fitted_bearing(history, 2.)
        self.assertLess(abs(fitted-234.3), 1.)
        drift = [(t*.5, 10+.75*t*.5) for t in range(6)]
        self.assertAlmostEqual(fitted_bearing(drift, 2.5), 10+.75*2.5, places=6)
        wrap = [(0., 359.), (.5, 1.), (1., 0.)]
        self.assertLess(abs(((fitted_bearing(wrap, 1.)+180) % 360)-180), .7)

    def test_smoothing_is_shared_by_click_check(self):
        from wows_autopilot.training_torpedo_cycle import TrainingTorpedoCycle
        cycle = TrainingTorpedoCycle()
        rows = [dict(launcher=1, bearing=236., tube_yaw=234.)]
        cycle._smooth(rows, 1., record=True)
        rows = [dict(launcher=1, bearing=230., tube_yaw=234.)]
        cycle._smooth(rows, 1.5, record=True)
        check = [dict(launcher=1, bearing=232., tube_yaw=234.)]
        cycle._smooth(check, 2., record=False)
        self.assertEqual(check[0]['fit_samples'], 3)
        self.assertEqual(len(cycle.bearing_history[1]), 2)
        self.assertEqual(check[0]['raw_bearing'], 232.)
