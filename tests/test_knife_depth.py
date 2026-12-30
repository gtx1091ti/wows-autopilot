"""Co-op ship-borne depth charge routing and independent key/receipt checks."""
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
import sys
import tempfile

from tests.test_knife_cycle import (Clock, FakeBackend, ROOT, full, nav, info, lens, permitted,
                                    TrainingExecutionGate, BoundedInput, KnifeDirector)
from wows_autopilot.ship_identity import KLEBER_FAMILY, KLEBER_CLR, KLEBER_TE
from tests.test_knife_duty import (KLEBER, MARCEAU, LIBERTAD, boat, sea, contact, mounts, FULL,
                                   OBJECTIVE)
from wows_autopilot.fleet_motion import hull_capsule, catalogue
from tests import test_telemetry_probe as probe
from wows_autopilot.consumable_keys import DEPTH_COMMAND
from wows_autopilot.knife_depth import depth_battery, equipped_for_coop, submarines, drop_gap
from wows_autopilot.knife_geometry import XY
from wows_autopilot.knife_navigation import turn_timing
from wows_autopilot.knife_runtime import KnifeRuntime


ACTIONS=('camera','torpedo_trial','weapon_selection','navigation','depth_charge')
STURDY=4181112784


def setup(pid=KLEBER,dx=.39,dy=.14,velocity=XY(.012,.005),key='g',slot=0):
    model,kit,own=boat(pid)
    head=info(True)
    family=NS(base=NS(equipment=[]),proof=dict(learned_skills=[]),for_world=lambda w:(model,None))
    director=KnifeDirector(ROOT,dict(nav.arena(40.,40.),mapName=head['mapName']),
                motion_bundle=dict(identity=model.identity),offline_terrain_report={'synthetic':True})
    director.configure(family)
    director.field_binding=NS(field=sea().field,source='field',observe=lambda *a:'field',contact=lambda *a,**k:None)
    director.enable_depth_charges(head,depth_battery(pid).ammo)
    # Unlocked, missing from the surface waterline catalogue, also no need
    # for an underwater-only lock. Native co-op identity fields from #425.
    sub=replace(contact(33,dx,dy),kind='Submarine',parameter=STURDY,velocity=velocity)
    snap=lens(kit,own,[sub],100.,310.,slot,None,mounts(kit))
    w,f=full(kit,snap,1,100.,head,[sub])
    f['visible_ships'][0].update(subtype='Submarine',parameter_binding=dict(parameter_id=STURDY))
    component=f['components']['global']
    item=dict(index=0,entity_id=123,key=key,code=34 if key=='g' else 23,mods=0,context='ship')
    slot=dict(type=5,state=1,cmd_name=DEPTH_COMMAND,command_binding=dict(state='observed',
                                                                    command_id=82,keys=[item]))
    component['weapon']=[dict(entity_id=678,data=slot)]
    gun=dict(id=5,type=5,index=0,state=1,status=0)
    component['gun'].append(dict(entity_id=991,data=gun))
    component['battleConsumable']=[]
    clock=Clock()
    clock.now=10.
    gate=TrainingExecutionGate(permitted(head,pid,allowed_actions=ACTIONS),clock=lambda:clock.now)
    backend=FakeBackend()
    io=gate.wrap(BoundedInput(backend,lambda:clock.now,clock.sleep))
    gate.observe(w,f,100.001,clock.now)
    strategy=director.observe(w,f,own,FULL,None,OBJECTIVE,None)
    decision=dict(focus_id=strategy['focus_id'],foundation=strategy,
                  navigation=dict(control=strategy['suggested_controls']))
    gate.accept(decision)
    runtime=NS(training_gate=gate,controller=NS(decision_provider=director),world=w,frame=f,decision=decision,
               _motion_sample=NS(state=own),_operator_helm_only=False,input_handoff=None,
               allow_auxiliary=True,depth=director.depth,events=[],_current_sample=lambda k:True)
    return NS(runtime=runtime,gate=gate,backend=backend,io=io,d=director,key=item,weapon=slot,gun=gun,
              world=w,frame=f,body=strategy['proposal']['strategy']['knife'],clock=clock,model=model,own=own)


class DepthTests(TestCase):
    def test_submarine_collision_envelope_uses_source_dimensions_without_granting_a_role(self):
        self.assertNotIn(str(STURDY),catalogue()['ships'])
        self.assertIsNone(depth_battery(STURDY))
        axis,beam=hull_capsule(STURDY)
        self.assertAlmostEqual(axis+beam,.06614)
        self.assertAlmostEqual(beam,.0072)
        self.assertEqual(hull_capsule(None),hull_capsule(12345678))
        self.assertAlmostEqual(sum(hull_capsule(KLEBER)),.141)
        for pid in (LIBERTAD, KLEBER, MARCEAU):
            rows=catalogue()['ships'][str(pid)]['hull'].values()
            dims=[v['fields']['size'] for v in rows]
            self.assertAlmostEqual(hull_capsule(pid)[0],max(d[0]-d[1] for d in dims)/1000.)
            self.assertAlmostEqual(hull_capsule(pid)[1],max(d[1] for d in dims)/1000.)

    def test_crossing_pass_uses_the_bank_towards_which_the_sub_is_moving(self):
        for pid in KLEBER_FAMILY:
            for direction in (-1,1):
                s=setup(pid,dx=-direction*.25,dy=2.5,velocity=XY(direction*.049,0.))
                self.assertEqual(s.body['depthCharge']['state'],'approach')
                self.assertEqual(s.body['depthCharge']['bank'],direction)

    def test_verified_capability_and_mode_only(self):
        self.assertIsNone(depth_battery(LIBERTAD))
        self.assertIsNone(equipped_for_coop(KLEBER,info(False)))
        self.assertIsNone(equipped_for_coop(MARCEAU,dict(info(True),isReplayPlaying=True)))
        self.assertEqual(depth_battery(KLEBER).pulses,3)
        self.assertIsNone(depth_battery(MARCEAU))
        for pid in KLEBER_FAMILY:self.assertEqual(depth_battery(pid).pulses,3)
        with self.assertRaises(ValueError):
            permitted(info(False),MARCEAU,allowed_actions=ACTIONS)
        with self.assertRaises(ValueError):
            permitted(info(True),LIBERTAD,allowed_actions=ACTIONS)
        with self.assertRaises(ValueError):
            permitted(info(True),KLEBER,allowed_actions=('depth_charge',))

    def test_key_in_either_weapon_mode_once_and_observed_rearm(self):
        for pid,slot,key in ((KLEBER,0,'g'),(KLEBER,2,'i'),(KLEBER_CLR,2,'g'),(KLEBER_TE,2,'g')):
            s=setup(pid,slot=slot,key=key)
            self.assertEqual(s.body['depthCharge']['state'],'drop')
            self.assertIsNone(s.runtime.decision['focus_id'])
            self.assertIsNone(s.body['ramTarget'])
            self.assertNotEqual(s.body['phase'],'pass')
            KnifeRuntime._drop_depth(s.runtime,s.io)
            KnifeRuntime._drop_depth(s.runtime,s.io)
            self.assertEqual([x for x in s.backend.events if x[0]=='key_down'],[('key_down',key)])
            self.assertEqual(s.gate.scope.budget['reserved']['depth_charge_keys'],1)
            self.assertEqual(s.gate.scope.budget['reserved']['torpedo_clicks'],0)
            self.assertFalse(s.runtime.depth.receipt(s.world,s.frame))
            self.assertIsNotNone(s.runtime.depth.pending)
            s.weapon['state']=s.gun['state']=3
            ack=s.runtime.depth.receipt(replace(s.world,game_clock=100.5),s.frame)
            self.assertEqual(ack['kind'],'depth_charge_ack')
            self.assertFalse(ack['observed_damage'])
            s.weapon['state']=s.gun['state']=1
            s.runtime.depth.receipt(replace(s.world,game_clock=104.),s.frame)
            self.assertIsNone(s.runtime.depth.pending)

    def test_prepress_recheck_rejects_identity_conflict_empty_binding_and_modified_orders(self):
        for case in ('lost','no_key','context','cooldown','turret','mods','order','map','manual','consumable','moved'):
            with self.subTest(case=case):
                s=setup()
                if case=='lost':s.frame['visible_ships']=[]
                elif case=='no_key':s.weapon['command_binding']['keys'].clear()
                elif case=='context':s.key['context']='watercraft'
                elif case=='cooldown':s.gun['state']=3
                elif case=='turret':s.gun['type']=2
                elif case=='mods':s.key['mods']=1
                elif case=='order':s.body['depthCharge']['submarine']=42
                elif case=='map':s.d.field_binding.source='unavailable'
                elif case=='manual':s.runtime._operator_helm_only=True
                elif case=='moved':s.runtime._motion_sample.state=replace(s.own,x=s.own.x+2.)
                else:
                    duplicate=dict(s.weapon,cmd_name='CMD_CONSUMABLE_1')
                    duplicate['command_binding']=dict(s.weapon['command_binding'],command_id=33,
                                            keys=[dict(s.key,context='watercraft',entity_id=66)])
                    s.frame['components']['global']['battleConsumable'].append(dict(data=duplicate))
                KnifeRuntime._drop_depth(s.runtime,s.io)
                self.assertFalse(s.backend.events)
                self.assertIsNone(s.d.depth.pending)

    def test_prepress_rejects_rebind_after_reserving_and_consumes_only_one_permit(self):
        s=setup()
        def race(key,duration,before_press):
            s.key.update(key='i',code=23)
            before_press()
        with patch.object(s.io.raw,'key_pulse',race):
            KnifeRuntime._drop_depth(s.runtime,s.io)
        self.assertFalse(s.backend.events)
        self.assertEqual(s.gate.scope.budget['reserved']['depth_charge_keys'],1)
        self.assertEqual(s.runtime.events[-1]['kind'],'depth_charge_rejected')

    def test_asw_route_competes_with_surface_and_bridges_only_short_navigation_gap(self):
        s=setup(dx=1.,dy=2.45)
        self.assertEqual(s.body['reason'],'depth_charge_pass')
        self.assertEqual(s.body['courseTarget'],33)
        self.assertIsNone(s.runtime.decision['focus_id'])
        self.assertIsNone(s.body['ramTarget'])
        def choose(w,f,eta=90.):
            return s.d.depth.plan(w,f,s.own,FULL,s.model,s.d.water,eta,turn_timing(s.model,s.own,FULL))
        ghost=replace(s.world,game_clock=100.52,ships=s.world.ships[:1])
        f=dict(s.frame,visible_ships=[])
        leg,audit=choose(ghost,f)
        self.assertEqual(leg.reason,'depth_contact_gap')
        self.assertNotIn('binding',audit)
        self.assertIsNone(choose(replace(ghost,game_clock=109.),f)[0])
        self.assertIsNone(choose(s.world,s.frame,1.)[0])
        self.assertTrue(choose(s.world,s.frame)[0])
        dead=replace(ghost,ships=(s.world.ships[0],replace(s.world.ships[1],alive=False)))
        self.assertIsNone(choose(dead,f)[0])

    def test_nearby_but_swimming_clear_of_the_drop_train_holds_fire(self):
        s=setup(dx=.57,dy=0.,velocity=XY(.058,0.))
        sub=next(submarines(s.world,s.frame))
        self.assertIsNone(drop_gap(s.d.depth.battery,sub,s.world,s.own,FULL,s.model,s.d.water,100.))
        self.assertNotEqual((s.body['depthCharge']or{}).get('state'),'drop')
        self.assertIsNone(drop_gap(s.d.depth.battery,replace(sub,velocity=None),s.world,s.own,FULL,s.model,s.d.water,100.))
        s.d.water.field.field[:,202:204]=-1.
        self.assertIsNone(drop_gap(s.d.depth.battery,replace(sub,velocity=XY(0.,0.)),
                                   s.world,s.own,FULL,s.model,s.d.water,100.))


class DepthProbeTests(TestCase):
    def test_native_command_lookup_binds_on_the_weapon_not_a_fixed_key(self):
        class Entity(dict):
            def __init__(self,index,**attributes):
                self.id=index
                super().__init__(attributes)
        commands=[Entity(2,commandMappingCommandName=NS(commandName=DEPTH_COMMAND),
                         commandMappingCommand=NS(id=82),commandKeyList=NS(list=[7]))]
        keys=[Entity(7,commandMappingKey=NS(context='ship',keyId=23,mods=0))]
        src=dict(commandMappingCommandName=commands,commandMappingKey=keys,
                 weapon=[Entity(8,weapon=NS(type=5,state=1,groupsCount=0))])
        api=NS(getEntityCollections=lambda name:src.get(name,[]))
        names='commandMappingCommand commandMappingCommandName commandMappingKey commandKeyList battleConsumable weapon'
        cc=NS(**{name:name for name in names.split()})
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules,Keys=NS(KEY_I=23)):
            scope=probe.TelemetryProbeTests().load(directory,data_hub=api,components=cc)
            normal=scope['structured_components']([])['global']['weapon'][0]['data']
            self.assertNotIn('cmd_name',normal)
            row=scope['structured_components']([],None,True)['global']['weapon'][0]['data']
            self.assertEqual(row['cmd_name'],DEPTH_COMMAND)
            self.assertEqual(row['command_binding']['keys'][0]['key'],'i')
            commands[0]['commandKeyList'].list=[]
            row=scope['structured_components']([],None,True)['global']['weapon'][0]['data']
            self.assertEqual(row['command_binding']['keys'],[])
