"""Archived HUD shape plus explicitly synthetic window/formal overlays; no IO."""
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from wows_autopilot.auto_hud_readiness import classify_hud_readiness
from wows_autopilot.training_profile import FULL,ASYMMETRIC
from wows_autopilot.windows_input import WindowBinding

ROOT=Path(__file__).resolve().parents[1]


class AutoHudReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=ROOT/'evidence/telemetry/trials/director-training-20261205T175037Z/director-frames.jsonl'
        with path.open(encoding='utf8') as stream:frames=[json.loads(line) for line in stream]
        cls.loading=frames[0]
        cls.saved=next(frame for frame in frames
            if frame['components']['global']['camera'][0]['data'].get('isAnimating') is False)

    def fixture(self,formal=False):
        frame=copy.deepcopy(self.saved);limits=frame['probe_sampling']['capture_limits']
        stage=frame['components']['global']['stage'][0]['data']
        binding=WindowBinding(123,456,'D:/Games/World_of_Warships/bin/13699633/bin64/WorldOfWarships64.exe',
            round(stage['width']*stage['scale']),round(stage['height']*stage['scale']),
            dpi=144,coordinate_space='physical_client_pixels')
        secondary=bool(frame['components']['global']['shipATBA'][0]['data']['enabled'])
        plan={'capture_id':limits['id'],'capture_limits':copy.deepcopy(limits),'build':'13699633',
            'training_profile':FULL,'secondary_lock_authorized':secondary}
        # The actual observed HUD frame is reused; only the window handle/DPI
        # and formal overlay below are synthetic test bindings.
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        if formal:
            plan['training_profile']=ASYMMETRIC
            for row in (plan['capture_limits'],frame['probe_sampling']['capture_limits']):
                row.update(purpose=ASYMMETRIC,wall_seconds=2100,samples=4200)
            info=frame['components']['global']['battleInfo'][0]['data']
            info.update(battleType='observed-formal-name',battleTypeGameParamsId=4266503088,
                mapName='IDS_SPACES/15_NE_NORTH',scenario='asymm_2point_coop',isReplayPlaying=False)
            plan['battle_binding']={key:info[key] for key in ('battleType','battleTypeGameParamsId','mapName','scenario','isReplayPlaying')}
            plan['battle_binding'].update(source='local_GameParams_asymmetric_mode_map_scenario',build='13699633')
            plan['battle_identity']=self.identity(frame,binding)
        return plan,frame,binding,now

    def identity(self,frame,binding):
        return {'session':frame['session'],'battle_serial':frame['battle_serial'],
            'source_sequence':frame['sequence'],'source_game_clock':frame['game_clock'],
            'own_entity_id':frame['own_ship']['uiId'],'own_parameter_id':4074714928,
            'hwnd':binding.hwnd,'pid':binding.pid,'executable':binding.executable}

    def test_supported_special_ship_has_distinct_hud_identity(self):
        from dataclasses import asdict
        from tools.prepare_asymmetric_battle import staged_hud
        plan,frame,window,now=self.fixture(formal=True)
        del plan['battle_binding'],plan['battle_identity']
        frame['components']['global']['battleInfo'][0]['data'].update(battleType='EventBattle',
            battleTypeGameParamsId=4266503088,scenario='asymm_3point_coop',
            mapName='IDS_SPACES/23_SHARDS',isReplayPlaying=False)
        frame['own_ship']['parameter_binding']['parameter_id']=3319740208
        self.assertEqual(staged_hud(plan,frame,asdict(window),now)['marker']['own_parameter_id'],3319740208)
        frame['own_ship']['parameter_binding']['parameter_id']=3330225968
        self.assertFalse(staged_hud(plan,frame,asdict(window),now)['ready'])

    def test_staged_formal_hud_can_bind_without_an_existing_battle_identity(self):
        from dataclasses import asdict
        from tools.prepare_asymmetric_battle import staged_hud
        plan,frame,window,now=self.fixture(formal=True)
        del plan['battle_binding'],plan['battle_identity']
        info=frame['components']['global']['battleInfo'][0]['data']
        info.update(battleType='EventBattle',battleTypeGameParamsId=4266503088,
            scenario='asymm_3point_coop',mapName='IDS_SPACES/23_SHARDS',isReplayPlaying=False)
        result=staged_hud(plan,frame,asdict(window),now)
        self.assertTrue(result['ready'],result)
        self.assertFalse(result['marker']['independently_visually_observed'])
        info['scenario']='ST_Test'
        with self.assertRaises(ValueError):staged_hud(plan,frame,asdict(window),now)

    def test_archived_complete_hud_is_ready_without_manual_marker_or_delay(self):
        plan,frame,binding,now=self.fixture()
        before=copy.deepcopy((plan,frame))
        result=classify_hud_readiness(plan,frame,binding,now)
        self.assertTrue(result['ready'],result)
        marker=result['marker'];self.assertEqual(marker['source_sequence'],frame['sequence'])
        self.assertEqual(marker['capture_id'],plan['capture_id']);self.assertEqual(marker['hwnd'],123)
        self.assertTrue(marker['observed_hud']);self.assertFalse(marker['independently_visually_observed'])
        self.assertFalse(marker['gameplay_inputs_authorized']);self.assertFalse(result['sampling_started'])
        self.assertEqual((plan,frame),before)

    def test_no_guns_enemy_or_target_lock_is_required_to_start_navigation(self):
        plan,frame,binding,now=self.fixture()
        for key in ('gun','gunTarget','weapon','aimAssist','aimLock'):frame['components']['global'].pop(key,None)
        frame['visible_ships']=[];frame['components']['visible_entities']={}
        frame['own_ship'].pop('fire_control',None)
        self.assertTrue(classify_hud_readiness(plan,frame,binding,now)['ready'])

    def test_loading_frames_wait_instead_of_raising_or_authorizing_inputs(self):
        for value in (None,{}, {'schema':2,'battle_started':False}, {'schema':2,'battle_started':True}):
            plan,_,binding,now=self.fixture();result=classify_hud_readiness(plan,value,binding,now)
            with self.subTest(value=value):
                self.assertFalse(result['ready']);self.assertTrue(result['reasons'])
                self.assertIsNone(result['marker']);self.assertFalse(result['gameplay_inputs_authorized'])

    def test_actual_first_transition_waits_but_next_stable_frame_is_ready(self):
        plan,_,binding,_=self.fixture();frame=copy.deepcopy(self.loading)
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        result=classify_hud_readiness(plan,frame,binding,now)
        self.assertFalse(result['ready']);self.assertEqual(result['reason'],'own_playable_camera_not_ready')
        self.assertEqual(self.saved['sequence'],frame['sequence']+1)
        plan,frame,binding,now=self.fixture()
        self.assertTrue(classify_hud_readiness(plan,frame,binding,now)['ready'])

    def test_old_foreign_build_capture_map_or_replay_never_reuses_hud(self):
        for change in ('capture','build','map','scenario','replay','stale','future'):
            plan,frame,binding,now=self.fixture();info=frame['components']['global']['battleInfo'][0]['data']
            if change=='capture':frame['probe_sampling']['capture_limits']['id']='old-capture'
            elif change=='build':frame['game_version']='15,11,0,0'
            elif change=='map':info['mapName']='IDS_SPACES/15_NE_NORTH'
            elif change=='scenario':info['scenario']='domination_3point'
            elif change=='replay':info['isReplayPlaying']=True
            elif change=='stale':now+=timedelta(seconds=.751)
            else:now-=timedelta(seconds=.001)
            with self.subTest(change=change):self.assertFalse(classify_hud_readiness(plan,frame,binding,now)['ready'])

    def test_health_own_camera_and_self_vehicle_must_all_agree(self):
        for change in ('hp','dead','ship','camera','observing','transition','self'):
            plan,frame,binding,now=self.fixture();own=frame['own_ship'];groups=frame['components']['global']
            if change=='hp':own['health']['health']=0
            elif change=='dead':own['alive']=False
            elif change=='ship':own['parameter_binding']['parameter_id']=4276041424
            elif change=='camera':groups['camera'][0]['data']['observedShipId']+=1
            elif change=='observing':groups['camera'][0]['data']['observing']=True
            elif change=='transition':groups['camera'][0]['data']['isAnimating']=True
            else:groups['selfVehicle'][0]['entity_id']+=1
            with self.subTest(change=change):self.assertFalse(classify_hud_readiness(plan,frame,binding,now)['ready'])

    def test_actual_control_values_are_required_but_need_not_be_neutral(self):
        plan,frame,binding,now=self.fixture();cruise=frame['components']['global']['cruise']
        speed=next(row['data'] for row in cruise if row['data']['type']==0)
        rudder=next(row['data'] for row in cruise if row['data']['type']==1)
        speed.update(state=4,value=31.);rudder.update(state=-2,value=-.7)
        self.assertTrue(classify_hud_readiness(plan,frame,binding,now)['ready'])
        for row,key,value in ((speed,'state',5),(rudder,'state',3),(speed,'value',None),(rudder,'value',float('nan'))):
            original=row[key];row[key]=value
            self.assertFalse(classify_hud_readiness(plan,frame,binding,now)['ready']);row[key]=original
        cruise.append(copy.deepcopy(next(row for row in cruise if row['data']['type']==0)))
        self.assertFalse(classify_hud_readiness(plan,frame,binding,now)['ready'])

    def test_secondary_expected_state_and_new_physical_viewport_proof_are_required(self):
        plan,frame,binding,now=self.fixture();plan['secondary_lock_authorized']=not plan['secondary_lock_authorized']
        self.assertFalse(classify_hud_readiness(plan,frame,binding,now)['ready'])
        plan,frame,binding,now=self.fixture()
        legacy=WindowBinding(binding.hwnd,binding.pid,binding.executable,binding.width,binding.height)
        self.assertFalse(classify_hud_readiness(plan,frame,legacy,now)['ready'])
        frame['components']['global']['stage'][0]['data']['height']+=20
        self.assertFalse(classify_hud_readiness(plan,frame,binding,now)['ready'])

    def test_formal_binding_keeps_original_battle_context_and_mode(self):
        plan,frame,binding,now=self.fixture(formal=True)
        self.assertTrue(classify_hud_readiness(plan,frame,binding,now)['ready'])
        for change in ('session','serial','mode','window','regression','missing_identity'):
            p,f,b,at=self.fixture(formal=True)
            if change=='session':f['session']='other'
            elif change=='serial':f['battle_serial']+=1
            elif change=='mode':f['components']['global']['battleInfo'][0]['data']['battleTypeGameParamsId']=4273843120
            elif change=='window':p['battle_identity']['hwnd']+=1
            elif change=='regression':p['battle_identity']['source_sequence']=f['sequence']+1
            else:p.pop('battle_identity')
            with self.subTest(change=change):self.assertFalse(classify_hud_readiness(p,f,b,at)['ready'])

    def test_helper_performs_no_file_or_native_calls(self):
        plan,frame,binding,now=self.fixture()
        with (patch('builtins.open',side_effect=AssertionError('no file IO')),
              patch('ctypes.WinDLL',side_effect=AssertionError('no native API'))):
            self.assertTrue(classify_hud_readiness(plan,frame,binding,now)['ready'])


if __name__=='__main__':unittest.main()
