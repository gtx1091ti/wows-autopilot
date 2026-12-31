"""Open-water duty uses the fleet director and shared aim, never the knife director."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from tests import test_daily_duty as duty
from tests import test_fleet_runtime as fleet
from tests import test_director_training_bridge as bridge
from tools.prepare_asymmetric_battle import make_stage
from tools.run_director_training import combat_stack, initial_secondary_state
from wows_autopilot.asymmetric_battle_plan import BoundAsymmetricWeaponUI, validate_bound_plan
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.fire_budget import GunboatReservations
from wows_autopilot.fleet_loadout import fire_profile
from wows_autopilot.fleet_motion import bind_motion_profile, FleetModels
from wows_autopilot.fleet_weapons import battery, gun_count
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.ship_identity import (OPEN_WATER_GUNBOATS, SHIP_CHOICES, BARBIANO,
    KHABAROVSK, DELNY, MARCEAU, SCHLIEFFEN, KLEBER)
from wows_autopilot.ship_roles import role_for, main_target_permitted
from wows_autopilot.training_profile import ASYMMETRIC, training_profile_limits
from wows_autopilot.training_scope import BoundedTrainingScope

ROOT=Path(__file__).resolve().parents[1]


def scope_for(plan):
    identity=plan['battle_identity']
    events=plan['max_main_fire_events']
    switches=plan.get('max_main_mode_keys',0)
    actions=['navigation','camera','fire']
    if plan['combat_profile']['main_ammunition']=='HE':
        actions.append('main_he')
    if switches:actions.append('main_fire_mode')
    return dict(capture_id=plan['capture_id'],session=identity['session'],
                battle_serial=identity['battle_serial'],build='13699633',
                own_parameter_id=identity['own_parameter_id'],own_entity_id=identity['own_entity_id'],
                map_name=plan['battle_binding']['mapName'],start_monotonic=10,
                duration_seconds=plan['training_seconds'],allowed_actions=actions,
                max_navigation_inputs=plan['max_navigation_inputs'],fire_modes=['salvo'],
                max_fire_events=events,max_clicks=events*2,max_main_mode_keys=switches,
                profile=ASYMMETRIC,capture_purpose=ASYMMETRIC,battle_binding=plan['battle_binding'])


class GunboatDuty(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        duty.BindingTests.setUpClass()

    def trial(self,pid,mode=duty.ASYM,automatic=True,shots=200):
        choice=SHIP_CHOICES.index(pid)
        host,f=duty.BindingTests().fixture(mode,choice)
        f.stage.update(make_stage(f.stage['capture_id'],seconds=90,shots=shots,role_default=automatic),deployed=True)
        ready=duty.staged_hud(f.stage,f.frame,f.window,f.now)
        self.assertTrue(ready['ready'],ready)
        self.assertTrue(ready['marker']['secondary_not_applicable'])
        self.assertEqual(initial_secondary_state(ready['marker'],destroyer=True,enabled=False,formal=True),
                         (False,False))
        plan=host.bind(f)
        args=host.args()
        args.shots=plan['max_main_fire_events']
        args.secondary=False
        validate_bound_plan(plan,args)
        return plan,args,f

    def test_auto_and_explicit_grants_both_daily_modes(self):
        self.assertEqual(OPEN_WATER_GUNBOATS,(MARCEAU,BARBIANO,KHABAROVSK,DELNY))
        for pid in OPEN_WATER_GUNBOATS:
            for mode in (duty.ASYM,duty.COOP):
                with self.subTest(ship=pid,mode=mode):
                    plan,args,f=self.trial(pid,mode)
                    self.assertEqual(role_for(pid).solver,'open_water_gunnery')
                    self.assertIs(combat_stack(plan,True)[2],CombatRuntime)
                    self.assertEqual(plan['minimum_ready_guns'],gun_count(pid))
                    self.assertEqual(plan['max_secondary_locks'],0)
                    self.assertEqual(plan['max_main_fire_events'],360)
                    self.assertEqual(plan['max_main_fire_clicks'],720)
                    self.assertEqual(plan.get('max_main_mode_keys',0),90 if pid==BARBIANO else 0)
                    self.assertNotIn('ship_depth_charge_ammo',plan)
                    self.assertNotIn('auxiliary_boost',plan['consumable_limits'])
                    self.assertFalse(plan['secondary_lock_authorized'])
                    fields=scope_for(plan)
                    scope=BoundedTrainingScope(**fields)
                    self.assertEqual(scope.budget['limits']['fire_events'],360)
                    for action in ('secondary_lock','torpedo_trial','weapon_selection','depth_charge'):
                        bad=dict(fields,allowed_actions=fields['allowed_actions']+[action])
                        with self.assertRaises(ValueError):BoundedTrainingScope(**bad)
                    for setting in (dict(max_main_fire_clicks=721),dict(open_water_default_events=359),
                                    dict(max_main_fire_events=361),dict(secondary_lock_authorized=True)):
                        with self.assertRaises(ValueError):validate_bound_plan(dict(plan,**setting),args)
                    if pid!=BARBIANO:
                        bad=dict(fields,allowed_actions=['camera','fire','navigation'])
                        with self.assertRaises(ValueError):BoundedTrainingScope(**bad)
                        with self.assertRaises(ValueError):
                            validate_bound_plan(dict(plan,max_main_mode_keys=1),args)
                    else:
                        with self.assertRaises(ValueError):
                            validate_bound_plan(dict(plan,allow_sap_mode=False),args)
            small,_,_=self.trial(pid,automatic=False,shots=2)
            self.assertEqual(small['max_main_fire_events'],2)
            self.assertEqual(small['max_main_fire_clicks'],4)
            self.assertFalse(small['open_water_default_events'])
            self.assertEqual(small.get('max_main_mode_keys',0),2 if pid==BARBIANO else 0)
        for pid in (SCHLIEFFEN,KLEBER,None):
            self.assertEqual(training_profile_limits(ASYMMETRIC,parameter_id=pid)['max_fire_events'],200)

    def test_sandbox_keeps_only_the_bound_gunboat_salvo_review(self):
        from wows_autopilot.battle_status import status_snapshot
        from wows_autopilot.sandbox_replay_codec import SandboxReplayWriter,iter_frames
        _,_,trial=self.trial(MARCEAU)
        old=dict(lag=.22,serverTimersKnown=False,sources=[{'id':23}],
                 shells=[dict(shotId=17,source='23',eta=4.7)])
        fresh=dict(old,state='observed')
        dormant=dict(state='unavailable',reason='no source')
        def publish(**extra):
            return status_snapshot('sample',dict(strategy=dict(openWater={},**extra)),trial.world)
        current=publish(salvoObservation=fresh)
        self.assertEqual(current['salvo_observation'],fresh)
        self.assertEqual(publish(salvoReview=old)['salvo_observation'],fresh)
        self.assertIsNone(publish(salvoReview={'shells':[1]})['salvo_observation'])
        withheld=publish(salvoObservation=dormant,salvoReview=old)
        self.assertEqual(withheld['salvo_observation'],dormant)
        self.assertNotIn('salvoReview',current['open_water'])
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'check.jsonl.zst'
            with SandboxReplayWriter(file) as writer:
                for entry in (current,current,withheld):writer.write_frame(entry)
            self.assertEqual([f['salvo_observation'] for f in iter_frames(file,strict=True)],
                             [fresh,fresh,dormant])

    def test_start_gate_keeps_actual_secondary_batteries_on(self):
        for marker,expected in ((dict(secondary_on_observed=True),(False,True)),
                (dict(secondary_off_observed=True,secondary_restore_pending=True),(True,False))):
            self.assertEqual(initial_secondary_state(marker,destroyer=False,enabled=True,formal=True),expected)
        with self.assertRaises(ValueError):
            initial_secondary_state(dict(secondary_not_applicable=True),destroyer=False,enabled=True,formal=True)
        with self.assertRaises(ValueError):
            initial_secondary_state(dict(secondary_off_observed=True),destroyer=True,enabled=False,formal=True)

    def test_overrun_restart_and_interrupted_append_do_not_refund_attempts(self):
        plan,_,_=self.trial(BARBIANO)
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            journal=GunboatReservations(folder,plan,2,'salvo')
            with self.assertRaises(FileExistsError):GunboatReservations(folder,plan,2,'salvo')
            with self.assertRaises(ValueError):journal.reserve({'fire_mode':'single'})
            journal.reserve({'fire_mode':'salvo','token':'first'})
            journal.reserve({'fire_mode':'salvo','token':'second','interrupted':True})
            with self.assertRaises(ValueError):journal.reserve({'fire_mode':'salvo'})
            rows=[json.loads(row) for row in journal.path.read_bytes().splitlines()]
            self.assertEqual([row['attempt'] for row in rows[1:]],[1,2])
            self.assertEqual(journal.clicks,4)
        with tempfile.TemporaryDirectory() as tmp:
            journal=GunboatReservations(Path(tmp),plan,2,'salvo')
            journal.path.write_bytes(b'partial data')
            with self.assertRaises(ValueError):journal.reserve({'fire_mode':'salvo'})
            self.assertTrue(journal.failed)

    def test_factory_observed_HE_or_both_SAP_modes_with_incomplete_receipt(self):
        for pid in OPEN_WATER_GUNBOATS:
            with self.subTest(ship=pid):
                plan,args,s=self.trial(pid)
                _,actor,_=load_main_pipeline(ROOT,max_shots=args.shots,minimum_ready_guns=gun_count(pid),
                    minimum_shot_gap=0,require_fast_weapon=True,exclusive_main_view=True,
                    formal_ui=BoundAsymmetricWeaponUI(plan))
                core=actor.core
                self.assertFalse(core.destroyer_he)
                self.assertFalse(core.cruiser_he)
                self.assertEqual(actor.max_shots,360)
                if pid==BARBIANO:
                    self.assertEqual([m.penetration_mm for m in core.sap_modes],[26,34])
                    self.assertAlmostEqual(fire_profile(plan['motion_loadout'],s.frame)['mainPeriod'],3.)
                else:
                    self.assertFalse(core.sap_modes)
                    self.assertEqual(core.ammo_type,'AP')
                s.frame['own_ship']['fire_control']['ammo_parameters']['main']=None
                core.observe_ammunition(s.frame)
                if pid==BARBIANO:
                    self.assertTrue(core.impact_wait)
                    self.assertFalse(fire_profile(plan['motion_loadout'],s.frame)['modeConfirmed'])
                kind='CS_ALT' if pid==BARBIANO else 'HE'
                fleet.armed(s.frame,pid,kind)
                self.assertTrue(core.observe_ammunition(s.frame))
                self.assertFalse(core.impact_wait)
                self.assertEqual(core.surface_round.ammo,battery(pid)['shells'][kind]['id'])
                self.assertEqual(core.surface_round.penetration_mm,34 if pid==BARBIANO else 21 if pid==MARCEAU else 22)
                if pid==BARBIANO:
                    loadout=fire_profile(plan['motion_loadout'],s.frame)
                    self.assertTrue(loadout['modeConfirmed'])
                    self.assertAlmostEqual(loadout['mainPeriod'],3.71)

    def test_range_rule_applies_to_gunboats_only(self):
        for pid in OPEN_WATER_GUNBOATS:
            self.assertTrue(main_target_permitted(pid,'Destroyer',8))
            self.assertTrue(main_target_permitted(pid,'Destroyer',9.62,reach=11.5))
            self.assertFalse(main_target_permitted(pid,'Destroyer',11.501,reach=11.5))
            for invalid in (None,False,float('nan'),float('inf'),0,-1):
                self.assertFalse(main_target_permitted(pid,'Destroyer',invalid))
            self.assertFalse(main_target_permitted(pid,None,7))
            for kind in ('Cruiser','Battleship','AirCarrier'):
                self.assertTrue(main_target_permitted(pid,kind,11))
        for pid in (SCHLIEFFEN,KLEBER):
            self.assertTrue(main_target_permitted(pid,'Destroyer',12))

    def test_live_adapter_keeps_navigation_through_a_missing_F_mode_observation(self):
        pid=BARBIANO
        models=FleetModels(bind_motion_profile(fleet.frame(pid,[])))
        worker=DirectorTrainingBridge(ROOT,bridge.public_map(),motion_bundle=models.for_world(None)[1])
        worker.fleet_models=models
        self.addCleanup(worker.close)
        for i,kind in enumerate(('CS',None,'CS_ALT','CS'),1):
            target=bridge.enemy()
            target.map_xy=(.5+8/36,.5)
            values=list(bridge.observation(i,10.+i,enemies=[target]))
            world,frame,motion=values[:3]
            world.ships[0].parameter_id=pid
            world.ships[0].map_xy=(.5,.5)
            values[2]=replace(motion,north=18.,speed_knots=32.)
            fleet.armed(frame,pid,kind=kind or 'CS')
            if not kind:frame['own_ship']['fire_control']['ammo_parameters']['main']=None
            proposal=worker.observe(*values)['proposal']
            self.assertEqual(proposal['strategy']['mode'],'open_water_gunnery')
            self.assertIsNotNone(proposal['execution']['steeringProposal'])
            self.assertFalse(proposal['weaponReleaseAuthorized'])
            if not kind:
                self.assertIsNone(proposal['execution']['fireTarget'])
                self.assertEqual(proposal['diagnostics']['mainHoldReason'],'awaiting_confirmed_main_round')
            else:
                self.assertEqual(proposal['execution']['fireTarget'],'9')
                self.assertAlmostEqual(proposal['diagnostics']['director']['fittedBattery']['mainPeriod'],
                                       3.71 if kind=='CS_ALT' else 3.)
