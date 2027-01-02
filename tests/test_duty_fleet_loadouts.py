"""Installed-client values, synthetic same-owner HUD rows. No live input or measured hits."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import re
import shutil
from types import SimpleNamespace as NS
import tempfile
import unittest

from tests import test_fleet_motion as motion
from tests import test_telemetry_probe as probe
from tests import test_daily_duty as duty
from tests.test_fleet_runtime import armed
from wows_autopilot.asymmetric_battle_plan import BoundAsymmetricWeaponUI
from wows_autopilot.fleet_motion import catalogue,from_frame,bind_motion_profile,FleetModels
from wows_autopilot.fleet_loadout import effects,fire_profile,he_profile
from wows_autopilot.fleet_weapons import battery,secondary_battery,gun_count,fire_preferences,reload_validation
from wows_autopilot.ship_identity import (DEUTSCHLAND,MACKENSEN,IPIRANGA,LOS_ANDES,ADMIRAL_SCHEER,KNESEBECK,
    MANTEUFFEL,PRINZ_ADALBERT,GERMAN_LARGE_CRUISERS,MODULE_FLEET,DUTY_CHOICES,PORT_SHIPS,
    SHIP_CHOICES,desired_ship,unlimited_damage_control,PRINZ_HEINRICH,ZIETEN,PRINZ_RUPPRECHT,
    PAN_AMERICAN_BATTLESHIPS)
from wows_autopilot.ship_roles import role_for
from wows_autopilot.training_profile import consumable_profile_limits,ASYMMETRIC
from wows_autopilot.consumable_observation import consumable_identity,decode_consumable_observation
from wows_autopilot.combat_instruction import spec
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.duty_plan import MAX_CARDS,freeze_plan
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from tests import test_director_training_bridge as director

ROOT=Path(__file__).resolve().parents[1]
SIGNAL='PCEF012_MY6_SignalFlag'
UPGRADE='PCM012_SecondaryGun_Mod_II'
AIM='PCM033_Guidance_Mod_I'
TURRET='PCM006_MainGun_Mod_II'
RELOAD='PCM013_MainGun_Mod_III'
PROFILES={DEUTSCHLAND:(6,2,3,11,5600),MACKENSEN:(6,4,2,22,5600),
          IPIRANGA:(8,6,2,14,7600),LOS_ANDES:(9,6,2,16,7950),
          ADMIRAL_SCHEER:(7,2,3,11,6300),KNESEBECK:(8,2,3,10,7600),
          MANTEUFFEL:(9,3,2,12,7950),PRINZ_ADALBERT:(10,3,3,13,8300),
          PRINZ_HEINRICH:(7,4,2,18,6300),ZIETEN:(8,3,2,16,7600),PRINZ_RUPPRECHT:(9,4,2,16,7950)}


def fitted(pid,hull='A_Hull',gear=(),flags=(),skills=(),epic=()):
    f=motion.frame(pid,gear,flags)
    row=catalogue()['ships'][str(pid)]
    hp=battery(pid)['hulls'][hull]['health']
    owner=f['own_ship']
    owner.update(uiId=778,subtype=row['kind'],health=dict(maxHealth=hp,health=hp))
    owner['loadout'].update(installed_modules=dict(owner=778,ship_id=pid,ids=row['hull'][hull]['units']),
        commander_skills=[[dict(name=s,isLearned=True,isEpic=s in epic) for s in skills]])
    return f


class FittingTests(unittest.TestCase):
    def test_same_order_in_internal_and_external_pickers_independent_of_saved_choices(self):
        from tools.auto_task_plan_ui import SLOTS,picker_groups
        grouped=picker_groups()
        ids=[SHIP_CHOICES.index(SLOTS[slot]) for _,slots in grouped[:-1] for slot in slots]
        self.assertEqual(set(ids),DUTY_CHOICES-{0})
        cs=(ROOT/'installer/TaskPanel.cs').read_text(encoding='utf8')
        codes=list(map(int,re.search(r'\bChoices=\{([0-9,]+)\}',cs).group(1).split(',')))
        self.assertEqual(codes,[0,*ids])
        labels=re.findall(r'"((?:副炮|刺刀|公海)[^"]+)"',cs)
        self.assertEqual(len(labels),len(ids))
        for i,label in zip(ids,labels):
            pid=desired_ship(i)
            self.assertTrue(label.startswith(role_for(pid).label))
            self.assertTrue(label.endswith(PORT_SHIPS[pid]))
        for title,slots in grouped[:-1]:
            tiers=[catalogue()['ships'][str(SLOTS[k])]['level'] for k in slots]
            self.assertEqual(tiers,sorted(tiers,reverse=True))

    def test_he_shell_families_use_their_own_armor_and_dispersion_grid(self):
        from wows_autopilot.impact_aim_policy import _he_grid
        tables=json.loads((ROOT/'assets/fleet/cruiser-he.json').read_bytes())
        self.assertEqual(tables['source_sha256'],catalogue()['source_sha256'])
        self.assertEqual(set(tables['loadouts']),{'aim','aim_ifhe','ifhe'})
        for pid in GERMAN_LARGE_CRUISERS:
            aid=battery(pid)['shells']['HE']['id']
            normal=tables['tables'][str(aid)]
            for fit,detail in tables['loadouts'].items():
                changed=next(k for k,v in detail[str(aid)].items() if v!=normal.get(k))
                self.assertIsNotNone(_he_grid(aid,int(changed),fit))
                self.assertIsNone(_he_grid(aid,int(changed),'unbound'))

    def test_equipment_skills_and_ship_caps(self):
        self.assertEqual(set(PROFILES),MODULE_FLEET)
        self.assertEqual(len(PORT_SHIPS),24)
        self.assertEqual(effects()['source_sha256'],catalogue()['source_sha256'])
        self.assertEqual(MAX_CARDS,47)
        for reserved in (-1,7,26,True):
            with self.assertRaises(ValueError):desired_ship(reserved)
        cards=[dict(mode=m,ship_choice=i,count=999) for m in (2,1) for i in sorted(DUTY_CHOICES,reverse=True) if m==2 or i not in (8,18,19)]
        self.assertEqual(freeze_plan(dict(daily_plan=cards)),cards)
        for pid,(tier,n,barrels,sec,range_m) in PROFILES.items():
            with self.subTest(ship=pid):
                g=battery(pid)
                self.assertEqual(catalogue()['ships'][str(pid)]['level'],tier)
                self.assertEqual(fire_preferences(pid),(n,barrels))
                self.assertEqual(gun_count(pid),n)
                self.assertEqual(len(g['secondary']['mounts']),sec)
                self.assertEqual(g['hulls']['A_Hull']['secondary_m'],range_m)
                self.assertFalse(reload_validation(pid)['live_verified'])
                self.assertEqual(reload_validation(pid)['verified_ready_edges'],0)
                caps=consumable_profile_limits(ASYMMETRIC,pid)
                cruiser=pid in GERMAN_LARGE_CRUISERS
                pan_am=pid in PAN_AMERICAN_BATTLESHIPS
                self.assertEqual('auxiliary_boost' in caps,cruiser)
                self.assertEqual('combat_instruction' in caps,pan_am)
                self.assertEqual(role_for(pid).main_ammunition,'HE' if cruiser else 'keep_selected')
                self.assertEqual(unlimited_damage_control(pid),pan_am)
                self.assertEqual('Limited' in consumable_identity('damage_control',pid)['ident'],not pan_am)
                self.assertEqual(bool(spec(pid)),pan_am)
                self.assertEqual(len(g['torpedo']),0 if pan_am or pid==MACKENSEN else 4 if pid==PRINZ_RUPPRECHT else 2)

    def test_all_assemblies_with_real_engine_rudder_and_speed_signal(self):
        seen=set()
        for pid in PROFILES:
            for hull,layout in battery(pid)['hulls'].items():
                for gear in ((motion.STEER,), (motion.ENGINE,) if pid not in PAN_AMERICAN_BATTLESHIPS else ()):
                    with self.subTest(pid=pid,hull=hull,gear=gear):
                        f=fitted(pid,hull,gear,(motion.FLAG,))
                        proof=bind_motion_profile(f)
                        self.assertEqual(proof['hull'],hull)
                        fam=FleetModels(proof)
                        base=fam.base.inputs()
                        loaded,bundle=fam.for_world(None)
                        self.assertEqual(bundle['identity']['hull'],hull)
                        p=loaded.parameters
                        raw=catalogue()['ships'][str(pid)]['hull'][hull]['fields']
                        self.assertAlmostEqual(p.turning_radius_km,raw['turningRadius']/1000)
                        self.assertAlmostEqual(2/p.rudder_rate_per_second,raw['rudderTime']*(.8 if motion.STEER in gear else 1.)/1.305)
                        self.assertAlmostEqual(p.propulsion.max_forward,raw['maxSpeed']*(1+fam.base.engine['speedCoef'])*1.05)
                        observed=NS(mobility=(round(p.propulsion.max_forward,3),round(2/p.rudder_rate_per_second,3),False))
                        self.assertAlmostEqual(fam.for_world(observed)[0].parameters.propulsion.max_forward,
                                               p.propulsion.max_forward,delta=.001)
                        pose=MotionState(20.,20.,0.,0.,0.,0.,0.,0)
                        for _ in range(20):pose=loaded.advance(pose,Controls(4,2),.5)
                        self.assertGreater(pose.speed_knots,0.)
                        self.assertGreater(pose.heading_deg,0.)
                        seen.add((pid,hull))
        self.assertEqual(len(seen),20)
        with self.assertRaisesRegex(ValueError,'incompatible'):
            from_frame(fitted(IPIRANGA,gear=(motion.ENGINE,)))

    def test_module_layout_or_exact_bound_panel_no_default_upgrade(self):
        pid=ADMIRAL_SCHEER
        f=fitted(pid,'B_Hull',(motion.STEER,),skills=('defense_hp',),epic=('defense_hp',))
        owner=f['own_ship']
        owner['health']['maxHealth']+=500*7
        owner['mobility']={'rudderTime':dict(owner=778,baseValue=12.2*.8/1.305,currentValue=20.)}
        self.assertEqual(from_frame(f).hull_name,'B_Hull')
        del owner['loadout']['installed_modules']
        self.assertEqual(from_frame(f).hull_name,'B_Hull')
        owner['health']['maxHealth']=33150+500*7
        with self.assertRaisesRegex(ValueError,'conflicting'):from_frame(f)
        owner['mobility']['rudderTime']['owner']=777
        self.assertEqual(from_frame(f).hull_name,'A_Hull')
        del owner['health']
        with self.assertRaisesRegex(ValueError,'missing'):from_frame(f)
        owner['loadout']['installed_modules']=dict(owner=779,ship_id=pid,ids=[3646697264])
        with self.assertRaisesRegex(ValueError,'match own'):from_frame(f)

    def test_probe_export_is_bounded_and_filters_another_vessel(self):
        class Entry(dict):
            id=45
        other=Entry(moduleLayout=NS(shipId=IPIRANGA,installedModules=[123]))
        current=Entry(moduleLayout=NS(shipId=ADMIRAL_SCHEER,installedModules=[3646697264.,NS(id=32),None]))
        with tempfile.TemporaryDirectory() as tmp:
            hub=NS(getEntityCollections=lambda k:[other,current] if k=='moduleLayout' else [])
            scope=probe.TelemetryProbeTests().load(tmp,data_hub=hub,components=NS(moduleLayout='moduleLayout'))
            self.assertEqual(scope['own_installed_modules'](777,ADMIRAL_SCHEER),
                             dict(owner=777,ship_id=ADMIRAL_SCHEER,ids=[3646697264,32]))
            self.assertIsNone(scope['own_installed_modules'](777,LOS_ANDES))

    def test_secondary_branch_resolved_identically_for_both_ship_hulls(self):
        a,b=[secondary_battery(ADMIRAL_SCHEER,frame=fitted(ADMIRAL_SCHEER,h)) for h in ('A_Hull','B_Hull')]
        self.assertNotEqual(a['fullSideReference'],b['fullSideReference'])
        self.assertNotEqual(a['mounts'],b['mounts'])
        with self.assertRaises(ValueError):secondary_battery(ADMIRAL_SCHEER,hull='C_Hull')

    def test_neither_booster_nor_hp_multiplier_is_double_counted(self):
        f=fitted(MANTEUFFEL,'B_Hull',(TURRET,RELOAD),(SIGNAL,),
                 skills=('gm_turn','torpedo_damage','torpedo_speed','armament_reload_aa_damage',
                         'trigger_gm_atba_reload_ca'),epic=('gm_turn','armament_reload_aa_damage'))
        own=f['own_ship']
        own['health']['health']=own['health']['maxHealth']*.5
        proof=bind_motion_profile(f)
        static=fire_profile(proof,f)
        self.assertAlmostEqual(static['rotationScale'],1.15*.87*1.2)
        self.assertAlmostEqual(static['mainPeriod'],25*.88*.875)
        self.assertAlmostEqual(static['secondaryPeriodScale'],.95*.9*.875)
        self.assertAlmostEqual(static['secondaryRangeScale'],1.05*1.2)
        self.assertAlmostEqual(static['torpedo']['speed'],65*1.05)
        self.assertAlmostEqual(static['torpedo']['reload'],110*.875)
        own['consumables'].append(dict(icon='PCY087_AuxiliaryTorpedoArmamentBooster',currentState=3))
        active=fire_profile(proof,f)
        self.assertAlmostEqual(active['torpedo']['reload'],110*.875*.8)
        self.assertAlmostEqual(active['secondaryDamage']/static['secondaryDamage'],1.1)
        own['mobility']={k:dict(owner=778,currentValue=v) for k,v in
                         [('artilleryReloadTime',16.),('torpedoSpeed',69.2),('torpedoReloadTime',56.)]}
        real=fire_profile(proof,f)
        self.assertEqual(real['mainPeriod'],16.)
        self.assertEqual(real['torpedo']['reload'],56.)
        self.assertEqual(real['torpedo']['speed'],69.2)
        own['mobility']['artilleryReloadTime']['owner']=111
        self.assertEqual(fire_profile(proof,f)['mainPeriod'],static['mainPeriod'])
        changed=deepcopy(proof)
        changed['armament']['effects']['GMRotationSpeed']=45
        with self.assertRaisesRegex(ValueError,'fitted battery'):FleetModels(changed)

    def test_firing_abilities_and_table_binding_are_not_shared_by_tier(self):
        f=fitted(LOS_ANDES,'B_Hull',(UPGRADE,),(SIGNAL,),skills=('atba_range','gm_turn','trigger_speed_bb'))
        proof=bind_motion_profile(f)
        fit=fire_profile(proof,f)
        self.assertEqual(fit['rotationScale'],1.2)
        self.assertIsNone(fit['torpedo'])
        self.assertEqual(fit['secondaryRangeScale'],1.2*1.05*1.2)
        self.assertNotIn('speedCoef',proof['armament']['effects'])
        self.assertIn('triggerspeedbb',proof['armament']['conditional'])
        active=spec(LOS_ANDES)['modifiers']['GSMaxDist']
        self.assertAlmostEqual(fit['secondaryRangeScale']*7.95*active,14.42448)
        with self.assertRaisesRegex(ValueError,'matching own'):fire_profile(proof,fitted(IPIRANGA))
        for pid in GERMAN_LARGE_CRUISERS:
            g=fitted(pid,gear=(AIM,),skills=('he_penetration','gm_turn'))
            data=bind_motion_profile(g)['armament']
            self.assertEqual(he_profile(data,g),'aim_ifhe')
            g['own_ship']['fire_control']=dict(ammo_modifiers={'GMPenetrationCoeffHE':1})
            self.assertEqual(he_profile(data,g),'aim')


class IntegratedFittingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        duty.BindingTests.setUpClass()

    @unittest.skipUnless(shutil.which('node'),'native planner requires Node')
    def test_frame_to_worker_both_hulls_skill_switches_and_actual_slew(self):
        for pid,hull in ((ADMIRAL_SCHEER,'B_Hull'),(LOS_ANDES,'A_Hull')):
            cruiser=pid==ADMIRAL_SCHEER
            gear=[TURRET] if cruiser else [RELOAD]
            skills=('gm_turn','torpedo_speed','torpedo_damage') if cruiser else ('gm_turn','atba_range')
            data=fitted(pid,hull,gear,[SIGNAL],skills,epic=['gm_turn'])
            family=FleetModels(bind_motion_profile(data))
            bridge=DirectorTrainingBridge(ROOT,director.public_map(),interval=.5,motion_bundle=family.for_world(None)[1])
            bridge.fleet_models=family
            try:
                for seq in range(1,4):
                    args=director.observation(seq,seq+10,enemies=[director.enemy()])
                    world,f=args[:2]
                    world.ships[0].parameter_id=pid
                    world.mobility=(round(family.base.hull['maxSpeed']*(1.08 if seq==2 else 1.),3),None,False)
                    armed(f,pid,'HE' if cruiser else 'AP')
                    out=bridge.observe(*args)
                    report=out['proposal']['diagnostics']['director']['fittedBattery']
                    self.assertEqual(report['parameterId'],pid)
                    self.assertEqual(report['hull'],hull)
                    self.assertEqual(len(report['traverseDegPerS']),gun_count(pid))
                    self.assertAlmostEqual(report['traverseDegPerS'][0],6.5*1.15*1.2 if cruiser else 6.*.87*1.25)
                    self.assertAlmostEqual(report['mainPeriod'],20.5 if cruiser else 33.*.88)
                    self.assertEqual(report['torpedoSpeedKnots'],68.25 if cruiser else None)
            finally:
                bridge.close()

    def test_ability_identity_and_shell_switch_in_both_live_plan_modes(self):
        for pid in MODULE_FLEET:
            for mode in (duty.ASYM,duty.COOP):
                with self.subTest(ship=pid,mode=mode):
                    host,f=duty.BindingTests().fixture(mode,SHIP_CHOICES.index(pid))
                    plan=host.bind(f)
                    ui=BoundAsymmetricWeaponUI(plan)
                    w,actor,acq=load_main_pipeline(ROOT,max_shots=3,minimum_ready_guns=gun_count(pid),formal_ui=ui)
                    self.assertEqual(actor.core.battery_parameter,pid)
                    self.assertEqual(actor.core.installed_battery['ship'],pid)
                    self.assertEqual(actor.core.cruiser_he,pid in GERMAN_LARGE_CRUISERS)
                    self.assertEqual(set(actor.core.ammunition_profiles),{r['id'] for r in battery(pid)['shells'].values()})
                    armed(f.frame,pid,'HE')
                    actor.core.observe_ammunition(f.frame)
                    self.assertEqual(actor.core.ammo_type,'HE')
                    self.assertEqual(actor.core.ammo_id,battery(pid)['shells']['HE']['id'])

    def test_each_german_cruiser_can_substitute_the_native_auxiliary_booster_for_hydro(self):
        for pid in GERMAN_LARGE_CRUISERS:
            with self.subTest(pid=pid):
                host,f=duty.BindingTests().fixture(duty.COOP,SHIP_CHOICES.index(pid))
                ship=f.frame['own_ship']
                ship['consumables']=[v for v in ship['consumables'] if 'Sonar' not in v['icon']]
                icon='PCY087_AuxiliaryTorpedoArmamentBooster'
                ship['consumables'].append(dict(icon=icon,currentState=0,num=3))
                rows=f.frame['components']['global']['battleConsumable']
                rows[:]=[r for r in rows if r['data']['type']!=10]
                rows.append(dict(entity_id=703,data=dict(type=55,id=4202864560,ident='consumable_'+icon,
                    index=2,ownerSquadronId=-1,currentCharge=3,state=0,isLocked=False,
                    selectedActivationMode=1,cmd_name='CMD_CONSUMABLE_2',
                    command_binding=dict(state='observed',command_id=102,
                            keys=[dict(index=0,key='i',code=23,context='watercraft',mods=0,entity_id=845)]))))
                plan=host.bind(f)
                self.assertEqual(plan['consumable_limits']['hydro'],0)
                self.assertEqual(plan['consumable_limits']['auxiliary_boost'],3)
                self.assertNotIn('combat_instruction',plan['consumable_limits'])
                result=decode_consumable_observation(f.world,f.frame,f.world.game_clock+f.world.age_seconds,
                            'auxiliary_boost',battle_binding=plan['battle_binding'])
                self.assertEqual(result['key'],'i')
                self.assertNotEqual(result['trigger_reason'],'secondary_not_enabled_or_own_pose_unavailable')
                self.assertTrue('Limited' in consumable_identity('damage_control',pid)['ident'])
