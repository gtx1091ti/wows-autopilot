"""Secondary priority uses a current-screen one-use permit, never main fire."""
import copy
from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from tests import test_training_execution as fixtures
from wows_autopilot.windows_input import InputPreconditionRejected, WindowBinding


class SecondaryTrainingExecutionTests(unittest.TestCase):
    def fixture(self, *, max_secondary_locks=2, action='priority_lock'):
        f=fixtures.TrainingExecutionTests().fixture(accept=False,
            allowed_actions=('camera','navigation','fire','secondary_lock'),max_secondary_locks=max_secondary_locks)
        target=NS(entity_id=21,own=False,alive=True,team_id=2,distance_km=6.,screen_xy=(1000.,500.),secondary_priority=False)
        f.world.ships+=(target,)
        f.frame['own_ship']['status']={'vehicle_id':1234}
        f.frame['visible_ships']=[{'uiId':21,'teamId':2,'alive':1}]
        f.frame['components']['global']['stage']=[{'entity_id':1,'data':{
            'width':1920.,'height':1080.,'scale':2.,'widthNotScaled':3840.,'heightNotScaled':2160.}}]
        f.frame['components']['global']['camera']=[{'entity_id':2,'data':{
            'isAnimating':False,'observing':False,'isTactical':False,'observedShipId':1234,'isBinocular':True}}]
        f.frame['components']['visible_entities']={'21':{
            'screenPosition':{'position':{'x':1000.,'y':500.},'behindCamera':False,'extended':False},
            'distance':{'distanceToShip':6.},'target':{'atbaPriorityTarget':False}}}
        f.binding=WindowBinding(100,200,'D:/Games/WorldOfWarships64.exe',3840,2160)
        f.backend.binding=f.binding
        f.decision['world']=f.world
        f.decision['weapon_preparation']['orders'].append({'weapon':'secondary','target_id':21,'action':action,
            'context':'session-1/1','source_frame':1,'issued_at':100.,'expires_at':101.5})
        f.gate.accept(f.decision)
        f.action={'kind':'secondary_lock','target_id':21,'point':[2000,950]}
        f.target=target
        return f

    def authorize(self,f):
        return f.gate.authorize_secondary(f.action,f.world,f.frame,binding=f.binding,secondary_range_km=12.5)

    def test_ctrl_click_uses_only_secondary_budget_and_preserves_main_target_side_and_view(self):
        f=self.fixture();proposal=copy.deepcopy(f.proposal);view=copy.deepcopy(f.decision['weapon_preparation']['view_task'])
        self.authorize(f)
        receipt=f.io.click(f.action['point'],ctrl=True,duration=.12)
        self.assertEqual(f.backend.events,[('key_down','ctrl'),('move_absolute',2000,950),
            ('mouse_down','left'),('mouse_up','left'),('key_up','ctrl')])
        self.assertEqual(f.scope.budget['reserved'],{'navigation_inputs':0,'fire_events':0,'physical_clicks':0,'secondary_locks':1})
        self.assertTrue(receipt['input_confirmed']);self.assertEqual(receipt['secondary_target_id'],21)
        self.assertLessEqual(receipt['prepress_checks'][0]['screen_age_seconds'],.15)
        self.assertEqual(f.proposal,proposal);self.assertEqual(f.decision['focus_id'],20)
        self.assertEqual(f.gate.lease.target_id,'20');self.assertEqual(f.gate.lease.side,1)
        self.assertEqual(f.decision['weapon_preparation']['view_task'],view)
        self.assertEqual(f.raw.held,[])

    def test_unpermitted_ctrl_click_and_permit_reuse_send_no_extra_input(self):
        f=self.fixture()
        with self.assertRaisesRegex(ValueError,'one-use'):f.io.click(f.action['point'],ctrl=True)
        self.assertEqual(f.backend.events,[])
        self.authorize(f);f.io.click(f.action['point'],ctrl=True)
        before=list(f.backend.events)
        with self.assertRaisesRegex(ValueError,'one-use'):f.io.click(f.action['point'],ctrl=True)
        self.assertEqual(f.backend.events,before);self.assertEqual(f.scope.budget['reserved']['secondary_locks'],1)

    def test_cursor_evidence_is_one_prepress_sample_not_an_ack_or_extra_wait(self):
        for match in (True,False,None):
            f=self.fixture()
            samples=[]
            def sample(position):
                samples.append((tuple(position),f.backend.events[-1][0]))
                return match
            f.backend.cursor_at_client_point=sample
            self.authorize(f)
            f.io.click(f.action['point'],ctrl=True)
            self.assertEqual(samples,[((2000,950),'move_absolute')])
            receipt=f.gate.input_events[-1]
            self.assertIs(receipt['cursor_at_point'],match)
            self.assertTrue(receipt['input_inserted'])
            self.assertNotIn('confirmed',receipt)
            self.assertAlmostEqual(receipt['screen_age_ms'],75)

    def test_retry_advances_move_without_delaying_press_or_release(self):
        for retry in (False,True):
            f=self.fixture()
            f.action['longer_hover']=retry
            self.authorize(f)
            sent={}
            original=f.backend.send
            def trace(name,*args):
                sent[name]=f.clock.now-50.
                original(name,*args)
            f.backend.send=trace
            f.io.click(f.action['point'],ctrl=True)
            self.assertAlmostEqual(sent['move_absolute'],.02 if retry else .04)
            self.assertAlmostEqual(sent['mouse_down'],.075)
            self.assertAlmostEqual(sent['mouse_up'],.115)
            self.assertAlmostEqual(sent['key_up'],.14)
            self.assertEqual(f.gate.input_events[-1]['hover_ms'],55 if retry else 35)
            self.assertEqual(len(f.backend.events),5)

    def test_secondary_order_cannot_silently_switch_target_or_camera_owner(self):
        for mutation in ('target','order','side','view'):
            with self.subTest(mutation=mutation):
                f=self.fixture()
                if mutation=='target':f.action['target_id']=20
                elif mutation=='order':f.decision['weapon_preparation']['orders'][-1]['target_id']=20
                elif mutation=='side':f.proposal['tactical']['side']=-1
                else:f.decision['weapon_preparation']['view_task']={'weapon':'secondary','target_id':21}
                with self.assertRaises(ValueError):self.authorize(f)
                self.assertEqual(f.backend.events,[])

    def test_hold_keep_priority_and_unknown_order_never_authorize_click(self):
        for action in ('keep_priority','hold','unknown'):
            with self.subTest(action=action):
                f=self.fixture(action=action)
                with self.assertRaises(ValueError):self.authorize(f)
                self.assertEqual(f.scope.budget['reserved']['secondary_locks'],0)

    def test_visible_priority_can_be_marked_outside_secondary_range(self):
        f=self.fixture()
        f.target.distance_km=15.
        f.frame['components']['visible_entities']['21']['distance']['distanceToShip']=15.
        self.authorize(f)
        f.io.click(f.action['point'],ctrl=True,duration=.12)
        self.assertEqual(f.scope.budget['reserved']['secondary_locks'],1)
        self.assertEqual(f.scope.budget['reserved']['fire_events'],0)

    def test_visible_alive_enemy_and_current_range_are_required(self):
        for mutation in ('dead','friendly','not_visible','out_of_range','unknown_range'):
            with self.subTest(mutation=mutation):
                f=self.fixture()
                if mutation=='dead':f.target.alive=False
                elif mutation=='friendly':f.target.team_id=1
                elif mutation=='not_visible':f.frame['visible_ships']=[]
                elif mutation=='out_of_range':f.target.distance_km=13.
                else:f.target.distance_km=None
                with self.assertRaises(ValueError):self.authorize(f)
                self.assertEqual(f.backend.events,[])

    def test_offscreen_or_forged_point_is_rejected_without_moving_camera(self):
        for mutation in ('behind','extended','point','screen','size'):
            with self.subTest(mutation=mutation):
                f=self.fixture();screen=f.frame['components']['visible_entities']['21']['screenPosition']
                if mutation=='behind':screen['behindCamera']=True
                elif mutation=='extended':screen['extended']=True
                elif mutation=='point':f.action['point']=[2001,950]
                elif mutation=='screen':screen['position']['x']=1001.
                else:f.frame['components']['global']['stage'][0]['data']['scale']=1.
                with self.assertRaises(ValueError):self.authorize(f)
                self.assertEqual(f.backend.events,[])

    def test_observed_priority_ack_suppresses_duplicate_click(self):
        f=self.fixture();f.target.secondary_priority=True
        with self.assertRaisesRegex(InputPreconditionRejected,'already confirmed'):self.authorize(f)
        self.assertEqual(f.scope.budget['reserved']['secondary_locks'],0)

    def test_predictable_screen_age_and_camera_changes_defer_without_budget(self):
        f=self.fixture();f.clock.now=50.09
        with self.assertRaisesRegex(InputPreconditionRejected,'screen observation'):self.authorize(f)
        self.assertEqual(f.scope.budget['reserved']['secondary_locks'],0)
        f=self.fixture();f.clock.now=50.01;f.io.aim_step(2,0)
        before=list(f.backend.events)
        with self.assertRaisesRegex(InputPreconditionRejected,'camera changed'):self.authorize(f)
        self.assertEqual(f.backend.events,before)

    def test_old_lease_cannot_be_renewed_by_a_new_screen_frame(self):
        f=self.fixture();world=copy.deepcopy(f.world);frame=copy.deepcopy(f.frame)
        world.sequence=frame['sequence']=2;world.game_clock=frame['game_clock']=101.6
        f.clock.now=51.6;f.gate.observe(world,frame,101.6,51.6)
        with self.assertRaisesRegex(ValueError,'lease unavailable'):
            f.gate.authorize_secondary(f.action,world,frame,binding=f.binding,secondary_range_km=12.5)
        self.assertEqual(f.backend.events,[])

    def test_new_frame_or_window_binding_invalidates_unused_permit(self):
        f=self.fixture();self.authorize(f);f.backend.binding=replace(f.binding,pid=201)
        with self.assertRaisesRegex(ValueError,'one-use'):f.io.click(f.action['point'],ctrl=True)
        self.assertEqual(f.backend.events,[])
        f=self.fixture();self.authorize(f)
        world=copy.deepcopy(f.world);frame=copy.deepcopy(f.frame)
        world.sequence=frame['sequence']=2;world.game_clock=frame['game_clock']=100.1
        f.clock.now=50.1;f.gate.observe(world,frame,100.1,50.1)
        with self.assertRaisesRegex(ValueError,'one-use'):f.io.click(f.action['point'],ctrl=True)
        self.assertEqual(f.backend.events,[])

    def test_unexpected_delay_before_mouse_down_releases_ctrl_and_keeps_consumed_budget(self):
        f=self.fixture();self.authorize(f);delayed=[]
        def latency():
            if not delayed:delayed.append(True);f.clock.now+=.16
        f.clock.callback=latency
        with self.assertRaises(InputPreconditionRejected):f.io.click(f.action['point'],ctrl=True,duration=.12)
        self.assertFalse(any(e[0]=='mouse_down' for e in f.backend.events))
        self.assertEqual(f.backend.events[-1],('key_up','ctrl'))
        self.assertEqual(f.scope.budget['reserved']['secondary_locks'],1)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'],0)
        self.assertFalse(f.raw.cancel.is_set());self.assertEqual(f.raw.held,[])
        self.assertIsNone(f.gate.secondary_permit)

    def test_target_disappearing_during_ctrl_hold_is_rechecked(self):
        f=self.fixture();self.authorize(f)
        f.clock.callback=lambda:setattr(f.target,'alive',False)
        with self.assertRaises(InputPreconditionRejected):f.io.click(f.action['point'],ctrl=True)
        self.assertFalse(any(e[0]=='mouse_down' for e in f.backend.events))
        self.assertEqual(f.raw.held,[]);self.assertFalse(f.raw.cancel.is_set())

    def test_operator_stop_stays_hard_and_never_restores_input_owner(self):
        f=self.fixture();self.authorize(f);f.clock.callback=f.raw.stop
        with self.assertRaisesRegex(RuntimeError,'input stopped'):f.io.click(f.action['point'],ctrl=True)
        self.assertTrue(f.raw.cancel.is_set());self.assertEqual(f.raw.held,[])
        self.assertEqual(f.scope.budget['reserved']['secondary_locks'],1)

    def test_secondary_budget_is_bounded_and_not_refunded(self):
        with self.assertRaisesRegex(ValueError,'secondary locks'):self.fixture(max_secondary_locks=13)
        f=self.fixture(max_secondary_locks=1);self.authorize(f);f.io.click(f.action['point'],ctrl=True)
        world=copy.deepcopy(f.world);frame=copy.deepcopy(f.frame)
        world.sequence=frame['sequence']=2;world.game_clock=frame['game_clock']=100.5
        f.clock.now=50.5;f.gate.observe(world,frame,100.5,50.5)
        before=list(f.backend.events)
        with self.assertRaisesRegex(InputPreconditionRejected,'budget exhausted'):
            f.gate.authorize_secondary(f.action,world,frame,binding=f.binding,secondary_range_km=12.5)
        self.assertEqual(f.backend.events,before)
        self.assertFalse(f.gate.secondary_available())
        self.assertFalse(f.raw.cancel.is_set())
        f.raw.check()
        f.gate.require('camera')

    def test_ctrl_double_click_and_non_scope_keys_remain_forbidden(self):
        f=self.fixture();self.authorize(f)
        for call in (lambda:f.io.double_click(f.action['point'],ctrl=True),
                     lambda:f.io.click_with_progress(f.action['point'],ctrl=True),
                     lambda:f.io.key_pulse('p'),lambda:f.io.key_pulse('t'),lambda:f.io.key_pulse('1')):
            with self.assertRaises(ValueError):call()
        self.assertEqual(f.backend.events,[])
        self.assertEqual(f.scope.budget['reserved']['secondary_locks'],0)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'],0)


if __name__=='__main__':unittest.main()
