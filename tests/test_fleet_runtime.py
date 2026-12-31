"""Formal hull binding, activation transitions and battery scope, without input."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
import copy
import json
import math
import unittest

from tests import test_asymmetric_host as host
from tests import test_director_training_bridge as director
from tests.test_fleet_motion import frame,LIB,NAP,BLACK,LAT,SCH,STEER,HEAVY,ENGINE,FLAG
from wows_autopilot import asymmetric_battle_plan as plans
from wows_autopilot.ship_identity import KNIFE_SHIPS,SHIP_CHOICES,PORT_SHIPS,GUNBOATS
from wows_autopilot.fleet_motion import (bind_motion_profile, FleetModels, effective_config, resolve,
                                          observed_mobility, hull_capsule)
from wows_autopilot.fleet_weapons import battery,gun_count,reload_validation
from wows_autopilot.main_fire_policy import MainFirePolicy,observed_battery
from wows_autopilot.navigation_validation import hull_gap,boundary_gap
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.torpedo_hud import torpedo_ui_snapshot
from wows_autopilot.torpedo_slot_exchange import TorpedoSlotExchange
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.game_visibility import GameVisibility
from wows_autopilot.control_rollout import MotionState

ROOT=Path(__file__).resolve().parents[1]
SCHEMA=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_bytes())


def armed(f,parameter,kind=None):
    own=f['own_ship']
    own['parameter_binding']={'parameter_id':parameter}
    record=battery(parameter)
    ammo=record['shells'][kind or ('CS' if 'CS' in record['shells'] else 'AP')]
    torps=record['torpedo']
    own['fire_control']=dict(selected_ammo_ids=dict(main=ammo['id'],
        torpedoes=torps[0]['projectile']['id'] if torps else None),ammo_parameters=dict(main=ammo))
    guns=[];markers=[]
    for weapon,mounts in ((0,record['main']),(2,torps)):
        for i,m in enumerate(mounts):
            eid=(weapon+1)*100+i
            guns.append(dict(entity_id=eid,data=dict(type=weapon,index=i,id=(i<<8)+weapon,
                x=m['position'][0],y=m['position'][1],yaw=math.radians(m['base']),state=1,
                shipDollIconName='torp' if weapon else 'artillery')))
            markers.append(dict(entity_id=eid,data=dict(rotated=True,invalid=False,unreachable=False)))
    f['components']['global'].update(gun=guns,gunTarget=markers)
    return record


class FleetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host.AsymmetricPlanTests.setUpClass()

    def test_fleet_formal_identity_ammo_and_turrets(self):
        h=host.AsymmetricPlanTests()
        for pid,count,barrels in ((LIB,6,2),(NAP,3,3),(BLACK,3,3),(LAT,3,4)):
            with self.subTest(ship=pid):
                f=h.fixture()
                own=f.frame['own_ship']
                own['loadout']=frame(pid,[STEER] if pid==LIB else [ENGINE,HEAVY],[FLAG])['own_ship']['loadout']
                own['subtype']='Battleship' if pid==LIB else 'Cruiser'
                armed(f.frame,pid,'HE' if pid==LAT else 'AP')
                own['weapon_ranges']['own_parameter_id']=pid
                f.hud['own_parameter_id']=pid
                for c in own['consumables']:
                    if 'CrashCrew' in c['icon']:c['num']=-1
                ui_rows=f.frame['components']['global']['battleConsumable']
                for c in ui_rows:
                    if c['data']['type']==0:c['data'].update(ident='consumable_PCY009_CrashCrewPremium',currentCharge=-1)
                if pid!=LAT:
                    own['consumables']=[c for c in own['consumables'] if 'Sonar' not in c['icon']]
                    ui_rows[:]=[c for c in ui_rows if c['data']['type']!=10]
                f.world=replace(f.world,ships=tuple(replace(s,parameter_id=pid) if s.own else s for s in f.world.ships))
                plan=h.bind(f)
                plans.validate_bound_plan(plan,h.args())
                self.assertEqual(plan['motion_loadout']['ship_parameter_id'],pid)
                self.assertEqual(plan['minimum_ready_guns'],count)
                self.assertEqual(plan['consumable_limits']['hydro'],2 if pid==LAT else 0)
                ui=decode_main_ui(f.frame,SCHEMA)
                b=observed_battery(ui)
                self.assertEqual(len(b['aimed']),count)
                self.assertEqual(b['barrels'],barrels)
                proof=reload_validation(pid)
                self.assertEqual(proof['verified_ready_edges'],count)
                target=123
                p=dict(status='planning_proposal',battleId=f.world.source_session+'/'+str(f.world.battle_serial),
                    sourceSequence=f.world.sequence,execution={'fireTarget':str(target)},tactical={'side':1},
                    issuedAt=f.world.game_clock,expiresAt=f.world.game_clock+1.)
                policy=MainFirePolicy().refresh(p,f.world,ui,f.world.game_clock,target_id=target,
                                                order_expires_at=p['expiresAt'])
                self.assertTrue(policy['may_prepare_final'])
                self.assertEqual(policy['minimum_ready_guns'],count)
                self.assertEqual(policy['minimum_barrels_policy'],count*barrels)
                ui['guns'].pop()
                self.assertIsNone(observed_battery(ui))
                changed=copy.deepcopy(plan)
                changed['initial_main_ammo_id']=4171219760
                with self.assertRaisesRegex(ValueError,'shell'):plans.validate_bound_plan(changed,h.args())
                override=copy.deepcopy(plan)
                override['motion_loadout']['modifiers'].update(speedCoef=1.5)
                with self.assertRaisesRegex(ValueError,'motion'):plans.validate_bound_plan(override,h.args())

    def test_all_three_surfaces_share_approved_ship_ids(self):
        for s in PORT_SHIPS:
            for path in ('sandbox/AutoTask/Main.py','sandbox/PortObserver/Main.py',
                         'sandbox/AutoTask/gui/unbound/mods/AutoTask/port.xml'):
                self.assertIn(str(s),(ROOT/path).read_text(encoding='utf8'))
            self.assertIn(PORT_SHIPS[s],
                          (ROOT/'installer/TaskPanel.cs').read_text(encoding='utf8'))

    def test_both_trajectory_tables_cover_observed_projectile(self):
        for pid in PORT_SHIPS:
            if pid in KNIFE_SHIPS:
                self.assertEqual(battery(pid)['shell_table'],str(battery(pid)['shells']['AP']['id'])+'.json')
                self.assertEqual(len(battery(pid)['torpedo']),4)
            for ammo in battery(pid)['shells'].values():
                table=GameVisibility(ROOT,'13699633',ammo['id'])
                expected=battery(pid)['main_range_m']/1000 if pid in GUNBOATS else 17 if pid in KNIFE_SHIPS else 20
                self.assertGreaterEqual(max(table.ranges),expected)
                self.assertGreater(max(table.heights[-1]),0.)
        with self.assertRaises(ValueError):GameVisibility(ROOT,'13699633',99)

    def test_director_changed_skill_preserves_contact_and_helm(self):
        for pid in (p for p in PORT_SHIPS if p not in KNIFE_SHIPS):
            with self.subTest(ship=pid):
                f=frame(pid,[])
                layouts=battery(pid).get('hulls')
                if layouts:f['own_ship']['health']=dict(maxHealth=layouts['A_Hull']['health'])
                models=FleetModels(bind_motion_profile(f))
                spec=models.base
                bridge=DirectorTrainingBridge(ROOT,director.public_map(),interval=.5,
                                              motion_bundle=models.for_world(None)[1])
                bridge.fleet_models=models
                try:
                    for seq,ratio in enumerate((1.,1.08,1.),1):
                        args=director.observation(seq,seq+10,enemies=[director.enemy()])
                        world,f=args[:2]
                        world.ships[0].parameter_id=pid
                        world.mobility=(round(spec.inputs().propulsion.max_forward*ratio,3),None,False)
                        armed(f,pid)
                        result=bridge.observe(*args)
                        self.assertTrue(result['refreshed'])
                        self.assertEqual(result['proposal']['status'],'planning_proposal')
                        self.assertEqual(len(result['recorded_mount_states']),gun_count(pid))
                        self.assertAlmostEqual(bridge.guard_parameters.propulsion.max_forward,world.mobility[0],places=12)
                        self.assertEqual(bridge.motion_bundle['identity']['ship_parameter_id'],pid)
                finally:bridge.close()

    def test_same_slot_pair_different_hulls_and_shell_restoration(self):
        h=host.AsymmetricPlanTests()
        for pid in (NAP,BLACK,LAT,LIB):
            f=h.fixture().frame
            b=armed(f,pid,kind='HE' if pid==LAT else 'AP')
            o=f['own_ship']
            o['position']=dict(x=0,z=0)
            f['components']['visible_entities'][str(o['uiId'])]={'mapPosition':dict(yaw=0.)}
            o['torpedo_modules']=[dict(currentHP=1200,position=dict(x=x,z=-.5)) for x in (-.5,.5)] if pid!=LIB else []
            own_vehicle=f['components']['global']['selfVehicle'][0]['data']
            own_vehicle['weapon_controller']={'selectedWeapon':0}
            hud=torpedo_ui_snapshot(f,1,9)
            self.assertEqual(hud['ready_launchers'],[] if pid==LIB else [0,1])
            ex=TorpedoSlotExchange();keys=[]
            ex.advance(f,f['game_clock'],'7',keys.append)
            self.assertEqual(keys,[] if pid==LIB else ['3'])
            if pid==LIB:continue
            own_vehicle['weapon_controller']['selectedWeapon']=2
            f['sequence']+=1
            ex.advance(f,f['game_clock']+.1,None,keys.append)
            self.assertEqual(keys,['3','1' if pid==LAT else '2'])

    def test_cannot_apply_other_owner_or_double_apply_mobility(self):
        c=resolve(LAT,[ENGINE,HEAVY,FLAG])
        own=dict(uiId=7,mobility=dict(maxSpeed=dict(owner=7,currentValue=39.12297),
                                    rudderTime=dict(owner=9,currentValue=1.)))
        hot=effective_config(c,observed_mobility(own))
        self.assertAlmostEqual(hot.inputs().propulsion.max_forward,39.123)
        self.assertEqual(hot.inputs().actuator,c.inputs().actuator)
        self.assertEqual(hot,effective_config(hot,observed_mobility(own)))

    def test_flood_and_engine_loss_accept_actual_cap_without_stopping_other_channels(self):
        # Libertad, frames 635, 646, 652, 712, 771 and 772. The healthy
        # envelope still applies to every undamaged hull.
        from wows_autopilot.fleet_motion import replay_motion_model
        models=FleetModels(bind_motion_profile(frame(LIB,[])))
        for speed,flags in ((30.,0),(20.94,1),(2.82,3),(11.88,2),(30.,0),(31.5,0)):
            own=dict(uiId=7,status=dict(flooding=bool(flags&1)),
                     mobility=dict(maxSpeed=dict(owner=7,currentValue=speed),
                                   rudderTime=dict(owner=7,currentValue=13.571)))
            mode=observed_mobility(own,{'telegraph'} if flags&2 else ())
            self.assertEqual(mode,(speed,13.571,False)+((flags,) if flags else ()))
            m,b=models.for_world(NS(mobility=mode))
            self.assertEqual(m.rejected_channels,())
            self.assertAlmostEqual(m.parameters.propulsion.max_forward,speed,places=3)
            self.assertEqual(b['identity']['mobility'],list(mode))
            self.assertEqual(replay_motion_model(m.replay_recipe).parameters,m.parameters)

    def test_invalid_healthy_cap_is_rejected_independently_of_valid_rudder(self):
        for ship in (LIB,NAP,SCH):
            models=FleetModels(bind_motion_profile(frame(ship,[])))
            shift=round(models.base.hull['rudderTime']*.8/1.305,3)
            mode=(2.82,shift,False)
            with self.assertRaisesRegex(ValueError,'maximum speed'):
                effective_config(models.base,mode)
            m,b=models.for_world(NS(mobility=mode))
            self.assertEqual(m.rejected_channels,('out-of-domain own maximum speed',))
            self.assertEqual(b['identity']['mobility'],[None,shift,False])
            self.assertAlmostEqual(2/m.parameters.rudder_rate_per_second,shift,places=3)
            self.assertGreater(m.parameters.propulsion.max_forward,20.)

    def test_clearance_changes_with_observed_hull(self):
        free,nap=hull_capsule(LIB),hull_capsule(NAP)
        self.assertGreater(sum(free),sum(nap))
        state=MotionState(1.,1.,0.,0.,0.,0.)
        self.assertAlmostEqual(boundary_gap(state,40.,40.,free),1.-sum(free))
        self.assertAlmostEqual(hull_gap(0.,0.,0.,0.,1.,180.,free,nap),1.-sum(free)-sum(nap))
