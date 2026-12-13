import copy
import json
from pathlib import Path
import unittest

from tests import test_training_scope as fixtures
from wows_autopilot.training_profile import (
    ASYMMETRIC, FULL, SHORT, resolve_training_profile, training_profile_limits, validate_profile_capture)
from wows_autopilot.training_scope import BoundedTrainingScope, validate_asymmetric_battle_binding


class AsymmetricScopeTests(unittest.TestCase):
    def binding(self, mode=4266503088):
        return {'battleType':'observed-client-mode-name','battleTypeGameParamsId':mode,
            'mapName':'IDS_SPACES/15_NE_NORTH','scenario':'asymm_2point_coop','isReplayPlaying':False}

    def fixture(self, **overrides):
        binding=self.binding()
        kwargs=dict(profile=ASYMMETRIC,capture_purpose=ASYMMETRIC,battle_binding=binding,
            map_name=binding['mapName'],duration_seconds=1800,max_navigation_inputs=1800,
            max_fire_events=200,max_clicks=400)
        kwargs.update(overrides)
        scope,world,frame,proposal=fixtures.TrainingScopeTests().fixture(**kwargs)
        frame['components']['global']['battleInfo'][0]['data']=copy.deepcopy(binding)
        frame['probe_sampling']['capture_limits'].update(purpose=ASYMMETRIC,wall_seconds=2100,samples=4200)
        world.map_name=binding['mapName']
        return scope,world,frame,proposal

    def observe(self, scope, world, frame):
        return scope.observe(world,frame,now_game=100,now_monotonic=50)

    def test_profile_is_separate_and_has_explicit_whole_battle_limits(self):
        caps=resolve_training_profile(ASYMMETRIC,capture_purpose=ASYMMETRIC)
        self.assertEqual((caps.max_duration_seconds,caps.max_navigation_inputs,caps.max_fire_events,caps.max_clicks),
            (1800,1800,200,400))
        self.assertEqual((caps.max_capture_wall_seconds,caps.max_capture_samples),(2100,4200))
        self.assertEqual(training_profile_limits(ASYMMETRIC)['capture_purpose'],ASYMMETRIC)
        for profile,purpose in ((None,ASYMMETRIC),(SHORT,ASYMMETRIC),(FULL,ASYMMETRIC),
                (ASYMMETRIC,None),(ASYMMETRIC,FULL),(ASYMMETRIC,'moving_aim_lab')):
            with self.subTest(profile=profile,purpose=purpose),self.assertRaises(ValueError):
                resolve_training_profile(profile,capture_purpose=purpose)

    def test_two_actual_local_modes_bind_map_scenario_and_source(self):
        for mode,provider in ((4273843120,'AsymBattles'),(4266503088,'AsymCoopBattles')):
            bound=validate_asymmetric_battle_binding(self.binding(mode),build='13699633',map_name='IDS_SPACES/15_NE_NORTH')
            self.assertEqual(bound['mode_provider'],provider)
            self.assertEqual(len(bound['gameparams_sha256']),64)
            self.assertEqual(len(bound['catalog_sha256']),64)

    def test_matching_current_frame_observes_and_original_lease_does_not_expand(self):
        scope,world,frame,proposal=self.fixture()
        lease=scope.lease(proposal,world,frame,now_game=100,now_monotonic=50)
        self.assertEqual(lease.effective_expires_at,101.5)
        self.assertEqual(lease.deadline_monotonic,51.5)
        self.assertEqual(scope.budget['limits']['fire_events'],200)
        self.assertEqual(scope.budget['consumable_limits'],dict(damage_control=0,repair=0,hydro=0))
        altered=scope.battle_binding;altered['scenario']='other'
        self.assertEqual(scope.battle_binding['scenario'],'asymm_2point_coop')

    def test_binding_is_required_and_training_cannot_borrow_it(self):
        with self.assertRaisesRegex(ValueError,'explicit asymmetric'):
            self.fixture(battle_binding=None)
        with self.assertRaisesRegex(ValueError,'belongs only'):
            fixtures.TrainingScopeTests().fixture(battle_binding=self.binding())
        scope,world,frame,_=fixtures.TrainingScopeTests().fixture()
        frame['components']['global']['battleInfo'][0]['data']=self.binding()
        with self.assertRaisesRegex(ValueError,'training/map'):self.observe(scope,world,frame)

    def test_wrong_mode_unlisted_scenario_and_training_map_do_not_get_scope(self):
        for key,value in (('battleTypeGameParamsId',4287474608),('battleTypeGameParamsId',4266503088.),
                ('battleTypeGameParamsId',True),('scenario','ST_Test'),('isReplayPlaying',True),
                ('mapName','IDS_SPACES/00_CO_OCEAN'),('battleType','')):
            with self.subTest(key=key),self.assertRaises(ValueError):
                binding=dict(self.binding(),**{key:value})
                self.fixture(battle_binding=binding,map_name=binding['mapName'])

    def test_a_map_listed_for_one_mode_is_not_assumed_valid_for_other(self):
        catalog=json.loads((Path(__file__).resolve().parents[1]/'output/map-catalog.json').read_text())
        space=next(key for key,entry in catalog['maps'].items()
            if {v['mode_parameter_id'] for v in entry['variants']}=={4266503088})
        binding=self.binding(4273843120);binding['mapName']=space
        with self.assertRaisesRegex(ValueError,'not declared'):
            validate_asymmetric_battle_binding(binding,build='13699633',map_name=space)

    def test_current_frame_cannot_change_observed_type_mode_map_or_scenario(self):
        for key,value in (('battleType','another-client-name'),('battleTypeGameParamsId',4273843120),
                ('battleTypeGameParamsId',4266503088.),('mapName','IDS_SPACES/18_NE_ICE_ISLANDS'),
                ('scenario','asymm_3point_coop'),('isReplayPlaying',True),('isReplayPlaying',0)):
            scope,world,frame,_=self.fixture();frame['components']['global']['battleInfo'][0]['data'][key]=value
            with self.subTest(key=key,value=value),self.assertRaisesRegex(ValueError,'bound active asymmetric'):
                self.observe(scope,world,frame)

    def test_capture_purpose_and_quotas_revalidated_on_every_frame(self):
        for key,value in (('purpose',FULL),('purpose','field_capture'),('samples',4201),
                ('wall_seconds',2100.01),('samples',True)):
            scope,world,frame,_=self.fixture();frame['probe_sampling']['capture_limits'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.observe(scope,world,frame)
        limits={'id':'asym','purpose':ASYMMETRIC,'wall_seconds':2100,'samples':4200}
        self.assertEqual(validate_profile_capture(ASYMMETRIC,limits).name,ASYMMETRIC)

    def test_large_profile_does_not_extend_source_freshness_or_monotonic_budget(self):
        scope,world,frame,_=self.fixture();self.observe(scope,world,frame)
        with self.assertRaisesRegex(ValueError,'expired'):
            scope.observe(world,frame,now_game=100.751,now_monotonic=50.751)
        scope,world,frame,_=self.fixture()
        with self.assertRaisesRegex(ValueError,'deadline'):
            scope.observe(world,frame,now_game=100,now_monotonic=1850.01)
        for override in ({'duration_seconds':1801},{'max_navigation_inputs':1801},
                {'max_fire_events':201},{'max_clicks':401},
                {'allowed_actions':('consumable',),'fire_modes':(),'max_fire_events':0,'max_clicks':0,
                    'max_navigation_inputs':0,'consumable_limits':{'repair':5}}):
            with self.subTest(override=override),self.assertRaises(ValueError):self.fixture(**override)

    def test_missing_local_definition_or_wrong_build_cannot_authorize(self):
        path=Path(__file__).resolve().parents[1]/'output/map-catalog.json'
        for mutation in ('build','definition','source'):
            catalog=json.loads(path.read_text())
            if mutation=='build':catalog['build']='another-build'
            elif mutation=='definition':catalog['local_mode_definitions']=[]
            else:catalog['gameparams_sha256']=''
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                validate_asymmetric_battle_binding(self.binding(),build='13699633',
                    map_name='IDS_SPACES/15_NE_NORTH',catalog=catalog)


if __name__=='__main__':unittest.main()
