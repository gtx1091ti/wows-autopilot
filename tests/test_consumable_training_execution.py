"""Historical UI semantics and mock-only scoped R/T insertion/acknowledgment."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from tests.test_windows_input import Clock, FakeBackend
from wows_autopilot.battle_support import BattleSupport
from wows_autopilot.consumable_observation import decode_consumable_observation, acknowledge_consumable, VALID_STATE
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_profile import FULL
from wows_autopilot.windows_input import BoundedInput, InputPreconditionRejected
from wows_autopilot.world_state import WorldBuilder


ROOT=Path(__file__).resolve().parents[1]


class ConsumableTrainingExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl'
        cls.saved={}
        with path.open(encoding='utf8') as stream:
            for line in stream:
                frame=json.loads(line)
                if frame['sequence'] in (534,535,596):cls.saved[frame['sequence']]=frame

    def world(self,frame):
        return WorldBuilder().build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))

    def fixture(self, *, limits=None):
        frame=copy.deepcopy(self.saved[534]);frame.update(sequence=1,game_clock=100.)
        # Historical recordings predate the command table. Only the mock input
        # fixture supplies simulated command observations. Never infer live keys.
        for row in frame['components']['global']['battleConsumable']:
            index=row['data']['index']
            row['data'].update(cmd_name='CMD_CONSUMABLE_%d'%index, command_binding=dict(
                state='observed',command_id=100+index,keys=[dict(index=0,code=19+index,
                    key='rtyui'[index],context='watercraft',mods=0,entity_id=600+index)]))
        frame['probe_sampling']={'capture_limits':{'id':'consumable-test','purpose':'moving_aim_lab'}}
        frame['components']['global']['battleInfo'][0]['data']['scenario']='ST_Test'
        world=self.world(frame);clock=Clock();clock.now=50.;backend=FakeBackend()
        raw=BoundedInput(backend,lambda:clock.now,clock.sleep)
        scope=BoundedTrainingScope(capture_id='consumable-test',session=world.source_session,battle_serial=world.battle_serial,
            build='13699633',own_parameter_id=4074714928,own_entity_id=world.own_id,map_name=world.map_name,
            start_monotonic=50.,duration_seconds=90,allowed_actions=('camera','consumable'),
            consumable_limits={'damage_control':1,'repair':1} if limits is None else limits)
        gate=TrainingExecutionGate(scope,clock=lambda:clock.now);gate.observe(world,frame,100.,50.)
        proposal={'status':'planning_proposal','battleId':world.source_session+'/'+str(world.battle_serial),
            'sourceSequence':1,'issuedAt':100.,'expiresAt':102.,'tactical':{'side':1},
            'execution':{'fireTarget':None,'steeringProposal':{'gear':0,'rudder':0}},'integrationVetoes':[]}
        decision={'world':world,'foundation':{'proposal':proposal},'focus_id':None,
            'navigation':{'control':{'telegraph':0,'rudder':0}},
            'weapon_preparation':{'orders':[{'weapon':'main','target_id':None,'expires_at':102.}],'view_task':None}}
        gate.accept(decision)
        return NS(frame=frame,world=world,clock=clock,backend=backend,raw=raw,scope=scope,gate=gate,
                  io=gate.wrap(raw),decision=decision,proposal=proposal)

    def action(self,name='repair'):
        return {'kind':'consumable','name':name,'key':{'repair':'t','damage_control':'r','hydro':'y'}[name],'reason':'test current own evidence'}

    def state(self,frame,name,state,charges):
        fragment={'repair':'RegenCrew','damage_control':'CrashCrew','hydro':'SonarSearch'}[name]
        for c in frame['own_ship']['consumables']:
            if fragment in c['icon']:c.update(currentState=state,num=charges)
        for row in frame['components']['global']['battleConsumable']:
            if fragment in row['data']['ident']:row['data'].update(state=state,currentCharge=charges)

    def advance(self,f,sequence,game_clock,*,state=None,charges=None,name='repair',hp=None):
        frame=copy.deepcopy(f.frame);frame.update(sequence=sequence,game_clock=game_clock)
        if state is not None:self.state(frame,name,state,charges)
        if hp is not None:
            frame['own_ship']['health']['health']=hp
            for ship in frame.get('visible_ships',[]):
                if ship['uiId']==frame['own_ship']['uiId']:ship['health']['health']=hp
        if name=='repair' and state==3:frame['own_ship']['health']['regenWorkTimeLeft']=30.8
        world=self.world(frame);f.clock.now=50.+game_clock-100.
        f.gate.observe(world,frame,game_clock,f.clock.now)
        f.frame,f.world=frame,world
        return world,frame

    def test_historical_t_confirmed_active3_then_reload4_not_old_api_enum(self):
        before=self.saved[534];world=self.world(before)
        observed=decode_consumable_observation(world,before,world.game_clock,'repair')
        self.assertEqual(observed['state'],VALID_STATE);self.assertTrue(observed['eligible'])
        binding=dict(observed['binding'],input_game_clock=world.game_clock)
        active=self.saved[535];w=self.world(active)
        proof=acknowledge_consumable(binding,w,active,w.game_clock)
        self.assertTrue(proof['confirmed']);self.assertEqual(proof['state_after'],3)
        self.assertEqual((proof['charges_before'],proof['charges_after']),(4,3))
        self.assertAlmostEqual(proof['work_time_left'],30.8);self.assertFalse(proof['effect_verified'])
        cooldown=self.saved[596];w=self.world(cooldown)
        observed=decode_consumable_observation(w,cooldown,w.game_clock,'repair')
        self.assertEqual(observed['current_state'],4);self.assertFalse(observed['ready'])

    def test_legacy_timing_or_one_source_cannot_confirm_activation(self):
        before=copy.deepcopy(self.saved[534]);w=self.world(before)
        binding=dict(decode_consumable_observation(w,before,w.game_clock,'repair')['binding'],input_game_clock=w.game_clock)
        after=copy.deepcopy(self.saved[535]);world=self.world(after)
        for row in after['components']['global']['battleConsumable']:
            if 'RegenCrew' in row['data']['ident']:row['data']['state']=4
        proof=acknowledge_consumable(binding,world,after,world.game_clock)
        self.assertFalse(proof['confirmed']);self.assertIn('disagreement',proof['reason'])
        proof=acknowledge_consumable(binding,w,before,w.game_clock)
        self.assertFalse(proof['confirmed'])

    def test_key_insertion_is_not_ack_and_incoming_damage_does_not_hide_active_ack(self):
        f=self.fixture();action=self.action();intent=copy.deepcopy(f.proposal)
        f.gate.authorize_consumable(action,f.world,f.frame)
        receipt=f.io.key_pulse('t')
        self.assertEqual(f.backend.events,[('key_down','t'),('key_up','t')])
        self.assertTrue(receipt['input_confirmed']);self.assertFalse(receipt['effect_verified'])
        self.assertNotIn('activation_observed',receipt);self.assertEqual(f.gate.consumable_acknowledgments,[])
        self.assertEqual(action['consumable_binding']['input_game_clock'],100.)
        self.advance(f,2,100.5,state=3,charges=3,hp=49000.)
        self.assertTrue(receipt['activation_observed']);self.assertNotIn('repair',f.gate.consumable_pending)
        self.assertTrue(f.gate.consumable_acknowledgments[-1]['confirmed'])
        self.assertFalse(f.gate.consumable_acknowledgments[-1]['effect_verified'])
        self.assertEqual(f.scope.budget['consumable_reserved']['repair'],1)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'],0)
        self.assertEqual(f.proposal,intent);self.assertIsNone(f.decision['focus_id']);self.assertEqual(f.gate.lease.side,1)

    def test_damage_control_uses_observed_flooding_and_acks_after_it_clears(self):
        f=self.fixture();f.frame['own_ship']['status']['flooding']=1
        action=self.action('damage_control');f.gate.authorize_consumable(action,f.world,f.frame);receipt=f.io.key_pulse('r')
        f.frame['own_ship']['status']['flooding']=0
        self.advance(f,2,100.5,state=3,charges=4,name='damage_control')
        self.assertTrue(receipt['activation_observed']);self.assertEqual(f.scope.budget['consumable_reserved']['damage_control'],1)
        self.assertFalse(f.gate.consumable_acknowledgments[-1]['effect_verified'])

    def test_active_cooldown_empty_or_locked_never_press(self):
        for state,charges,locked in ((2,4,False),(3,3,False),(4,3,False),(0,0,False),(0,4,True)):
            with self.subTest(state=state,charges=charges,locked=locked):
                f=self.fixture();self.state(f.frame,'repair',state,charges)
                for row in f.frame['components']['global']['battleConsumable']:
                    if 'RegenCrew' in row['data']['ident']:row['data']['isLocked']=locked
                with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(self.action(),f.world,f.frame)
                self.assertEqual(f.backend.events,[]);self.assertEqual(f.scope.budget['consumable_reserved']['repair'],0)

    def test_duplicate_icon_wrong_slot_or_changed_owner_rejects(self):
        for mode in ('duplicate','slot','owner','automatic'):
            with self.subTest(mode=mode):
                f=self.fixture()
                if mode=='duplicate':f.frame['own_ship']['consumables'].append(copy.deepcopy(f.frame['own_ship']['consumables'][1]))
                elif mode=='owner':f.frame['components']['global']['camera'][0]['data']['observedShipId']=999
                else:
                    for row in f.frame['components']['global']['battleConsumable']:
                        if 'RegenCrew' in row['data']['ident']:
                            row['data']['index' if mode=='slot' else 'selectedActivationMode']=2
                with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(self.action(),f.world,f.frame)
                self.assertEqual(f.backend.events,[])

    def test_missing_trigger_and_forbidden_y_or_unpermitted_t_never_press(self):
        f=self.fixture();f.frame['own_ship']['health']['regenerationHealth']=0.
        with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(self.action(),f.world,f.frame)
        with self.assertRaises(ValueError):f.io.key_pulse('t')
        for key in ('y','p','1','2'):
            with self.assertRaises(ValueError):f.io.key_pulse(key)
        self.assertEqual(f.backend.events,[])

    def test_prepress_state_change_spends_attempt_but_sends_no_key_and_does_not_cancel_owner(self):
        f=self.fixture();f.gate.authorize_consumable(self.action(),f.world,f.frame)
        original=f.backend.assert_target
        def change():
            original();self.state(f.frame,'repair',3,3)
        f.backend.assert_target=change
        with self.assertRaises(InputPreconditionRejected):f.io.key_pulse('t')
        self.assertEqual(f.backend.events,[]);self.assertFalse(f.raw.cancel.is_set())
        self.assertEqual(f.scope.budget['consumable_reserved']['repair'],1)
        self.assertNotIn('repair',f.gate.consumable_pending)
        with self.assertRaises(ValueError):f.io.key_pulse('t')

    def test_prepress_operator_stop_is_never_overridden(self):
        f=self.fixture();f.gate.authorize_consumable(self.action(),f.world,f.frame)
        original=f.gate.check_consumable_press
        calls=[]
        def stop(permit):
            result=original(permit);calls.append(True)
            if len(calls)>=2:f.raw.stop()
            return result
        f.gate.check_consumable_press=stop
        with self.assertRaisesRegex(RuntimeError,'input stopped'):f.io.key_pulse('t')
        self.assertEqual(f.backend.events,[]);self.assertTrue(f.raw.cancel.is_set())
        self.assertEqual(f.scope.budget['consumable_reserved']['repair'],1)

    def test_pending_timeout_and_used_name_budget_prevent_blind_retry(self):
        f=self.fixture();f.gate.authorize_consumable(self.action(),f.world,f.frame);f.io.key_pulse('t')
        self.advance(f,2,100.5)
        self.assertEqual(f.gate.consumable_acknowledgments,[])
        self.advance(f,3,103.5)
        self.assertEqual(f.gate.consumable_pending['repair']['state'],'ack_timeout')
        f.decision['world']=f.world
        f.proposal.update(sourceSequence=3,issuedAt=103.5,expiresAt=105.5)
        f.decision['weapon_preparation']['orders'][0]['expires_at']=105.5
        f.gate.accept(f.decision)
        with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(self.action(),f.world,f.frame)
        self.assertEqual(f.backend.events,[('key_down','t'),('key_up','t')])

    def test_scoped_support_ack_uses_same_strict_binding(self):
        f=self.fixture();support=BattleSupport(allowed_kinds={'consumable'},allowed_consumable_names={'repair'})
        support.update(f.world,f.frame,0.)
        action=self.action();f.gate.authorize_consumable(action,f.world,f.frame);f.io.key_pulse('t')
        support.submitted(action,f.world,.06)
        world,frame=self.advance(f,2,100.5,state=3,charges=3)
        for row in frame['components']['global']['battleConsumable']:
            if 'RegenCrew' in row['data']['ident']:row['data']['state']=4
        self.assertEqual(support.update(world,frame,.5),[])
        world,frame=self.advance(f,3,101.,state=3,charges=3)
        events=support.update(world,frame,1.)
        self.assertTrue(events[0]['confirmed']);self.assertFalse(events[0]['effect_verified'])

    def test_full_profile_is_explicit_and_does_not_expand_consumable_limits_or_leases(self):
        f=self.fixture()
        kwargs=dict(capture_id='full-test',session=f.world.source_session,battle_serial=f.world.battle_serial,
            build='13699633',own_parameter_id=4074714928,own_entity_id=f.world.own_id,map_name=f.world.map_name,
            start_monotonic=50.,duration_seconds=600,allowed_actions=('navigation','fire','consumable'),
            fire_modes=('salvo',),max_navigation_inputs=600,max_fire_events=20,max_clicks=40,
            consumable_limits={'repair':1},profile=FULL,capture_purpose=FULL)
        scope=BoundedTrainingScope(**kwargs)
        frame=copy.deepcopy(f.frame);frame['probe_sampling']['capture_limits']={'id':'full-test','purpose':FULL,'wall_seconds':900,'samples':1800}
        world=self.world(frame);scope.observe(world,frame,now_game=100.,now_monotonic=50.)
        lease=scope.lease(f.proposal,world,frame,now_game=100.,now_monotonic=50.)
        self.assertEqual(lease.effective_expires_at,101.5)
        self.assertEqual(scope.budget['limits']['navigation_inputs'],600)
        frame['probe_sampling']['capture_limits']['purpose']='moving_aim_lab'
        with self.assertRaises(ValueError):scope.observe(world,frame,now_game=100.,now_monotonic=50.)
        for change in ({'profile':None,'capture_purpose':None},{'capture_purpose':'moving_aim_lab'},
                       {'consumable_limits':{'repair':5}},{'consumable_limits':{'hydro':4}}):
            with self.subTest(change=change),self.assertRaises(ValueError):BoundedTrainingScope(**dict(kwargs,**change))


if __name__=='__main__':unittest.main()
