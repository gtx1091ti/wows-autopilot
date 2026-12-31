"""Explicit formal stage/bind and mock shared-host lifecycle; no game inputs."""
import copy
from contextlib import ExitStack,redirect_stdout
from datetime import datetime,timedelta,timezone
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tools import run_director_training as host
from tools import prepare_asymmetric_battle as prepare
from tools import run_asymmetric_battle as runner
from wows_autopilot import asymmetric_battle_plan as contract
from wows_autopilot.training_profile import ASYMMETRIC
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.map_visualization import MapVisualizationAssets
from tests import test_consumable_training_execution as consumable_fixtures
from tests import test_director_recovery_host as host_fixtures

ROOT=Path(__file__).resolve().parents[1]


class ReplayReceiptTests(unittest.TestCase):
    def test_late_motion_seed_is_new_even_when_the_planner_did_not_finish(self):
        # Sleeping Giant frame 745 showed proposal 744 before the step.
        world=NS(sequence=745,game_clock=2552.4345063949004,source_session='s',battle_serial=2)
        display=dict(source_frame=745,decision_source=dict(sourceSequence=744))
        fields=dict(sequence=745,game_clock=world.game_clock,session='s',battle_serial=2)
        sample=NS(**fields)
        self.assertEqual(host.sandbox_motion_sample(None,world,display),(None,False))
        for mismatch in [dict(sequence=744),dict(game_clock=2552.),dict(session='other'),dict(battle_serial=1)]:
            r=NS(_motion_sample=NS(**{**fields,**mismatch}))
            self.assertEqual(host.sandbox_motion_sample(r,world,display),(None,False))
        r=NS(_motion_sample=sample)
        self.assertEqual(host.sandbox_motion_sample(r,world,display),(sample,True))
        display['motion_seed']=dict(sequence=745,clock=world.game_clock)
        self.assertEqual(host.sandbox_motion_sample(r,world,display),(sample,False))

    def test_runtime_error_trace_has_bounded_repeats(self):
        with patch('wows_autopilot.error_log.record') as record:
            for n in range(1,1025):
                host.report_runtime_failure(dict(total=n,source_frame=n,error='simulated',
                                                 traceback='example traceback'),'fixture',0)
            self.assertEqual(record.call_count,11)
            self.assertEqual(record.call_args_list[0].kwargs['source_frame'],1)
            self.assertEqual(record.call_args_list[-1].kwargs['total'],1024)
            self.assertIn('example traceback',record.call_args.args[2])

    def test_port_reservation_never_infers_ocr_from_location_or_claims_a_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            path=folder/'port-queue-attempt.json'
            attempt=dict(capture_id='trial',point=[720,30],state='reserved')
            for obj in (attempt,dict(attempt,detector='solo_header',ocr_loaded=0),
                        dict(attempt,detector='ocr',ocr_loaded=True,capture_id='other')):
                path.write_text(json.dumps(obj))
                self.assertIsNone(host.port_reservation_summary(folder,'trial'))
            for loaded in (True,False):
                path.write_text(json.dumps(dict(attempt,detector='solo_header',ocr_loaded=loaded)))
                self.assertEqual(host.port_reservation_summary(folder,'trial'),
                                 dict(kind='port_queue_reservation',detector='solo_header',ocr_loaded=loaded))

    def test_selected_card_id_survives_replay_compaction_only_when_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            path=folder/'port-queue-attempt.json'
            for value in (4074714928,3319740208,3330225968,'3319740208'):
                path.write_text(json.dumps(dict(state='reserved',capture_id='a',selected_ship_id=value,
                                                detector='solo_header',ocr_loaded=True)))
                result=host.port_reservation_summary(folder,'a')
                if value in (4074714928,3319740208):
                    self.assertEqual(result['selected_ship_id'],value)
                else:self.assertIsNone(result)

    def test_partial_input_receipt_keeps_the_original_status_and_sequence(self):
        for kind in ('shot_input_deferred','shot_input_deferred_for_focus','shot_input_failed'):
            event=dict(kind=kind,number=4,input_inserted=False,input_error='private path',
                       input_progress={'mouse_down_attempts':0})
            self.assertIsNone(host.compact_ui_receipt(event))
            event.update(input_inserted=True,input_progress=dict(mouse_down_attempts=1,
                         completed_clicks=1,sequence_complete=False))
            result=host.compact_ui_receipt(event)
            self.assertEqual((result['kind'],result['number']),(kind,4))
            self.assertTrue(result['input_inserted'])
            self.assertFalse(result['sequence_complete'])
            self.assertNotIn('input_error',result)

    def test_menu_and_slot_confirmations_are_independent_of_button_insertion(self):
        record=host.compact_ui_receipt
        self.assertIsNone(record(dict(kind='scoped_input',input_inserted=True)))
        self.assertIsNone(record(dict(kind='support_acknowledgment',action=dict(kind='consumable'))))
        event=dict(kind='support_acknowledgment',action=dict(kind='secondary_lock',target_id=21),
                   confirmed=False,sequence=125,ack_elapsed_s=.8)
        self.assertEqual(record(event),dict(kind='secondary_marker_receipt',source_frame=125,
                                          target_id=21,confirmed=False,elapsed_s=.8))
        event['confirmed']=True
        self.assertTrue(record(event)['confirmed'])
        self.assertIsNone(record(dict(kind='torpedo_cycle',action='adjust_view')))
        view=record(dict(kind='torpedo_cycle',action='waiting_reload',target='123',
            solution={'camera_yaw':175.,'launchers':[{'launcher':0,'bearing':175.,'path':[1,2,3]}]}))
        self.assertEqual(view['rows'][0]['bearing'],175.)
        self.assertNotIn('path',view['rows'][0])
        row=record(dict(kind='torpedo_cycle',action='return',confirmed_launchers=[1],
                        reason='reload_confirmed',solution={'large':True},target='123'))
        self.assertEqual(row['observed_reloads'],[1])
        self.assertNotIn('solution',row)
        self.assertEqual(record(dict(kind='torpedo_slot_trial',phase='completed'))['phase'],'completed')


class AsymmetricPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):consumable_fixtures.ConsumableTrainingExecutionTests.setUpClass()

    def fixture(self,*,consumables=True,secondary=True):
        helper=consumable_fixtures.ConsumableTrainingExecutionTests();f=helper.fixture()
        info=f.frame['components']['global']['battleInfo'][0]['data']
        info.update(battleType='observed-asymmetric-type',battleTypeGameParamsId=4266503088,
            scenario='asymm_2point_coop',mapName='IDS_SPACES/15_NE_NORTH',isReplayPlaying=False)
        f.frame['own_ship']['fire_control']=dict(selected_ammo_ids=dict(main=4171219760))
        staged=prepare.make_stage('asym-plan-fixture',seconds=90,shots=2,secondary=secondary,consumables=consumables)
        staged.update(deployed=True,source_sha256='fixture',staged_fields_sha256='fixture',runtime_source_hashes={})
        f.frame['probe_sampling'].update(capture_limits=copy.deepcopy(staged['capture_limits']),capture_elapsed_wall_seconds=10.)
        f.frame['components']['global']['shipATBA']=[{'entity_id':f.frame['own_ship']['uiId'],'data':{'enabled':secondary}}]
        for name,charges in [('damage_control',3),('repair',9),('hydro',2)]:helper.state(f.frame,name,0,charges)
        f.world=helper.world(f.frame)
        # Explicit synthetic current effective range evidence, crosschecked by
        # the real decoder; these are not observations from the archived battle.
        f.world=__import__('dataclasses').replace(f.world,native_unit_km=.03)
        f.frame['minimap_length_conversion']={'source':'ui.getLengthOnMiniMap','samples':[
            {'world_length_native':n,'minimap_length':n*.002} for n in (50.,100.,200.)]}
        f.frame['own_ship']['weapon_ranges']={'schema':1,'state':'observed','collection_complete':True,
            'capture_id':staged['capture_id'],'session':f.world.source_session,'battle_serial':f.world.battle_serial,
            'source_frame':f.world.sequence,'game_version':f.frame['game_version'],'own_ui_id':f.world.own_id,
            'own_parameter_id':4074714928,'read_started_game_clock':f.world.game_clock,
            'read_finished_game_clock':f.world.game_clock,'rows':[
                {'ui_entity_id':501,'owner_id':f.world.own_id,'parameter_key':'artilleryMaxDist',
                 'parameter_id':'artilleryMaxDist','current_value':19.806,'circle_radius':19.806/.03*.002}]}
        now=datetime.fromisoformat(f.frame['utc']).replace(tzinfo=timezone.utc)
        window=dict(hwnd=123,pid=456,executable='D:/Games/World_of_Warships/bin/13699633/bin64/WorldOfWarships64.exe',width=3840,height=2160,dpi=144,coordinate_space='physical_client_pixels')
        hud=dict(observed_hud=True,capture_id=staged['capture_id'],session=f.world.source_session,
            battle_serial=f.world.battle_serial,hwnd=123,
            **({'secondary_on_observed':True} if secondary else {'secondary_off_observed':True}))
        # Explicit synthetic geometry for binding-contract tests. Real alpha
        # geometry/source transformation has its own dedicated tests.
        f.world=__import__('dataclasses').replace(f.world,map_width_km=48.,map_height_km=48.)
        assets=MapVisualizationAssets(ROOT).resolve(info['mapName'],frame=f.frame)
        envelope=dict(usable_for_local_navigation=True,public_map=dict(mapName=info['mapName'],
            calibrationId='synthetic-binding-contract',source='synthetic geometry, not live clearance',
            frame='centered_east_north_km',widthKm=48.,heightKm=48.,obstacles=[],searchWaypoints=[{'x':0.,'n':0.}]),
            report=dict(source_session=f.world.source_session,battle_serial=f.world.battle_serial,source_frame=f.world.sequence,
                image=assets['asset']['minimap'],source_manifest=assets['manifest'],synthetic_fixture=True))
        return NS(frame=f.frame,world=f.world,stage=staged,hud=hud,window=window,envelope=envelope,now=now)

    def bind(self,f,authorize=True):
        return contract.bind_staged_plan(f.stage,f.frame,f.world,f.hud,f.window,f.envelope,
            authorize_execution=authorize,now_utc=f.now)

    def args(self,**changes):return NS(seconds=90,shots=2,fire_mode='salvo',navigation=True,secondary=True,consumables=True,**changes)

    def test_formal_binding_can_start_with_confirmed_disabled_secondary(self):
        f=self.fixture()
        f.frame['components']['global']['shipATBA'][0]['data']['enabled']=False
        f.hud.update(secondary_on_observed=False,secondary_off_observed=True,secondary_restore_pending=True)
        bound=self.bind(f)
        self.assertTrue(bound['initial_hud']['secondary_restore_pending'])
        self.assertFalse(bound['initial_hud']['secondary_on_observed'])
        f.frame['components']['global']['shipATBA']=[]
        with self.assertRaises(ValueError):
            self.bind(f)

    def test_first_hud_persists_the_exact_frame_before_controller_start(self):
        f=self.fixture();plan=self.bind(f)
        with tempfile.TemporaryDirectory() as tmp,patch.object(prepare,'ROOT',Path(tmp)):
            (Path(tmp)/'output').mkdir()
            result=prepare.save_binding(plan,f.frame,True)
            folder=Path(tmp)/'evidence/telemetry/trials'/plan['capture_id']
            self.assertEqual(json.loads((folder/'asymmetric-bind-frame.json').read_text(encoding='utf8')),f.frame)
            self.assertEqual(json.loads(Path(result['plan']).read_text(encoding='utf8'))['battle_identity'],plan['battle_identity'])
            with self.assertRaisesRegex(ValueError,'already bound'):prepare.save_binding(plan,f.frame,True)

    def test_prequeue_stage_has_no_battle_or_input_authority(self):
        plan=prepare.make_stage('queue-stage')
        self.assertEqual(plan['capture_limits']['purpose'],ASYMMETRIC)
        self.assertEqual((plan['training_seconds'],plan['max_main_fire_events'],plan['max_main_fire_clicks']),(1800,200,400))
        self.assertEqual((plan['capture_limits']['wall_seconds'],plan['capture_limits']['samples']),(2100,4200))
        self.assertFalse(plan['deployed']);self.assertFalse(plan['director_asymmetric_authorized'])
        self.assertNotIn('battle_binding',plan)
        with self.assertRaises(ValueError):contract.validate_bound_plan(plan,self.args())

    def test_bound_initial_consumable_limits_are_min_of_dual_source_charges_and_formal_cap(self):
        f=self.fixture();plan=self.bind(f)
        self.assertEqual(plan['consumable_limits'],dict(damage_control=3,repair=4,hydro=2))
        self.assertEqual(contract.validate_bound_plan(plan,self.args()),plan['public_map'])
        self.assertEqual(contract.validate_asymmetric_frame(f.frame,plan,now_utc=f.now),(f.world.source_session,f.world.battle_serial))
        self.assertFalse(plan['stop_recovery_authorized']);self.assertFalse(plan['secondary_shutdown_authorized'])
        self.assertEqual(plan['battle_identity']['source_sequence'],f.world.sequence)

    def test_preview_cannot_be_used_as_execution_authority(self):
        plan=self.bind(self.fixture(),False)
        self.assertEqual(plan['stage'],'battle_bound')
        with self.assertRaisesRegex(ValueError,'director_asymmetric_authorized'):contract.validate_bound_plan(plan,self.args())

    def test_zuckerhoff_uses_its_own_identity_through_formal_binding(self):
        from dataclasses import replace
        from wows_autopilot.ship_identity import VON_ZUCKERHOFF as alias
        f=self.fixture()
        own=f.frame['own_ship']
        own['parameter_binding']['parameter_id']=alias
        own['weapon_ranges']['own_parameter_id']=alias
        f.hud['own_parameter_id']=alias
        f.world=replace(f.world,ships=tuple(replace(s,parameter_id=alias) if s.own else s for s in f.world.ships))
        plan=self.bind(f)
        self.assertEqual(plan['battle_identity']['own_parameter_id'],alias)
        self.assertEqual(plan['initial_weapon_range_observation']['binding']['own_parameter_id'],alias)
        contract.validate_bound_plan(plan,self.args())
        contract.validate_asymmetric_frame(f.frame,plan,now_utc=f.now)
        own['parameter_binding']['parameter_id']=4074714928
        with self.assertRaisesRegex(ValueError,'own binding changed'):
            contract.validate_asymmetric_frame(f.frame,plan,now_utc=f.now)

    def test_formal_binding_requires_initial_main_range_and_preserves_exact_proof(self):
        f=self.fixture();plan=self.bind(f)
        self.assertEqual(plan['initial_weapon_range_observation']['main_range_km'],19.806)
        self.assertEqual(plan['initial_weapon_range_sha256'],contract.digest(plan['initial_weapon_range_observation']))
        f.frame['own_ship'].pop('weapon_ranges')
        with self.assertRaisesRegex(ValueError,'main weapon range'):self.bind(f)
        plan['initial_weapon_range_observation']['main_range_km']=30
        with self.assertRaisesRegex(ValueError,'main weapon range'):contract.validate_bound_plan(plan,self.args())

    def test_foreign_initial_range_proof_rejected_even_with_recomputed_report_digest(self):
        plan=self.bind(self.fixture());proof=plan['initial_weapon_range_observation']
        proof['binding']['source_frame']+=1
        plan['initial_weapon_range_sha256']=contract.digest(proof)
        with self.assertRaisesRegex(ValueError,'main weapon range'):contract.validate_bound_plan(plan,self.args())

    def test_wrong_hud_window_secondary_mode_and_capture_rejected_before_binding(self):
        for change in ('hud','window','secondary','mode','scenario','capture','profile','stale'):
            f=self.fixture()
            if change=='hud':f.hud['observed_hud']=False
            elif change=='window':f.window['hwnd']=999
            elif change=='secondary':f.hud['secondary_on_observed']=False
            elif change=='mode':f.frame['components']['global']['battleInfo'][0]['data']['battleTypeGameParamsId']=4287474608
            elif change=='scenario':f.frame['components']['global']['battleInfo'][0]['data']['scenario']='ST_Test'
            elif change=='capture':f.frame['probe_sampling']['capture_limits']['id']='foreign'
            elif change=='profile':f.stage['capture_limits']['purpose']='moving_aim_lab'
            else:f.now+=timedelta(seconds=1)
            with self.subTest(change=change),self.assertRaises(ValueError):self.bind(f)

    def test_source_disagreement_never_grants_consumable_budget(self):
        f=self.fixture()
        row=next(r for r in f.frame['components']['global']['battleConsumable'] if 'RegenCrew' in r['data']['ident'])
        row['data']['currentCharge']=1
        with self.assertRaisesRegex(ValueError,'dual-source'):self.bind(f)

    def test_missing_or_foreign_map_never_becomes_empty_ocean(self):
        for change in ('unavailable','source_frame','map','width'):
            f=self.fixture()
            if change=='unavailable':f.envelope['usable_for_local_navigation']=False
            elif change=='source_frame':f.envelope['report']['source_frame']+=1
            elif change=='map':f.envelope['public_map']['mapName']='IDS_SPACES/00_CO_OCEAN'
            else:f.envelope['public_map']['widthKm']=36
            with self.subTest(change=change),self.assertRaises(ValueError):self.bind(f)

    def test_bound_plan_budget_map_and_provenance_cannot_be_relabelled(self):
        for change in ('duration','fire','consumable','consumable_source','map','battle','training','cleanup'):
            f=self.fixture();plan=self.bind(f)
            if change=='duration':plan['training_seconds']=1801
            elif change=='fire':plan['minimum_ready_guns']=1
            elif change=='consumable':plan['consumable_limits']['repair']=5
            elif change=='consumable_source':plan['initial_consumable_observations']['repair']['binding']['capture_id']='foreign'
            elif change=='map':plan['public_map']['widthKm']=36
            elif change=='battle':plan['battle_binding']['scenario']='ST_Test'
            elif change=='training':plan['training_profile']='full_battle_training'
            else:plan['stop_recovery_authorized']=True
            with self.subTest(change=change),self.assertRaises(ValueError):contract.validate_bound_plan(plan,self.args())

    def test_formal_host_checks_map_source_files_and_installed_configuration(self):
        f=self.fixture();plan=self.bind(f)
        with patch.object(host,'validate_installed_sources',return_value={'fixture':'hash'}) as sources:
            scope,_=host.validate_asymmetric_plan(plan,self.args());self.assertEqual(scope['maximum_events'],2);sources.assert_called_once()
        plan['public_map_report']['image']['sha256']='0'*64
        with patch.object(host,'validate_installed_sources') as sources,self.assertRaisesRegex(ValueError,'map source'):
            host.validate_asymmetric_plan(plan,self.args())
        sources.assert_not_called()

    def test_runner_requires_execute_and_does_not_call_core_from_help_or_missing_authority(self):
        with patch.object(runner.host,'main') as core,self.assertRaisesRegex(ValueError,'--execute'):runner.main([])
        core.assert_not_called()

    def test_automatic_entry_points_forward_mode_to_runtime(self):
        plan={'capture_id':'fixture','authorized_fire_modes':['salvo'],'training_seconds':90,
              'max_main_fire_events':2}
        from wows_autopilot.ship_identity import SCHLIEFFEN, LIBERTAD, NAPOLI, NAPOLI_B, LATOUCHE_TREVILLE
        for pid,flags,enabled in [(SCHLIEFFEN,['--next-battle','--auto-queue'],True),(SCHLIEFFEN,['--take-over'],True),
                              (SCHLIEFFEN,['--take-over','--no-torpedoes'],False),(SCHLIEFFEN,[],False),
                              (SCHLIEFFEN,['--torpedoes'],True),(LIBERTAD,['--torpedoes'],False),
                              (LIBERTAD,['--next-battle','--auto-queue'],False),(LIBERTAD,['--take-over'],False),
                              (NAPOLI,['--take-over'],True),(NAPOLI_B,['--take-over'],True),
                              (LATOUCHE_TREVILLE,['--take-over'],True)]:
            plan['battle_identity']={'own_parameter_id':pid}
            with self.subTest(flags=flags,ship=pid),ExitStack() as stack:
                stack.enter_context(redirect_stdout(io.StringIO()))
                stack.enter_context(patch.object(prepare,'stage',return_value=dict(plan,probe_activation='next')))
                stack.enter_context(patch.object(prepare,'await_binding',return_value={'plan':'fixture'}))
                stack.enter_context(patch.object(runner.subprocess,'run'))
                stack.enter_context(patch.object(runner.host,'read',return_value=plan))
                core=stack.enter_context(patch.object(runner.host,'main'))
                warm=stack.enter_context(patch.object(runner,'_warm_geometry',return_value=1.2))
                runner.main(['--execute',*flags])
                self.assertEqual(warm.call_count,int('--auto-queue' in flags))
                self.assertEqual('--torpedo-cycle-trial' in core.call_args.args[0],enabled)

    def test_formal_installed_fields_cannot_disable_journal_or_map_observations(self):
        plan=prepare.make_stage('fields-guard');fields={'capture_limits':plan['capture_limits'],
            'enable_projection_queries':True,'enable_fast_projection':True,'include_diagnostics':False,
            'inspect_ship_motion':False,'record_battle_journal':True,'include_projection_map_positions':True}
        for key in ('record_battle_journal','include_projection_map_positions'):
            changed=dict(fields,**{key:False})
            with patch.object(host,'read',return_value=changed),self.subTest(key=key),self.assertRaisesRegex(ValueError,'journal and map'):
                host.validate_installed_sources(plan)


class AsymmetricHostLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):host_fixtures.DirectorRecoveryHostTests.setUpClass()

    def run_case(self,reason):
        helper=host_fixtures.DirectorRecoveryHostTests();f=helper.fixture();f.capture_elapsed_base=0.
        f.plan=prepare.make_stage(f.capture,seconds=20,shots=0,secondary=False,consumables=False)
        # These isolated lifecycle cases intentionally exercise manual-marker
        # waiting; automatic current-frame readiness has separate coverage.
        f.plan['automatic_hud_start']=False
        from tests.controls_fixture import proof
        f.plan['control_preflight']=proof()
        frame=helper.frame(f);info=frame['components']['global']['battleInfo'][0]['data']
        frame['components']['battle_controls']=f.plan['control_preflight']['profile']
        info.update(battleType='observed-asymmetric-type',battleTypeGameParamsId=4266503088,
            scenario='asymm_2point_coop',mapName='IDS_SPACES/15_NE_NORTH',isReplayPlaying=False)
        binding=contract.observed_battle_binding(frame)
        # This lifecycle test uses a synthetic paused HUD, not a loadout capture.
        from wows_autopilot.fleet_motion import bind_motion_profile
        f.plan['motion_loadout']=bind_motion_profile(dict(game_version='13699633',own_ship=dict(
            parameter_binding={'parameter_id':4074714928},loadout=dict(
              modernizations=[{'iconPath':'url:../modernization_icons/icon_modernization_PCM024_Engine_Mod_II.png'}],
              signals=[],commander_skills=[]))))
        f.plan.update(stage='battle_bound',deployed=True,director_asymmetric_authorized=True,battle_binding=binding,
            initial_weapon_range_observation={'main_range_km':19.806},
            battle_identity=dict(session=f.context[0],battle_serial=f.context[1],own_entity_id=frame['own_ship']['uiId'],
                own_parameter_id=4074714928,source_sequence=frame['sequence'],source_game_clock=frame['game_clock'],hwnd=123,pid=456,
                executable='D:/Games/World_of_Warships/bin/13699633/bin64/WorldOfWarships64.exe'),consumable_limits=dict(damage_control=0,repair=0,hydro=0),
            public_map_report={'image':{'relative_path':'assets/maps/13699633/15_NE_north/minimap.png'}})
        arena={'mapName':binding['mapName'],'widthKm':48.,'heightKm':48.,'obstacles':[]}
        actor=NS(shots=[],active_shot=None,packets=0,checks=[],drain_events=lambda:[])
        weapons=NS(ui_schema={});order=[]
        runtime=NS(world=NS(telegraph=1,rudder_command=1,speed_knots=12.,sequence=1),frame=frame,
            accepted_decisions=0,discarded_decisions=0,projections=0,decision=None,drain_events=lambda:[])
        runtime.halt_inputs=lambda io:order.append('halt_inputs');runtime.close=lambda io:order.append('runtime_close')
        if reason=='resize':
            f.backend.binding=host.WindowBinding(123,456,f.plan['battle_identity']['executable'],
                3840,2160,144,'physical_client_pixels')
            candidate=host.WindowBinding(123,456,f.backend.binding.executable,1600,900,96,'physical_client_pixels')
            def verify_window():
                if f.clock.now>=50.5 and f.backend.binding!=candidate:
                    raise host.ViewportChanged(candidate)
            f.backend.assert_target=verify_window
            runtime.invalidate_viewport=lambda io:order.append('discard_view')
            runtime.drain_viewport_worker=lambda:True
            runtime.accept_viewport=lambda b,n:order.append(('accept_view',b.width,b.height,b.dpi,n))
        def step(*args):
            if reason=='resize':
                if f.clock.now<50.5:
                    f.clock.now=50.5
                    return
                order.append(('resumed',args[0]['sequence']))
            if reason=='failure':raise ValueError('fixture guard failure')
            if reason=='terminal':(source/'pause.json').write_text('original terminal receipt');return
            f.clock.now+=20
        runtime.step=step
        def map_guard(*args,**kwargs):
            order.append('map_guard')
            if reason=='map_changed':raise ValueError('fixture navigation map shifted')
            return {'state':'frozen_navigation_map_binding_verified'}
        provider=NS(close=lambda:order.append('provider_close'))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'probe';source.mkdir()
            for rel in ('assets/fleet/motion.json','assets/fleet/loadout-effects.json',
                        'assets/ui/13699633/schlieffen-reload-seconds.json','output/live-motion-profile.json','output/controlled-motion-candidate-v9.json'):
                (root/rel).parent.mkdir(parents=True,exist_ok=True)
                (root/rel).write_bytes((Path(__file__).resolve().parents[1]/rel).read_bytes())
            def read(path):
                name=Path(path).name
                if name=='asymmetric-battle-live-plan.json':return f.plan
                if name=='live-window.json':return dict(hwnd=123,pid=456,executable=f.plan['battle_identity']['executable'],width=3840,height=2160,dpi=144,coordinate_space='physical_client_pixels')
                if name=='asymmetric-hud-ready.json':return dict(observed_hud=reason!='no_hud',capture_id=f.capture,
                    session=f.context[0],battle_serial=f.context[1],hwnd=123,secondary_off_observed=True)
                if name=='snapshot.json':
                    current=copy.deepcopy(frame);index=int((f.clock.now-50.)/.5+1e-8)
                    if reason=='resize' and index>=2:
                        current['components']['global']['stage'][0]['data'].update(width=1600,height=900,
                            scale=1,widthNotScaled=1600,heightNotScaled=900)
                    current.update(sequence=index+1,game_clock=100.+index*.5,
                        utc=(f.utc_base+timedelta(seconds=index*.5)).replace(tzinfo=None).isoformat(sep=' '))
                    current['probe_sampling'].update(capture_elapsed_wall_seconds=index*.5,capture_samples_before_frame=index)
                    return current
                if name=='live-motion-profile.json':return helper.profile
                if name=='fields.json':return {'capture_limits':f.plan['capture_limits']}
                if name.startswith('journal-'):return {'state':'closed'}
                return None
            def terminal(*args,**kwargs):
                if reason=='terminal' and (source/'pause.json').exists():return {'recognized':True,'state':'battle_inactive_outcome_unverified'},frame
                return None,None
            def forbidden(*args,**kwargs):raise AssertionError('formal unfinished battle must never run gameplay cleanup')
            def bound_input(backend, *, independent_pulses):
                self.assertIs(backend, f.backend)
                self.assertIs(independent_pulses, True)
                return f.raw

            with ExitStack() as stack,redirect_stdout(io.StringIO()):
                for obj,name,value in ((host,'ROOT',root),(host,'SOURCE',source),(host,'read',read),(host,'datetime',f.date),
                    (host,'sha',lambda p:'fixture'),(host,'source_hashes',lambda:{}),
                    (host,'load_shared_motion',lambda *a:(NS(parameters=host.MotionParameters(**helper.profile['parameters'])),{'identity':{'fixture':'lifecycle-only'}})),
                    (host,'validate_asymmetric_plan',lambda *a:({'maximum_events':0,'maximum_clicks':0,'requested_clicks':0},{})),
                    (host,'validate_bound_plan',lambda *a:arena),
                    (host,'validate_navigation_map_binding',map_guard),
                    (host,'snapshot_sources',lambda *a:{}),(host,'snapshot_installed_probe',lambda *a:{}),(host,'finalize_archive',lambda *a:{}),
                    (host,'collect_probe_journal',lambda *a:{'state':'closed'}),(host,'publish_status',lambda *a:None),
                    (host,'BattleSandbox',lambda:NS(map_assets=None,update=lambda *a,**k:{'source_frame':a[2].sequence})),
                    (host,'Win32Backend',lambda *a,**k:f.backend),(host,'BoundedInput',bound_input),
                    (host,'load_main_pipeline',lambda *a,**k:(weapons,actor,NS())),
                    (host,'DirectorTrainingBridge',lambda *a,**k:provider),(host,'CombatLoop',lambda *a,**k:NS()),
                    (host,'CombatRuntime',lambda *a,**k:runtime),(host,'recover_stop',forbidden),(host,'shutdown_secondary',forbidden),
                    (host,'observe_training_terminal',terminal)):
                    stack.enter_context(patch.object(obj,name,value))
                stack.enter_context(patch.object(host.time,'monotonic',side_effect=lambda:f.clock.now))
                stack.enter_context(patch.object(host.time,'sleep',side_effect=f.clock.sleep))
                report=host.main(['--execute','--navigation','--seconds','20','--shots','0','--wait-seconds','1'],battle_mode='asymmetric')
            self.assertEqual(f.backend.events,[])
            self.assertTrue((source/'pause.json').exists())
            trial=root/'evidence/telemetry/trials'/f.capture
            for name in ('director-frames.jsonl','director-training.jsonl','director-projections.jsonl','battle-sandbox.jsonl.zst','director-training-summary.json','director-public-map.json'):
                self.assertTrue((trial/name).exists(),name)
            return report,order

    def test_resize_skips_old_geometry_and_waits_for_two_fresh_frames(self):
        report,order=self.run_case('resize')
        self.assertIsNone(report['failure'])
        self.assertEqual(order.count('discard_view'),1)
        self.assertIn(('accept_view',1600,900,96,4),order)
        self.assertEqual([o for o in order if isinstance(o,tuple) and o[0]=='resumed'],[('resumed',4)])

    def test_formal_timeout_is_unfinished_without_stop_or_secondary_toggle(self):
        report,_=self.run_case('timeout')
        self.assertEqual(report['completion'],'asymmetric_limit_reached_unfinished')
        self.assertTrue(report['unfinished_battle_takeover_required']);self.assertFalse(report['stopped_observed'])

    def test_formal_runtime_guard_failure_does_not_trigger_training_cleanup(self):
        report,_=self.run_case('failure')
        self.assertEqual(report['failure'],'fixture guard failure');self.assertTrue(report['unfinished_battle_takeover_required'])

    def test_formal_terminal_skips_cleanup_and_does_not_assert_victory(self):
        report,_=self.run_case('terminal')
        self.assertEqual(report['completion'],'battle_inactive_outcome_unverified')
        self.assertIsNone(report['failure']);self.assertFalse(report['unfinished_battle_takeover_required'])

    def test_missing_hud_expires_without_creating_execution_scope(self):
        report,_=self.run_case('no_hud')
        self.assertIn('HUD expired',report['failure']);self.assertIsNone(report['scope_budget'])

    def test_changed_navigation_transform_prevents_creating_execution_scope(self):
        report,order=self.run_case('map_changed')
        self.assertEqual(report['failure'],'fixture navigation map shifted')
        self.assertIsNone(report['scope_budget'])
        self.assertEqual(order,['map_guard','provider_close'])


if __name__=='__main__':unittest.main()
