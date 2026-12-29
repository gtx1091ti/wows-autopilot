"""Native hotkeys, exchanged slots, independent failure and pre-press checks."""
import copy
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import test_consumable_training_execution as fixture
from tests import test_telemetry_probe as probe
from wows_autopilot.battle_support import BattleSupport
from wows_autopilot.consumable_observation import decode_consumable_observation
from wows_autopilot.consumable_budget import observed_consumable_budget
from wows_autopilot.windows_input import InputPreconditionRejected


class ControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ConsumableTrainingExecutionTests.setUpClass()

    def setUp(self):
        self.base=fixture.ConsumableTrainingExecutionTests()
        self.f=self.base.fixture()
        rows=self.f.frame['components']['global']['battleConsumable']
        self.slots={r['data']['index']:r['data'] for r in rows}
        self.repair=self.slots[1]
        self.action=self.base.action()

    def read(self):
        return decode_consumable_observation(self.f.world,self.f.frame,100.,'repair')

    def test_swapped_with_hydro_and_remapped_in_one_frame(self):
        f=self.f
        hydro=self.slots[2]
        for attr in ('index','cmd_name','command_binding'):
            self.repair[attr],hydro[attr]=hydro[attr],self.repair[attr]
        self.repair['command_binding']['keys'][0].update(key='i',code=23)
        self.assertEqual(self.read()['binding']['index'],2)
        support=BattleSupport()
        support.update(f.world,f.frame,0.)
        action=support.propose(f.world,f.frame,{},None,0.,None,resource='repair')
        self.assertEqual((action['name'],action['key']),('repair','i'))
        with self.assertRaises(InputPreconditionRejected):
            f.gate.authorize_consumable(self.action,f.world,f.frame)
        f.gate.authorize_consumable(action,f.world,f.frame)
        with self.assertRaises(ValueError):
            f.io.key_pulse('t')
        f.io.key_pulse('i')
        self.assertEqual(f.backend.events,[('key_down','i'),('key_up','i')])
        self.base.advance(f,2,100.5,state=3,charges=3)
        self.assertTrue(f.gate.consumable_acknowledgments[-1]['confirmed'])

    def test_key_table_unavailable_or_ambiguous_never_falls_back_to_t(self):
        f=self.f
        current=self.repair['command_binding']
        key=current['keys'][0]
        for bad in (None,{},dict(current,keys=[]),dict(current,keys=[dict(key,mods=1)]),
                    dict(current,keys=[dict(key,key='w')]),dict(current,keys=[dict(key,context='replay')]),
                    dict(current,keys=[dict(key,key='y')]),dict(current,keys=[dict(key,entity_id=602)])):
            self.repair['command_binding']=bad
            with self.assertRaises(InputPreconditionRejected):
                f.gate.authorize_consumable(self.action,f.world,f.frame)
            self.assertIsNone(self.read()['key'])
        self.assertEqual(f.backend.events,[])

    def test_rebind_and_foreign_command_are_not_silent(self):
        f=self.f
        support=BattleSupport()
        support.update(f.world,f.frame,0)
        self.repair['cmd_name']='CMD_SHOOT'
        self.assertIsNone(self.read()['key'])
        from dataclasses import replace
        change=support.update(replace(f.world,sequence=f.world.sequence+1),f.frame,.1)
        self.assertEqual((change[0]['previous'],change[0]['key']),('t',None))
        self.assertFalse(change[0]['input_sent'])
        self.assertEqual(support.update(replace(f.world,sequence=f.world.sequence+2),f.frame,.2),[])
        self.repair['cmd_name']='CMD_CONSUMABLE_1'
        self.repair['command_binding']['keys'][0].update(key='i',code=23)
        self.assertEqual(support.update(replace(f.world,sequence=f.world.sequence+3),f.frame,.3)[0]['key'],'i')

    def test_secondary_key_and_command_changed_before_press(self):
        f=self.f
        key=self.repair['command_binding']['keys'][0]
        key.update(index=1,key='u',code=22)
        f.gate.authorize_consumable(dict(self.action,key='u'),f.world,f.frame)
        key['entity_id']+=50
        with self.assertRaises(InputPreconditionRejected):
            f.io.key_pulse('u')
        self.assertEqual(f.backend.events,[])

    def test_takeover_key_conflict(self):
        f=self.f
        self.repair['command_binding']['keys'][0].update(key='o',code=24)
        f.raw.operator_control=NS(toggle_vk=ord('O'),ownership=lambda:(False,f.raw.operator_epoch))
        f.gate.authorize_consumable(dict(self.action,key='o'),f.world,f.frame)
        with self.assertRaises(InputPreconditionRejected):
            f.io.key_pulse('o')
        self.assertEqual(f.backend.events,[])

    def test_absent_hydro_has_zero_budget_and_cannot_mask_disagreement(self):
        f=self.f
        f.frame['own_ship']['consumables']=[c for c in f.frame['own_ship']['consumables'] if 'Sonar' not in c['icon']]
        def budget():return observed_consumable_budget(f.world,f.frame,fixture.FULL,enabled=True)
        with self.assertRaisesRegex(ValueError,'dual-source'):budget()
        rows=f.frame['components']['global']['battleConsumable']
        rows[:]=[r for r in rows if r['data']['index']!=2]
        limits,proof=budget()
        self.assertEqual(limits,dict(hydro=0,damage_control=5,repair=4))
        self.assertEqual(proof['hydro']['reason'],'consumable_not_equipped')

    def test_probe_follows_slot_command_and_current_key_not_collection_position(self):
        class Entity(dict):
            def __init__(self,id,**attrs):
                self.id=id
                super().__init__(attrs)
        commands=[Entity(3,commandMappingCommandName=NS(commandName='USE_SLOT_3'),
                         commandMappingCommand=NS(id=87),commandKeyList=NS(list=[23,17]))]
        keys=[Entity(17,commandMappingKey=NS(context='battle',keyId=20,mods=0)),
              Entity(23,commandMappingKey=NS(context='battle',keyId=23,mods=0))]
        sources={'commandMappingCommandName':commands,'commandMappingKey':keys}
        api=NS(getEntityCollections=lambda name:sources.get(name,[]))
        names='commandMappingCommand commandMappingCommandName commandMappingKey commandKeyList battleConsumable'
        cc=NS(**{name:name for name in names.split()})
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules,Keys=NS(KEY_I=23,KEY_T=20)):
            scope=probe.TelemetryProbeTests().load(directory,data_hub=api,components=cc)
            slot=Entity(18,battleConsumable=NS(viewData={'cmdName':'USE_SLOT_3'}))
            data=scope['component_data'](slot,'battleConsumable',[])
            row=dict(entity_id=18,data=data)
            scope['bind_consumable_commands']([row])
            self.assertEqual([key['key'] for key in data['command_binding']['keys']],['i','t'])
            commands[0]['commandKeyList'].list=[0,17]
            scope['bind_consumable_commands']([row])
            self.assertEqual(data['command_binding']['keys'][0]['index'],1)
            self.assertEqual(data['command_binding']['keys'][0]['key'],'t')

    def test_native_infinite_qty_is_strict_json_and_owner_specific(self):
        with tempfile.TemporaryDirectory() as directory:
            scope=probe.TelemetryProbeTests().load(directory)
            item=NS(icon='PCY009_CrashCrewPremium',currentState=0,num=float('inf'),endTime=0.)
            value=scope['consumable_state'](item)
            self.assertEqual(value['num'],-1)
            self.assertEqual(value['amount_source'],'api_positive_infinity')
            __import__('json').dumps(value,allow_nan=False)
            item.num=0
            self.assertEqual(scope['consumable_state'](item)['num'],0)

    def test_current_mobility_filters_out_non_owned_and_duplicate_parameters(self):
        class Entity(dict):
            id=31
        def param(owner,name,speed):
            return Entity(parameter=NS(ownerID=owner,id=name,currentValue=speed,baseValue=30.))
        sources=[param(2,'maxSpeed',60.),param(1,'maxSpeed',33.75),param(1,'rudderTime',8.6),
                 param(1,'artilleryMaxDist',18.)]
        with tempfile.TemporaryDirectory() as directory:
            hub=NS(getEntityCollections=lambda name:sources if name=='parameter' else [])
            scope=probe.TelemetryProbeTests().load(directory,data_hub=hub,components=NS(parameter='parameter'))
            values=scope['own_mobility_parameters'](1)
            self.assertEqual(values['maxSpeed']['currentValue'],33.75)
            self.assertEqual(set(values),{'maxSpeed','rudderTime','artilleryMaxDist'})
            self.assertEqual(values['artilleryMaxDist']['owner'],1)
            sources.append(param(1,'maxSpeed',99.))
            scope['FRAME_COLLECTIONS'].clear()
            self.assertIn('unavailable',scope['own_mobility_parameters'](1)['maxSpeed'])
