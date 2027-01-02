"""Only synthetic command observations and a fake backend; no active desktop."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
import json

from tests.controls_fixture import table,proof,state
from tests.test_windows_input import Clock,FakeBackend
from wows_autopilot.battle_keys import (BattleKeys,UnboundControls,preflight,
    resolve,commands_for,schema,check_before_queue)
from wows_autopilot.ship_identity import (MARCEAU,SCHLIEFFEN,IPIRANGA,BARBIANO,
    KLEBER,PORT_SHIPS,DELNY,NAPOLI)
from wows_autopilot.consumable_keys import observed_control
from wows_autopilot.windows_input import BoundedInput

ROOT=Path(__file__).resolve().parents[1]


def frame(pid,profile):
    return dict(own_ship={'parameter_binding':{'parameter_id':pid}},
                components={'battle_controls':profile})


def fake(pid=MARCEAU,**keys):
    obs=table(**keys)
    clock=Clock();backend=FakeBackend()
    io=BoundedInput(backend,lambda:clock.now,clock.sleep)
    io.battle_keys=BattleKeys(proof(pid,obs),pid)
    io.battle_keys.observe(frame(pid,obs))
    return io,backend.events


class ClientControls(TestCase):
    def test_all_registered_roles_both_modes_and_context_bound_special_commands(self):
        layout=table()
        check=preflight(state(layout),[dict(mode=1,ship_choice=0),dict(mode=2,ship_choice=0)])
        self.assertEqual(set(check['ships']),set(PORT_SHIPS))
        for pid in PORT_SHIPS:
            verified=BattleKeys(check,pid)
            verified.observe(frame(pid,layout))
            self.assertEqual(set(verified.selected),set(commands_for(pid)))
        self.assertIn('switch_fire',resolve(layout,BARBIANO,45))
        self.assertNotIn('instruction',resolve(layout,BARBIANO,45))
        self.assertIn('instruction',resolve(layout,IPIRANGA,45))
        self.assertNotIn('switch_fire',resolve(layout,IPIRANGA,45))
        self.assertNotIn('launcher',resolve(layout,BARBIANO,45))
        self.assertIn('launcher',resolve(layout,DELNY,45))
        self.assertNotIn('secondary',resolve(layout,MARCEAU,45))
        self.assertIn('depth',resolve(layout,KLEBER,45))

    def test_before_queue_rejects_missing_conflicting_or_wrong_context(self):
        for change in (dict(scope=None),dict(increase_speed='s'),dict(lock='insert'),
                       dict(zoom_out='not_a_key'),dict(shoot='escape'),dict(shoot='f12')):
            with self.assertRaises(UnboundControls):proof(MARCEAU,table(**change))
        cards=[dict(mode=1,ship_choice=20)]
        with self.assertRaises(UnboundControls):preflight(state(toggle_vk=255),cards)
        fallback=preflight(state(table(shoot=['f12','b'])),cards)
        self.assertEqual(BattleKeys(fallback,MARCEAU).selected['shoot'].key,'b')
        sample=table()
        sample['commands']['CMD_FIXING_TARGET_POSITION'][0][-1]='replay'
        with self.assertRaises(UnboundControls):proof(MARCEAU,sample)
        sample=table()
        sample['commands']['CRUISE_ANGLE_RIGHT'][0][-2]=4
        with self.assertRaises(UnboundControls):proof(MARCEAU,sample)
        with self.assertRaises(UnboundControls):preflight({'session':'legacy'},[dict(mode=1,ship_choice=20)])
        s=state(table(increase_speed=['s','i'],lock=['insert','b']))
        resolved=resolve(s['battle_controls'],MARCEAU,45)
        self.assertEqual((resolved['lock'].key,resolved['increase_speed'].key),('b','i'))
        cards=[dict(mode=1,ship_choice=20)]
        expected=preflight(s,cards)
        with patch('wows_autopilot.battle_keys.read_port',return_value=s):
            check_before_queue(Path('.'),expected,cards[0])
        with patch('wows_autopilot.battle_keys.read_port',return_value=state(table())):
            with self.assertRaises(UnboundControls):check_before_queue(Path('.'),expected,cards[0])

    def test_port_step_controls_round_trip_through_every_eligible_battle_identity(self):
        from tests import test_daily_duty as duty
        from wows_autopilot.duty_plan import allowed_ship
        from wows_autopilot.ship_identity import SHIP_CHOICES
        duty.BindingTests.setUpClass()
        verified=[]
        for pid in PORT_SHIPS:
            for mode in (duty.ASYM,duty.COOP):
                if not allowed_ship(pid,mode):continue
                with self.subTest(ship=pid,mode=mode):
                    host,f=duty.BindingTests().fixture(mode,SHIP_CHOICES.index(pid))
                    layout=table(increase_speed='s',decrease_speed='w',scope='b',
                                 zoom_in='n',zoom_out='m',launcher='v',ammo_1='0')
                    # Use the captured consumable slot codes and put other
                    # synthetic keys in a separate engine-code range.
                    commands=layout['commands']
                    for rows in commands.values():
                        for row in rows:row[1]+=300
                    for item in f.frame['components']['global']['battleConsumable']:
                        ui=item['data']
                        for b in ui['command_binding']['keys']:
                            commands[ui['cmd_name']][b['index']]=[b[k] for k in
                                ('index','code','key','mods','context')]
                    f.frame['components']['battle_controls']=layout
                    f.stage['control_preflight']=preflight(state(layout),[f.stage['duty_step']])
                    plan=host.bind(f)
                    self.assertEqual(plan['control_preflight']['ships'],[pid])
                    self.assertNotIn('toggle',layout)
                    verified.append((pid,mode))
        self.assertEqual(len(verified),45)

    def test_manual_step_is_identified_before_checking_or_writing_anything(self):
        from tools import prepare_asymmetric_battle as prepare
        from wows_autopilot.duty_plan import step_at
        import os
        from tempfile import TemporaryDirectory
        selected=step_at([dict(ship_choice=20,count=1,mode=1)],0)
        args=NS(deploy=True,authorized_capture=True,take_over=False,auto_queue=False,
                seconds=30,shots=1,fire_mode='salvo',no_secondary=True,no_consumables=False)
        with TemporaryDirectory() as directory, patch.dict(os.environ,WOWS_AUTO_TASK='0'), \
                patch.object(prepare,'ROOT',Path(directory)),patch.object(prepare.host,'SOURCE',Path(directory)), \
                patch.object(prepare.host,'read',return_value={}), \
                patch('wows_autopilot.battle_keys.read_port',return_value=state(table(instruction=None))) as read, \
                patch.object(prepare.host,'next_battle_fields',side_effect=RuntimeError('stop before deployment')) as stop:
            with self.assertRaisesRegex(RuntimeError,'stop before deployment'):
                prepare.stage(args,requested_step=selected)
            stop.assert_called_once()
            read.return_value=state(table(scope=None))
            with self.assertRaisesRegex(UnboundControls,'望远镜'):prepare.stage(args,requested_step=selected)
            stop.assert_called_once()
            args.auto_queue=True
            with self.assertRaisesRegex(ValueError,'manual queue'):prepare.stage(args,requested_step=selected)
            self.assertEqual(list(Path(directory).iterdir()),[])

    def test_logical_axes_remain_independent_when_swapped(self):
        io,events=fake(increase_speed='s',decrease_speed='w',rudder_port='e',rudder_starboard='q')
        before=[];after=[]
        io.helm_pulses(['w','q'],before.append,after.append)
        self.assertEqual(before,['w','q'])
        self.assertEqual(after,before)
        self.assertEqual(events,[('key_down','s'),('key_down','e'),('key_up','e'),('key_up','s')])
        io.key_pulse('s')
        self.assertEqual(events[-2:],[('key_down','w'),('key_up','w')])

    def test_remapped_weapons_zoom_shoot_and_cursor_are_independent(self):
        io,events=fake(NAPOLI,ammo_1='3',launcher='1',scope='v',lock='j',secondary='z',
                       shoot='leftmouse',cursor='lshift',select_marker='rightmouse',
                       zoom_out='k',zoom_in='l')
        for logical in ('shift','x','3','1','p'):io.key_pulse(logical)
        io.scope_notch(-1,before_send=lambda:None)
        io.scope_notch(1,before_send=lambda:None)
        self.assertEqual([e[1] for e in events if e[0]=='key_down'],['v','j','1','3','z','k','l'])
        events.clear()
        io.click((58,71),ctrl=True)
        self.assertEqual(events,[('key_down','lshift'),('move_absolute',58,71),('mouse_down','right'),
                                 ('mouse_up','right'),('key_up','lshift')])
        events.clear()
        receipt=io.double_click()
        self.assertEqual(events,[('mouse_down','left'),('mouse_up','left')]*2)
        self.assertEqual(receipt['completed_clicks'],2)

    def test_native_salvo_alias_keeps_the_real_shoot_double_click(self):
        layout=table()
        for cmd in ('CMD_SHOOT','CMD_SHOOT_SALVO'):
            layout['commands'][cmd]=[[0,256,'leftmouse',0,'ship'],[1,197,None,0,'ship']]
        for pid in PORT_SHIPS:
            self.assertNotIn('salvo',resolve(layout,pid,45))
        io,events=fake(shoot='leftmouse',salvo='leftmouse')
        self.assertEqual(io.double_click()['completed_clicks'],2)
        self.assertEqual(events,[('mouse_down','left'),('mouse_up','left')]*2)
        io,events=fake(shoot='b',salvo=['b','mouse4'])
        self.assertTrue(io.double_click()['native_salvo'])
        self.assertEqual(events,[('mouse_down','x2'),('mouse_up','x2')])

    def test_dedicated_salvo_does_not_double_activate_or_replace_single_launcher(self):
        io,events=fake(shoot='b',salvo='mouse3')
        checks=[]
        receipt=io.double_click(before_press=lambda:checks.append(True))
        self.assertTrue(receipt['native_salvo'])
        self.assertEqual(receipt['completed_clicks'],1)
        self.assertEqual(checks,[True])
        self.assertEqual(events,[('mouse_down','x1'),('mouse_up','x1')])
        io.click(before_press=lambda:None)
        self.assertEqual(events[-2:],[('key_down','b'),('key_up','b')])

    def test_release_stays_on_down_button_after_rebind(self):
        io,events=fake(increase_speed='b')
        layout=io.battle_keys
        layout.send(io.backend,'key_down','w')
        layout.observe(frame(MARCEAU,table(increase_speed='n')))
        layout.send(io.backend,'key_up','w')
        io.key_pulse('w')
        self.assertEqual(events,[('key_down','b'),('key_up','b'),('key_down','n'),('key_up','n')])
        self.assertEqual(layout.revision,1)
        with self.assertRaises(UnboundControls):layout.observe(frame(MARCEAU,None))
        with self.assertRaises(UnboundControls):io.key_pulse('w')
        self.assertEqual(len(events),4)

    def test_moved_helm_key_can_be_used_by_consumable_only_after_full_validation(self):
        raw=table(increase_speed='b',consumable_1='w')
        i,code,key,mods,ctx=raw['commands']['CMD_CONSUMABLE_1'][0]
        ui=dict(cmd_name='CMD_CONSUMABLE_1',command_binding=dict(state='observed',command_id=42,
            keys=[dict(index=i,code=code,key=key,mods=mods,context=ctx,entity_id=7)]))
        control,_=observed_control(ui,[ui],frame=frame(MARCEAU,raw))
        self.assertEqual(control['key'],'w')
        self.assertIsNone(observed_control(ui,[ui])[0])
        io,events=fake(increase_speed='b',consumable_1='w')
        io.observed_pulse(control,.04,before_press=lambda:None)
        self.assertEqual(events,[('key_down','w'),('key_up','w')])
        with self.assertRaises(UnboundControls):
            io.observed_pulse(dict(control,key='f'),.04,before_press=lambda:None)

    def test_hand_off_key_and_alternate_survive_into_the_live_view_only(self):
        obs=table(ammo_1='v',consumable_1=['insert','b'])
        io,events=fake(ammo_1='v',consumable_1=['insert','b'])
        row=obs['commands']['CMD_CONSUMABLE_1']
        native=frame(MARCEAU,obs)
        current=io.battle_keys.control_view(native)
        self.assertNotIn('toggle',native['components']['battle_controls'])
        self.assertEqual(current['components']['battle_controls']['toggle'],45)
        io.battle_keys.observe(current)
        ui=dict(cmd_name='CMD_CONSUMABLE_1',command_binding=dict(state='observed',command_id=4,
            keys=[dict(index=i,code=code,key=key,mods=mods,context=ctx,entity_id=7+i)
                  for i,code,key,mods,ctx in row]))
        ctrl,reason=observed_control(ui,[ui],frame=current)
        self.assertIsNone(reason)
        self.assertEqual(ctrl['index'],1)
        io.observed_pulse(ctrl,.04,before_press=lambda:None)
        self.assertEqual(events,[('key_down','b'),('key_up','b')])

    def test_he_uses_the_client_button_and_reports_physical_key(self):
        from wows_autopilot.training_execution import ScopedTrainingInput,TrainingExecutionGate
        from unittest.mock import Mock
        io,events=fake(ammo_1='v')
        gate=NS(battle_keys=io.battle_keys,world=NS(sequence=1),frame=frame(MARCEAU,table(ammo_1='v')),
                require=Mock(),reserve=Mock(return_value={}),lease=NS(source_sequence=1,target_id=45),
                times=lambda:{},input_events=[])
        gate.recorded_input=lambda *a,**kw:TrainingExecutionGate.recorded_input(gate,*a,**kw)
        scoped=ScopedTrainingInput(gate,io)
        io.operator_control=NS(toggle_vk=ord('1'))
        self.assertFalse(scoped._he_key_conflict())
        io.operator_control.toggle_vk=ord('V')
        self.assertTrue(scoped._he_key_conflict())
        io.operator_control=None
        with patch('wows_autopilot.main_ammunition.selected_shell',return_value='AP'):
            scoped.select_main_he(1)
        self.assertEqual(events,[('key_down','v'),('key_up','v')])
        event,=gate.input_events
        self.assertEqual((event['key'],event['physical_key'],event['action_name']),('1','v','ammo_1'))

    def test_client_side_readers_capture_the_same_declared_physical_commands(self):
        code=(ROOT/'sandbox/AutoTask/Main.py').read_text(encoding='utf8')
        tree=ast.parse(code)
        tree.body=[n for n in tree.body if
             isinstance(n,ast.Assign) and n.targets[0].id in ('SHIP_COMMANDS','BATTLE_KEY_LABELS') or
             isinstance(n,ast.FunctionDef) and n.name in ('ship_commands','control_labels')]
        scope={}
        exec(compile(tree,'AutoTask','exec'),scope)
        keys=table(increase_speed='b',scope='lshift',shoot='rightmouse')['commands']
        cc=NS(commandMappingCommandName='name',commandMappingKey='key',commandKeyList='list')
        entities=[];commands=[];names={}
        class Entity(dict):pass
        for command,entries in keys.items():
            ids=[]
            for i,number,label,mods,ctx in entries:
                k=Entity(key=NS(keyId=number,mods=mods,context=ctx));k.id=900+len(entities)
                entities.append(k);ids.append(k.id);names['KEY_'+label.upper()]=number
            commands.append(Entity(name=NS(commandName=command),list=NS(list=ids)))
        data=dict(commandMappingKey=entities,commandMappingCommandName=commands)
        raw=scope['ship_commands'](data.get,cc,scope['control_labels'](NS(**names)))
        self.assertEqual(raw['commands'],keys)
        self.assertEqual(set(scope['SHIP_COMMANDS']),{q[0] for q in schema()['actions'].values()})
        probe=(ROOT/'sandbox/TelemetryProbe/Main.py').read_text(encoding='utf8')
        self.assertIn(code[code.index('SHIP_COMMANDS ='):code.index('def ship_commands')],probe)
        self.assertLess(len(json.dumps(raw)),8192)
        import sys,tempfile
        from tests.test_telemetry_probe import TelemetryProbeTests
        for ix,c in enumerate(commands):
            c['command']=NS(id=300+ix)
            c.id=2000+ix
        cc.commandMappingCommand='command'
        cc.battleConsumable='battleConsumable'
        data['battleConsumable']=[]
        hub=NS(getEntityCollections=lambda k:data.get(k,[]))
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules,Keys=NS(**names)):
            live=TelemetryProbeTests().load(directory,data_hub=hub,components=cc)
            live['CAPTURE_LIMITS'][0]=None
            self.assertNotIn('battle_controls',live['structured_components']([]))
            live['CAPTURE_LIMITS'][0]={'purpose':'asymmetric_battle'}
            current=live['structured_components']([])['battle_controls']
            self.assertEqual(current,raw)
            for pid in PORT_SHIPS:
                ports=BattleKeys(proof(pid,raw),pid)
                ports.observe(frame(pid,current))
                self.assertTrue(ports.checked)
