"""The control port is a mock, including both meter changes and key ACKs."""
from copy import deepcopy
from dataclasses import replace
from wows_autopilot.training_scope import BoundedTrainingScope
import unittest

from tests import test_asymmetric_consumables as base
from wows_autopilot.battle_support import BattleSupport
from wows_autopilot.combat_instruction import INSTRUCTION, observe_meter, clear_secondary_target
from wows_autopilot.consumable_observation import decode_consumable_observation, VALID_STATE
from wows_autopilot.consumable_keys import INSTRUCTION_COMMAND
from wows_autopilot.training_profile import ASYMMETRIC, FULL, consumable_profile_limits
from wows_autopilot.ship_identity import LIBERTAD, LATOUCHE_TREVILLE, NAPOLI, NAPOLI_B, SCHLIEFFEN
from wows_autopilot.ship_identity import PAN_AMERICAN_BATTLESHIPS
from wows_autopilot.windows_input import InputPreconditionRejected
from wows_autopilot.training_execution import TrainingExecutionGate

def slot(own,parameter,state=2,progress=100):
    # Shape and field identifiers from native 13699633 replays. Only the
    # charged and active values are synthesized in this fixture.
    name='atba_range_damage' if parameter in (LIBERTAD,*PAN_AMERICAN_BATTLESHIPS) else 'he_atba_penetration_boost'
    owner=own['status']['vehicle_id']
    return dict(slot_entity_id=25502,state_entity_id=25501,owner_id=owner,name=name,auto=False,
        cmd_name=INSTRUCTION_COMMAND,command_binding=dict(state='observed',command_id=105,
            keys=[dict(index=0,entity_id=23287,code=33,key='f',context='rageMode',mods=0)]),
        meter=dict(ownerId=owner,state=state,name=name,minProgress=0,currentProgress=progress))


class InstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.AsymmetricConsumableTests.setUpClass()

    def sample(self,parameter=LIBERTAD,distance=12.,clear=True):
        h=base.AsymmetricConsumableTests()
        f=h.fixture(limits={INSTRUCTION:3},parameter=parameter)
        frame=f.frame
        own=frame['own_ship']
        frame['components']['global']['shipATBA']=[dict(entity_id=f.world.own_id,data={'enabled':True})]
        frame['minimap_length_conversion']={'source':'ui.getLengthOnMiniMap','samples':[
            dict(world_length_native=n,minimap_length=n*.002) for n in (50.,100.,200.)]}
        own['weapon_ranges']=dict(schema=1,state='observed',collection_complete=True,
            capture_id='consumable-test',session=f.world.source_session,battle_serial=f.world.battle_serial,
            source_frame=f.world.sequence,game_version=frame['game_version'],own_ui_id=f.world.own_id,
            own_parameter_id=parameter,read_started_game_clock=f.world.game_clock,
            read_finished_game_clock=f.world.game_clock,rows=[dict(ui_entity_id=102,owner_id=f.world.own_id,
            parameter_key='atbaMaxDist',parameter_id='atbaMaxDist',current_value=12.5,circle_radius=12.5/.03*.002)])
        own[INSTRUCTION]=slot(own,parameter)
        us,enemy=f.world.ships
        us=replace(us,parameter_id=parameter,heading_degrees=0.)
        enemy=replace(enemy,native_xz=(us.native_xz[0]+distance/.03,us.native_xz[1]),distance_km=distance)
        frame['visible_ships'][0]['parameter_binding']['parameter_id']=parameter
        f.world=replace(f.world,ships=(us,enemy))
        f.proposal['strategy']=dict(secondaryClearIds=[str(enemy.entity_id)] if clear else [])
        f.decision.update(world=f.world,foundation={'proposal':f.proposal})
        f.scope=BoundedTrainingScope(capture_id='consumable-test',session=f.world.source_session,
            battle_serial=f.world.battle_serial,build='13699633',own_parameter_id=parameter,
            own_entity_id=f.world.own_id,map_name=f.world.map_name,start_monotonic=50.,duration_seconds=1800,
            allowed_actions=('camera','consumable'),consumable_limits={INSTRUCTION:3},
            profile=ASYMMETRIC,capture_purpose=ASYMMETRIC,battle_binding=f.scope.battle_binding)
        f.gate=TrainingExecutionGate(f.scope,clock=lambda:f.clock.now)
        f.gate.observe(f.world,frame,100.,50.)
        f.gate.accept(f.decision)
        f.io=f.gate.wrap(f.raw)
        f.target=enemy.entity_id
        f.action=dict(kind='consumable',name=INSTRUCTION,key='f',secondary_opportunity_id=f.target)
        f.slot=own[INSTRUCTION]
        return f

    def decode(self,f,name=INSTRUCTION):
        return decode_consumable_observation(f.world,f.frame,f.world.game_clock,name,battle_binding=f.scope.battle_binding)

    def test_different_coverage_per_ship_and_arc(self):
        for hull,km,should in ((LIBERTAD,14.9,True),(LIBERTAD,15.2,False),
                              (LATOUCHE_TREVILLE,12.6,False),(LATOUCHE_TREVILLE,12.4,True)):
            f=self.sample(hull,km)
            observed=self.decode(f)
            self.assertEqual(observed['state'],VALID_STATE,observed)
            self.assertEqual(observed['eligible'],should,observed)
            self.assertEqual(observed['trigger_evidence']['eligible_km'],15. if hull==LIBERTAD else 12.5)
            if should:
                self.assertEqual(clear_secondary_target(f.decision,f.world,observed),f.target)
                self.assertEqual(observed['key'],'f')
                self.assertGreater(observed['trigger_evidence']['contacts'][0]['side_fraction'],0)
        f=self.sample()
        f.frame['components']['global']['shipATBA'][0]['data']['enabled']=False
        self.assertFalse(self.decode(f)['eligible'])

    def test_visible_marker_without_native_pose_on_rectangular_map(self):
        f=self.sample(distance=12.)
        us,enemy=f.world.ships
        f.world=replace(f.world,map_width_km=48.,map_height_km=36.,ships=(
            replace(us,map_xy=(.25,.5)),replace(enemy,native_xz=None,map_xy=(.4,.5-9.6/36))))
        row=self.decode(f)
        self.assertTrue(row['eligible'],row)
        self.assertAlmostEqual(row['trigger_evidence']['contacts'][0]['relative_deg'],36.8698976)
        f.world=replace(f.world,ships=(f.world.ships[0],replace(f.world.ships[1],map_xy=None)))
        self.assertFalse(self.decode(f)['eligible'])

    def test_pan_american_range_is_based_on_installed_equipment_and_meter(self):
        for parameter,base in zip(PAN_AMERICAN_BATTLESHIPS,(7.6,7.95)):
            fitted=base*1.2*1.2*1.05
            f=self.sample(parameter,fitted*1.19)
            current=f.frame['own_ship']['weapon_ranges']['rows'][0]
            current.update(current_value=fitted,circle_radius=fitted/.03*.002)
            seen=self.decode(f)
            self.assertTrue(seen['eligible'],seen)
            self.assertEqual(seen['key'],'f')
            self.assertAlmostEqual(seen['trigger_evidence']['eligible_km'],fitted*1.2)
            self.assertEqual(clear_secondary_target(f.decision,f.world,seen),f.target)
            f.slot['meter'].update(state=3,currentProgress=-1.)
            self.assertFalse(self.decode(f)['eligible'])
            self.assertTrue(observe_meter(f.frame)['active'])

    def test_no_slot_on_other_hulls_or_training_profiles(self):
        for hull in (SCHLIEFFEN,NAPOLI,NAPOLI_B):
            self.assertNotIn(INSTRUCTION,consumable_profile_limits(ASYMMETRIC,hull))
        for hull in (LIBERTAD,LATOUCHE_TREVILLE):
            self.assertNotIn(INSTRUCTION,consumable_profile_limits(FULL,hull))
            self.assertGreater(consumable_profile_limits(ASYMMETRIC,hull)[INSTRUCTION],0)
        f=self.sample()
        f.frame['own_ship']['parameter_binding']['parameter_id']=NAPOLI
        self.assertIsNone(observe_meter(f.frame))

    def test_no_uncharged_owner_mismatch_replay_or_auto(self):
        for field,mutation in [
            ('meter',dict(currentProgress=99)),('meter',dict(state=4)),('meter',dict(state=3)),
            ('meter',dict(currentProgress=-1.)),('meter',dict(currentProgress=101)),
            ('meter',dict(state=3,currentProgress=-2.)),
            ('meter',dict(state=0)),('meter',dict(ownerId=77)),('meter',dict(name='other')),
            ('meter',dict(state=True)),('slot',dict(auto=True)),('slot',dict(name='other')),
            ('slot',dict(cmd_name='CMD_CONSUMABLE_2')),('slot',dict(owner_id=77)),
            ('slot',dict(meter={})),('slot',dict(state_entity_id=None))]:
            f=self.sample()
            (f.slot if field=='slot' else f.slot['meter']).update(mutation)
            self.assertFalse(self.decode(f)['eligible'],mutation)
        f=self.sample()
        f.frame['components']['global']['battleInfo'][0]['data']['isReplayPlaying']=True
        self.assertFalse(self.decode(f)['eligible'])

    def test_independent_key_rebind_priority_and_recheck(self):
        f=self.sample()
        key=f.slot['command_binding']['keys'][0]
        for bad in [dict(context='watercraft'),dict(key='t'),dict(mods=1),dict(key='w')]:
            original=key.copy()
            key.update(bad)
            self.assertIsNone(self.decode(f)['key'])
            key.update(original)
        key.update(key='i',code=23,index=1)
        s=BattleSupport(allowed_consumable_names=[INSTRUCTION])
        s.update(f.world,f.frame,1.)
        plan=s.propose(f.world,f.frame,{},None,1.,f.target,resource=INSTRUCTION)
        self.assertEqual(plan['key'],'i')
        plan.update(secondary_opportunity_id=f.target)
        f.gate.authorize_consumable(plan,f.world,f.frame)
        f.slot['meter']['state']=3
        with self.assertRaises(InputPreconditionRejected):
            f.io.key_pulse('i')
        self.assertEqual(f.backend.events,[])

    def test_blocked_target_no_input(self):
        f=self.sample(clear=False)
        with self.assertRaises(InputPreconditionRejected):
            f.gate.authorize_consumable(f.action,f.world,f.frame)
        self.assertEqual(f.backend.events,[])

    def test_one_pulse_and_active_edge_before_another_epoch(self):
        f=self.sample()
        f.gate.authorize_consumable(f.action,f.world,f.frame)
        f.io.key_pulse('f')
        pending=f.gate.consumable_pending[INSTRUCTION]['binding']
        self.assertEqual(pending['progress'],100)
        with self.assertRaises(InputPreconditionRejected):
            f.gate.authorize_consumable(f.action,f.world,f.frame)
        for n,state in [(2,4),(3,3)]:
            f.clock.now=50+(n-1)*.5
            f.world=replace(f.world,sequence=n,game_clock=100+(n-1)*.5)
            f.frame=deepcopy(f.frame)
            f.frame.update(sequence=n,game_clock=f.world.game_clock)
            f.frame['own_ship'][INSTRUCTION]['meter'].update(state=state,currentProgress=-1. if state==3 else 0)
            f.gate.observe(f.world,f.frame,f.world.game_clock,f.clock.now)
            self.assertEqual(INSTRUCTION in f.gate.consumable_pending,state!=3)
        self.assertTrue(f.gate.consumable_acknowledgments[0]['confirmed'])
        self.assertEqual(f.scope.budget['consumable_reserved'][INSTRUCTION],1)
        self.assertEqual(len(f.gate.consumable_attempted_epochs),0)
        # A real second charge on the same UI entities, after the activation
        # and a new decision, must get a new permit without a fresh scope.
        f.world=replace(f.world,sequence=4,game_clock=204.)
        f.frame=deepcopy(f.frame)
        f.frame.update(sequence=4,game_clock=204.)
        own=f.frame['own_ship']
        own[INSTRUCTION]['meter'].update(state=2,currentProgress=100.)
        own['weapon_ranges'].update(source_frame=4,read_started_game_clock=204.,read_finished_game_clock=204.)
        f.clock.now=154.
        f.gate.observe(f.world,f.frame,204.,154.)
        proposal=deepcopy(f.proposal)
        proposal.update(sourceSequence=4,issuedAt=204.,expiresAt=206.)
        f.decision.update(world=f.world,foundation=dict(proposal=proposal))
        f.decision['weapon_preparation']['orders'][0].update(expires_at=206.)
        f.gate.accept(f.decision)
        f.gate.authorize_consumable(dict(f.action),f.world,f.frame)
        f.io.key_pulse('f')
        self.assertEqual(f.scope.budget['consumable_reserved'][INSTRUCTION],2)

    def test_spend_only_when_one_clear_contact_survives_the_range_check(self):
        f=self.sample()
        observed=self.decode(f)
        contact={'id':str(f.target),'useful':False}
        f.proposal['strategy']['secondaryBoostContacts']=[contact,{'id':'22','useful':True}]
        self.assertIsNone(clear_secondary_target(f.decision,f.world,observed))
        contact['useful']=True
        self.assertEqual(clear_secondary_target(f.decision,f.world,observed),f.target)

    def test_formal_budgets_are_bound_to_real_slots(self):
        from wows_autopilot.consumable_budget import observed_consumable_budget
        for hull,cap in ((LIBERTAD,60),(LATOUCHE_TREVILLE,30)):
            f=self.sample(hull)
            own=f.frame['own_ship']
            rows=f.frame['components']['global']['battleConsumable']
            f.fixture.state(f.frame,'damage_control',0,-1)
            rows[0]['data']['ident']='consumable_PCY009_CrashCrewPremium'
            if hull==LIBERTAD:
                own['consumables']=[v for v in own['consumables'] if 'Sonar' not in v['icon']]
                rows[:]=[v for v in rows if v['data']['type']!=10]
            else:
                boost='PCY015_SpeedBoosterPremium'
                own['consumables'].insert(1,dict(icon=boost,currentState=0,num=3))
                rows.append(dict(entity_id=901,data=dict(index=3,ident='consumable_'+boost,
                    id=4278362032,type=3,currentCharge=3,state=0,selectedActivationMode=1,
                    isLocked=False,ownerSquadronId=-1,cmd_name='CMD_CONSUMABLE_3',
                    command_binding=dict(state='observed',command_id=103,
                    keys=[dict(index=0,entity_id=902,code=22,key='u',context='watercraft',mods=0)]))))
                f.world=replace(f.world,telegraph=4,speed_knots=12.)
            limits,seen=observed_consumable_budget(f.world,f.frame,ASYMMETRIC,enabled=True,
                                                   battle_binding=f.scope.battle_binding)
            self.assertEqual(limits[INSTRUCTION],cap)
            self.assertEqual(seen[INSTRUCTION]['key'],'f')
            if hull==LATOUCHE_TREVILLE:
                self.assertEqual(limits['engine_boost'],3)
                self.assertTrue(seen['engine_boost']['eligible'])
                self.assertEqual(seen['engine_boost']['key'],'u')
                self.assertEqual(limits['auxiliary_boost'],0)
                for gear in (-1,0,1,2,3,4):
                    f.world=replace(f.world,telegraph=gear,speed_knots=0.)
                    self.assertTrue(self.decode(f,'engine_boost')['eligible'])
                own['consumables'][1]['currentState']=4
                rows[-1]['data']['state']=4
                self.assertFalse(self.decode(f,'engine_boost')['eligible'])
            else:
                self.assertEqual(limits['hydro'],0)
                self.assertNotIn('engine_boost',limits)

    def test_instruction_crosses_planner_and_respects_widened_circle_once(self):
        from tests.test_fleet_runtime import armed,frame,ROOT,director,DirectorTrainingBridge,FleetModels,bind_motion_profile
        for ship in (LIBERTAD,LATOUCHE_TREVILLE):
            mp=director.public_map()
            mp.update(mapName='IDS_SPACES/00_CO_OCEAN',calibrationId='13699633/Ocean/36km/static-grid-and-recorded-scale')
            bundle=FleetModels(bind_motion_profile(frame(ship,[]))).for_world(None)[1]
            bridge=DirectorTrainingBridge(ROOT,mp,interval=1.5,motion_bundle=bundle)
            self.addCleanup(bridge.close)
            for seq,state in enumerate((2,3,0),1):
                enemy=director.enemy()
                enemy.map_xy=(.5+6/36,.95-8/36)
                enemy.distance_km=10.
                args=director.observation(seq,10+seq*.5,enemies=[enemy])
                world,obs=args[:2]
                world.map_name=mp['mapName']
                world.ships[0].parameter_id=ship
                armed(obs,ship)
                own=obs['own_ship']
                own['status']={'vehicle_id':778}
                own[INSTRUCTION]=slot(own,ship,state,100 if state==2 else 0)
                result=bridge.observe(*args)
                st=result['proposal']['strategy']
                self.assertTrue(result['refreshed'])
                self.assertEqual(st['secondaryClearIds'],['9'])
                self.assertEqual(st['combatInstruction']['active'],state==3)
                self.assertEqual(st['combatInstruction']['prospectiveRangeKm'],
                                 15. if ship==LIBERTAD and state!=3 else 12.5)

    def test_optional_auxiliary_boost_needs_its_own_slot_and_cannot_replace_hydro(self):
        f=self.sample(LATOUCHE_TREVILLE,11.)
        o=f.frame['own_ship']
        icon='PCY087_AuxiliaryTorpedoArmamentBooster'
        o['consumables'].append(dict(icon=icon,currentState=0,num=3))
        ui=f.frame['components']['global']['battleConsumable']
        # Synthetic native type, deliberately distinct from every occupied slot.
        ui.append(dict(entity_id=201,data=dict(type=55,id=4202864560,ident='consumable_'+icon,
              index=3,ownerSquadronId=-1,currentCharge=3,state=0,isLocked=False,selectedActivationMode=1,
              cmd_name='CMD_CONSUMABLE_3',command_binding=dict(state='observed',command_id=103,
                keys=[dict(index=0,key='u',code=22,context='watercraft',mods=0,entity_id=801)]))))
        self.assertFalse(self.decode(f,'auxiliary_boost')['eligible'])
        o['consumables']=[v for v in o['consumables'] if 'Sonar' not in v['icon']]
        ui[:]=[v for v in ui if v['data']['type']!=10]
        row=self.decode(f,'auxiliary_boost')
        self.assertTrue(row['eligible'],row)
        self.assertEqual(row['key'],'u')
        self.assertEqual(self.decode(f,'hydro')['reason'],'consumable_not_equipped')
        ui[-1]['data']['id']=0
        self.assertFalse(self.decode(f,'auxiliary_boost')['eligible'])

    def test_probe_only_joins_components_with_own_vehicle_id(self):
        from tests import test_telemetry_probe as probe
        import tempfile
        from types import SimpleNamespace as Object
        class Entity(dict):
            def __init__(self,entity,**fields):
                super().__init__(fields)
                self.id=entity
        slot_view=Object(name='atba_range_damage',isAutoUsage=False)
        sources={
            'rageMode':[Entity(34,rageMode=Object(ownerId=20,slotData=slot_view))],
            'rageModeState':[
                Entity(91,rageModeState=Object(ownerId=22,name='wrong',state=2,currentProgress=100)),
                Entity(92,rageModeState=Object(ownerId=20,name='atba_range_damage',state=3,currentProgress=-1.,
                                             minProgress=0),countDown=Object(duration=30.,endTime=220.))]}
        cc=Object(rageMode='rageMode',rageModeState='rageModeState',countDown='countDown')
        own={'status':{'vehicle_id':20},'uiId':22}
        with tempfile.TemporaryDirectory() as td:
            scope=probe.TelemetryProbeTests().load(td,components=cc,
                  data_hub=Object(getEntityCollections=lambda n:sources.get(n,[])))
            result=scope['own_combat_instruction'](own)
            self.assertEqual(result['meter']['currentProgress'],-1.)
            self.assertEqual(result['meter']['ownerId'],20)
            self.assertEqual(result['state_entity_id'],92)
            self.assertEqual(result['countdown']['duration'],30.)
            self.assertEqual(result['cmd_name'],INSTRUCTION_COMMAND)
            self.assertIsNone(scope['own_combat_instruction'](dict(status={'vehicle_id':22})))
            sources['rageModeState'][0]['rageModeState'].ownerId=20
            self.assertIn('meter_error',scope['own_combat_instruction'](own))
