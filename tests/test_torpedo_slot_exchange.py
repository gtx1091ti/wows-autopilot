from pathlib import Path
import copy,json,unittest
from wows_autopilot.torpedo_slot_exchange import TorpedoSlotExchange


class SlotExchangeTests(unittest.TestCase):
    def setUp(self):
        folder=Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/torpedo-training-controller-F'
        self.frames={v['sequence']:v for v in map(json.loads,(folder/'paired-source-frames.jsonl').read_bytes().splitlines())}
        self.exchange=TorpedoSlotExchange()
        self.keys=[]

    def step(self,n,target='yamato',frame=None):
        f=frame or self.frames[n]
        return self.exchange.advance(f,f['game_clock'],target,self.keys.append)

    def test_actual_switch_and_return(self):
        for n in range(9,22):self.step(n,'yamato' if n<19 else None)
        self.assertEqual(self.exchange.phase,'completed')
        self.assertEqual(self.keys,['3','2'])

    def test_cancel_during_switch_ignores_duplicate_frames(self):
        for n in (9,9,10,10,11):
            self.step(n,'yamato' if n==9 else None)
        self.assertEqual(self.keys,['3','2'])
        self.assertEqual(self.exchange.phase,'waiting_main')

    def test_slot_owner_preserves_helm_and_all_consumable_dispatch(self):
        from unittest.mock import Mock
        from types import SimpleNamespace as NS
        from wows_autopilot.combat_loop import CombatLoop
        controller = object.__new__(CombatLoop)
        controller.independent_controls = True
        controller._refresh_support_budget = Mock()
        controller.support = NS(allowed_kinds={'consumable','secondary_lock'},
                                allowed_consumable_names={'damage_control','repair','hydro'})
        scope = NS(allowed_actions={'navigation','consumable','secondary_lock','camera'},
                   budget={'reserved':{'navigation_inputs':0,'secondary_locks':0},
                           'limits':{'navigation_inputs':4,'secondary_locks':1}})
        controller.training_gate = NS(scope=scope,clock=lambda:10.,current=lambda _:True)
        controller._execute_one = Mock(return_value=None)
        decision = {'view_action':{'kind':'camera_track'}}
        controller.execute(decision,Mock(),10.,resource_only='non_view')
        calls = [call.kwargs['resource'] for call in controller._execute_one.call_args_list]
        self.assertEqual(calls,['navigation','damage_control','repair','hydro'])
        controller._execute_one.reset_mock()
        controller.execute(decision,Mock(),10.)
        calls = [call.kwargs['resource'] for call in controller._execute_one.call_args_list]
        self.assertEqual(calls,['navigation','damage_control','repair','hydro','secondary_lock','camera'])

    def test_foreign_context_or_stop_cannot_issue_return(self):
        self.step(9)
        foreign=copy.deepcopy(self.frames[10]);foreign['battle_serial']+=1
        self.assertEqual(self.step(10,None,foreign),'context_changed')
        self.exchange.stop()
        self.assertEqual(self.step(11,None),'operator_stop')
        self.assertEqual(self.keys,['3'])

    def test_timeout_waits_for_matching_view_and_original_selection(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        rt=object.__new__(CombatRuntime)
        rt.slot_trial=self.exchange
        self.step(9)
        self.step(10,None)
        rt.frame=copy.deepcopy(self.frames[21])
        ammo=rt.frame['own_ship']['fire_control']['selected_ammo_ids']
        original=ammo.pop('main')
        self.assertEqual(self.step(21,None,rt.frame),'unconfirmed')
        self.assertTrue(rt._slot_owns_view())
        ammo['main']=4172268336
        self.assertTrue(rt._slot_owns_view())
        ammo['main']=original
        rt.frame['battle_serial']+=1
        self.assertTrue(rt._slot_owns_view())
        rt.frame=self.frames[21]
        self.assertFalse(rt._slot_owns_view())
        self.assertEqual(self.keys,['3','2'])

    def test_lost_ack_does_not_repeat_slot_key(self):
        self.step(9)
        for n in range(10,19):
            f=copy.deepcopy(self.frames[n])
            f['components']['global']['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
            self.step(n,frame=f)
        self.assertEqual(self.exchange.phase,'unconfirmed')
        self.assertEqual(self.keys,['3'])
    
    def test_late_entry_and_return_only_restore_once(self):
        self.step(9)
        for n in range(10,16):
            f=copy.deepcopy(self.frames[n])
            f['components']['global']['selfVehicle'][0]['data']['weapon_controller']['selectedWeapon']=0
            self.step(n,None,frame=f)
        self.assertEqual(self.exchange.phase,'unconfirmed')
        self.assertEqual(self.step(16),'waiting_main')
        self.assertEqual(self.keys,['3','2'])
        later=copy.deepcopy(self.frames[19])
        later['game_clock']+=2
        self.assertEqual(self.step(19,None,frame=later),'unconfirmed')
        returned=copy.deepcopy(self.frames[21])
        returned['game_clock']+=2
        self.assertEqual(self.step(21,None,frame=returned),'completed')
        self.assertEqual(self.keys,['3','2'])

    def test_duplicate_cancellation_is_ignored_and_operator_stop_is_terminal(self):
        self.step(9)
        self.step(9,None)
        self.assertEqual(self.step(10),'torpedo_selected')
        self.exchange.stop()
        later=copy.deepcopy(self.frames[11])
        later['battle_serial']+=1
        self.assertEqual(self.step(11,None,later),'operator_stop')
        self.assertEqual(self.keys,['3'])
    
    def test_focus_pause_restores_slot_before_releasing_view(self):
        from unittest.mock import Mock,patch
        from types import SimpleNamespace
        from wows_autopilot.combat_runtime import CombatRuntime
        self.step(9,target='7')
        self.step(10,target='7')
        rt=object.__new__(CombatRuntime)
        rt.slot_trial=self.exchange
        rt.closed=False
        rt._own_input=Mock()
        rt._select_observation=Mock()
        rt.actor=Mock()
        rt.acquisition=Mock()
        rt.exchange=SimpleNamespace(pending=None)
        cycle=rt.torpedo_cycle=Mock()
        rt.events=[]
        rt.decision={'focus_id':7}
        io=Mock()
        io.advance_torpedo_slot.side_effect=lambda ex,target:ex.advance(
            rt.frame,rt.frame['game_clock'],target,self.keys.append)
        rt.suspend_inputs(io,'waiting for game focus')
        io.release_all.assert_called_once()
        with patch('wows_autopilot.combat_runtime.current_torpedo_options',return_value=None):
            for seq,busy in ((11,True),(21,False)):
                rt.frame=self.frames[seq]
                rt.world=SimpleNamespace(sequence=seq)
                rt._advance_slot_trial(io,{},rt.frame['game_clock'])
                self.assertEqual(rt._slot_owns_view(),busy)
        cycle.update.assert_not_called()
        self.assertEqual(self.keys,['3','2'])
        # Repeatable: the completed handoff is replaced by a fresh idle one.
        self.assertIsNot(rt.slot_trial,self.exchange)
        self.assertEqual(rt.slot_trial.phase,'idle')

    def test_runtime_keeps_slot_owner_until_return_and_resets_main_acquisition(self):
        from unittest.mock import Mock, patch
        from types import SimpleNamespace
        from wows_autopilot.combat_runtime import CombatRuntime
        rt=object.__new__(CombatRuntime)
        rt.actor=Mock();rt.acquisition=Mock();rt.exchange=SimpleNamespace(pending='old')
        rt.slot_trial=self.exchange;rt.events=[];rt.mode='scope';rt.target_context='old'
        rt.decision={'focus_id':None}
        def pulse(exchange,target):
            return exchange.advance(rt.frame,rt.frame['game_clock'],target,self.keys.append)
        io=SimpleNamespace(advance_torpedo_slot=pulse)
        busy=[]
        with patch('wows_autopilot.combat_runtime.current_torpedo_options',return_value={'options':[{'target':'7'}]}):
            for n in (9,10,11,21):
                rt.world=SimpleNamespace(sequence=n);rt.frame=self.frames[n]
                # The torpedo target is the strategy target, not the main fire target (focus_id).
                rt._advance_slot_trial(io,{'strategy':{'focus':'7'}},rt.frame['game_clock'])
                busy.append(rt._slot_owns_view())
        self.assertEqual(self.keys,['3','2'])
        self.assertEqual(busy,[True,True,True,False])
        self.assertIsNone(rt.target_context)
        self.assertIsNone(rt.exchange.pending)
        self.assertEqual(rt.acquisition.reset.call_count,2)
        self.assertEqual([e['phase'] for e in rt.events if e['kind']=='torpedo_slot_trial'],
                         ['waiting_torpedo','torpedo_selected','waiting_main','completed'])
        self.assertEqual(sum(e['kind']=='torpedo_mode_exit' for e in rt.events),1)

    def test_cached_plan_can_receive_slot_ack_but_cannot_start_switch(self):
        from unittest.mock import Mock
        from wows_autopilot.training_execution import ScopedTrainingInput
        gate, raw = Mock(), Mock()
        io = ScopedTrainingInput(gate, raw)
        frame = self.frames[10]
        gate.frame = frame
        now = frame['game_clock']
        gate.times.return_value = {'now_game': now}
        enemy = {'uiId': 77, 'teamId': 1-frame['own_ship']['teamId'], 'alive': 1}
        frame['visible_ships'] = [enemy]
        frame['components']['visible_entities']['77'] = {'distance': {'distanceToShip': 3.9}}
        proposal = dict(battleId=frame['session']+'/'+str(frame['battle_serial']),
                        sourceSequence=9, issuedAt=now-.5, expiresAt=now+1,
                        strategy={'torpedoAttackCandidates':['77']})
        gate.decision = {'foundation': {'proposal': proposal}}
        self.assertEqual(io.advance_torpedo_slot(self.exchange, 77), 'idle')
        raw.key_pulse.assert_not_called()
        for distance, expected in [(3.9, 'torpedo_selected'), (4.1, 'waiting_main')]:
            exchange = TorpedoSlotExchange()
            exchange.advance(self.frames[9], self.frames[9]['game_clock'], '77', self.keys.append)
            frame['components']['visible_entities']['77']['distance']['distanceToShip'] = distance
            self.assertEqual(io.advance_torpedo_slot(exchange, 77), expected)
        self.assertEqual(raw.key_pulse.call_count, 1)
        self.assertEqual(raw.key_pulse.call_args.args[0], '2')
