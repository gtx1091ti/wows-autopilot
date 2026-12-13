"""Synthetic mode/capture overlays on an archived training inactivity pair."""
import copy
from dataclasses import replace
from datetime import timedelta
import unittest

from tests import test_training_terminal as fixtures
from wows_autopilot.training_profile import ASYMMETRIC, FULL
from wows_autopilot.training_terminal import classify_bound_battle_end


class AsymmetricTerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.TrainingTerminalTests.setUpClass()

    def fixture(self):
        status,pause,frame,world,kwargs=fixtures.TrainingTerminalTests().fixture()
        limits=dict(kwargs['limits'],purpose=ASYMMETRIC,wall_seconds=2100,samples=4200)
        for record in (status,pause):record['capture_limits']=copy.deepcopy(limits)
        frame['probe_sampling']['capture_limits']=copy.deepcopy(limits)
        binding={'battleType':'observed-asymmetric-type','battleTypeGameParamsId':4266503088,
            'mapName':'IDS_SPACES/15_NE_NORTH','scenario':'asymm_2point_coop','isReplayPlaying':False}
        frame['components']['global']['battleInfo'][0]['data'].update(binding)
        world=replace(world,map_name=binding['mapName'],mode=binding['battleType'])
        kwargs.update(profile=ASYMMETRIC,battle_binding=binding,limits=limits,map_name=binding['mapName'])
        return status,pause,frame,world,kwargs

    def test_formal_pair_only_means_inactive_never_victory_or_disconnection_proof(self):
        status,pause,frame,world,kwargs=self.fixture()
        result=classify_bound_battle_end(status,pause,frame,world,**kwargs)
        self.assertTrue(result['recognized'])
        self.assertEqual(result['state'],'battle_inactive_outcome_unverified')
        self.assertEqual(result['battle_binding']['battleTypeGameParamsId'],4266503088)
        self.assertEqual(result['training_profile'],ASYMMETRIC)
        self.assertEqual(result['battle_outcome'],'unknown')
        for key in ('victory_verified','disconnect_distinguished','weapon_release_authorized','gameplay_inputs_authorized'):
            self.assertFalse(result[key])

    def test_explicit_profile_and_binding_are_both_required(self):
        for change in ({'battle_binding':None},{'profile':None},{'profile':FULL}):
            status,pause,frame,world,kwargs=self.fixture();kwargs.update(change)
            with self.subTest(change=change):
                self.assertFalse(classify_bound_battle_end(status,pause,frame,world,**kwargs)['recognized'])

    def test_only_valid_local_mode_map_scenario_can_be_bound(self):
        for key,value in (('battleTypeGameParamsId',4287474608),('scenario','ST_Test'),
                ('mapName','IDS_SPACES/00_CO_OCEAN'),('isReplayPlaying',True)):
            status,pause,frame,world,kwargs=self.fixture();kwargs['battle_binding'][key]=value
            with self.subTest(key=key):
                self.assertFalse(classify_bound_battle_end(status,pause,frame,world,**kwargs)['recognized'])

    def test_latest_frame_five_fields_and_types_must_match_original_binding(self):
        for key,value in (('battleType','changed'),('battleTypeGameParamsId',4273843120),
                ('battleTypeGameParamsId',4266503088.),('mapName','IDS_SPACES/18_NE_ICE_ISLANDS'),
                ('scenario','asymm_3point_coop'),('isReplayPlaying',0)):
            status,pause,frame,world,kwargs=self.fixture()
            frame['components']['global']['battleInfo'][0]['data'][key]=value
            with self.subTest(key=key,value=value):
                result=classify_bound_battle_end(status,pause,frame,world,**kwargs)
                self.assertFalse(result['recognized'])
                self.assertIn('bound_original_active_asymmetric_frame_required',result['reasons'])

    def test_formal_does_not_weaken_pause_pair_context_or_freshness(self):
        for mutation in ('pair','context','stale','samples','capture','inactive_frame'):
            status,pause,frame,world,kwargs=self.fixture()
            if mutation=='pair':pause['reason']='host_finished'
            elif mutation=='context':status['session']=pause['session']='foreign'
            elif mutation=='stale':kwargs['now_utc']+=timedelta(seconds=3)
            elif mutation=='samples':status['captured_samples']=pause['captured_samples']=4200
            elif mutation=='capture':frame['probe_sampling']['capture_limits']['id']='foreign'
            else:frame['battle_started']=False
            with self.subTest(mutation=mutation):
                self.assertFalse(classify_bound_battle_end(status,pause,frame,world,**kwargs)['recognized'])

    def test_disconnect_explicit_stop_and_budget_exhaustion_are_not_terminal_receipts(self):
        for reason in ('disconnect','battle_quit_during_capture','capture_limit_reached','persistent_pause_requested'):
            status,pause,frame,world,kwargs=self.fixture();status['reason']=pause['reason']=reason
            with self.subTest(reason=reason):
                result=classify_bound_battle_end(status,pause,frame,world,**kwargs)
                self.assertFalse(result['recognized']);self.assertFalse(result['victory_verified'])


if __name__=='__main__':unittest.main()
