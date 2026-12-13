"""Only recording backends. No client input during offline checks."""
from datetime import datetime,timezone
import json,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from tools.run_director_training import TerminalView
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_terminal import BattleEndTransitionGuard
from wows_autopilot.world_state import WorldBuilder

ROOT=Path(__file__).resolve().parents[1]
GREECE=ROOT/'evidence/telemetry/trials/asymmetric-battle-20261212T100137888197Z'


def camera_frame(n=15,**overrides):
    cam=dict(observing=False,observedShipId=42,isTactical=False,isAnimating=False,isBinocular=True)
    cam.update(overrides)
    return dict(sequence=n,battle_started=True,own_ship={'status':{'vehicle_id':42}},
                components={'global':{'camera':[{'data':cam}]}})


class TerminalViewTest(unittest.TestCase):
    def setUp(self):
        self.view=TerminalView()
        self.runtime=NS(input_handoff=None,_own_view=CombatRuntime._own_view)
        self.gate=Mock(input_events=[])
        self.io=Mock()
        self.events=[]

    def step(self,n=15,*,complete=True,active=True,age=.1,**cam):
        self.view.observe(dict(hold_inputs=True,roster_eliminated=complete,source_sequence=n,roster_count=12),
            self.runtime,self.gate,self.io,NS(sequence=n,game_clock=n),camera_frame(n,**cam),
            n+age,n+age,lambda:active,self.events.append)

    def test_skip_ambiguous_or_expired_input(self):
        self.step(1,complete=False)
        self.step(2,active=False)
        self.step(3,age=.7)
        self.step(4,observing=True)
        self.step(5,isAnimating=True)
        self.step(6,isTactical=True)
        self.step(7,observedShipId=43)
        self.step(8,isBinocular=None)
        self.runtime.input_handoff={'reason':'manual'}
        self.step(9)
        self.runtime.input_handoff=None
        self.gate.current.return_value=False
        self.step(10)
        self.io.key_pulse.assert_not_called()

    def test_no_toggle_when_already_wide(self):
        self.step(isBinocular=False)
        self.step(16)
        self.io.key_pulse.assert_not_called()
        self.assertEqual(self.events[-1]['state'],'already_wide')

    def test_one_pulse_and_confirm_after_animation(self):
        self.step();self.step()
        self.step(16,isAnimating=True);self.step(17)
        self.step(18,isBinocular=False)
        self.io.key_pulse.assert_called_once_with('shift')
        self.assertEqual([e['state'] for e in self.events],['requested_wide','confirmed_wide'])

    def test_pending_shift_waits_for_observation(self):
        self.gate.input_events=[dict(kind='camera_key',key='shift',now_game=14.9)]
        self.step();self.step(16,isBinocular=False)
        self.io.key_pulse.assert_not_called()

    def test_partial_insertion_is_never_retried(self):
        self.io.key_pulse.side_effect=RuntimeError('ambiguous press')
        with self.assertRaises(RuntimeError):self.step()
        self.step(16)
        self.io.key_pulse.assert_called_once()

    @unittest.skipUnless((GREECE/'director-frames.jsonl').exists(),'requires archived Greece battle')
    def test_greece_real_roster_and_scope_684_vs_783(self):
        plan=json.loads((GREECE/'director-plan.json').read_bytes())
        with (GREECE/'director-training.jsonl').open('rb') as f:
            event=next(json.loads(l) for l in f if b'"kind": "director_strategy"' in l[:80]
                       and json.loads(l)['proposal']['sourceSequence']==782)
        builder=WorldBuilder()
        guard=None
        hold={}
        with (GREECE/'director-frames.jsonl').open('rb') as fp:
            for l in fp:
                frame=json.loads(l)
                world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
                t=world.game_clock
                if guard is None:
                    guard=BattleEndTransitionGuard(GREECE.name,(world.source_session,world.battle_serial))
                lifecycle=guard.observe(world,frame,now_game=t,now_monotonic=t)
                if lifecycle['hold_inputs']:hold[world.sequence]=lifecycle['roster_eliminated']
                if world.sequence==782:
                    own=frame['own_ship']
                    scope=BoundedTrainingScope(capture_id=GREECE.name,session=world.source_session,
                        battle_serial=world.battle_serial,build='13699633',own_parameter_id=own['parameter_binding']['parameter_id'],
                        own_entity_id=own['uiId'],map_name=world.map_name,start_monotonic=0,
                        duration_seconds=1800,allowed_actions=('camera',),profile=plan['training_profile'],
                        capture_purpose=plan['capture_limits']['purpose'],battle_binding=plan['battle_binding'])
                    gate=TrainingExecutionGate(scope,clock=lambda:t)
                    gate.observe(world,frame,t,t)
                    proposal=event['proposal'];order=proposal['execution']['steeringProposal']
                    gate.accept(dict(foundation=dict(proposal=proposal),focus_id=event['focus_id'],
                                navigation=dict(control=dict(telegraph=order['gear'],rudder=order['rudder']))))
                    raw=Mock();io=gate.wrap(raw)
                elif world.sequence>782:
                    self.view.observe(lifecycle,self.runtime,gate,io,world,frame,t,t,lambda:True,self.events.append)
        self.assertFalse(hold[684])
        self.assertTrue(hold[783])
        raw.key_pulse.assert_called_once_with('shift',.06)
        self.assertEqual(gate.input_events[0]['observed_sequence'],783)
        self.assertEqual(self.events[-1]['state'],'requested_wide')

