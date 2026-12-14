"""Synthetic fast-domain timing on real versioned weapon component shapes."""
import copy
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from tests import test_structured_main_aim as aim_fixtures
from tests import test_main_weapon_executor as actor_fixtures
from wows_autopilot.fast_weapon_observation import decode_fast_weapon_observation, FAST_STATE, WAIT_STATE, WEAPON_COMPONENTS
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
from wows_autopilot.world_state import WorldBuilder


ROOT = Path(__file__).resolve().parents[1]


class FastWeaponObservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf8'))
        cls.lock = load_reviewed_main_lock(ROOT, allow_multi_target=True)
        cls.ranging = load_reviewed_ranging(ROOT)
        path = ROOT/'evidence/telemetry/trials/director-training-20261205T110806Z/director-frames.jsonl'
        cls.frame_template = next(f for f in (json.loads(l) for l in path.read_text(encoding='utf8').splitlines()) if f['sequence'] == 56)

    def fixture(self):
        frame = copy.deepcopy(self.frame_template)
        utc = datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        world = WorldBuilder().build(frame, utc)
        target = self.lock.observe(frame).target_id
        capture = frame['probe_sampling']['capture_limits']['id']
        now = world.game_clock+.4
        own = frame['own_ship']
        hostile = [dict(uiId=s['uiId'], teamId=s['teamId'], alive=s['alive']) for s in frame['visible_ships']
                   if s.get('alive') in (True, 1) and s['teamId'] != own['teamId']]
        entities = {str(s['uiId']): {'target': copy.deepcopy(frame['components']['visible_entities'][str(s['uiId'])]['target'])}
                    for s in hostile}
        global_ = {name: copy.deepcopy(frame['components']['global'][name]) for name in WEAPON_COMPONENTS}
        camera = global_['camera'][0]['data']
        payload = {'schema': 1, 'state': 'observed', 'capture_id': capture, 'session': world.source_session,
                   'battle_serial': world.battle_serial, 'source_frame': world.sequence, 'projection_tick': 101,
                   'request_id': capture+':test', 'game_version': frame['game_version'], 'own_ui_id': own['uiId'],
                   'own_parameter_id': own['parameter_binding']['parameter_id'],
                   'read_started_game_clock': now-.006, 'read_finished_game_clock': now-.004,
                   'own_ship': copy.deepcopy(own), 'visible_ships': hostile,
                   'visible_hostile_count': len(hostile), 'target_snapshot_complete': True,
                   'components': {'global': global_, 'visible_entities': entities}}
        reference = {'state': 'observed', 'target_ui_id': target, 'read_started_game_clock': now-.009,
                     'read_finished_game_clock': now-.007, 'camera': copy.deepcopy(camera),
                     'target': copy.deepcopy(entities[str(target)]['target'])}
        projection = {'request_id': payload['request_id'], 'projection_game_clock': now-.01,
                      'target_reference': reference}
        reply = {'capture_id': capture, 'session': world.source_session, 'battle_serial': world.battle_serial,
                 'context': (world.source_session, world.battle_serial, target), 'source_frame': world.sequence,
                 'projection_tick': 101, 'game_clock': now-.012, 'projection': projection, 'own_weapon': payload}
        return NS(frame=frame, world=world, target=target, capture=capture, now=now, reply=reply, payload=payload)

    def decode(self, f):
        return decode_fast_weapon_observation(f.reply, f.world, f.frame, f.target, f.now,
            capture_id=f.capture, ui_schema=self.schema, lock_decoder=self.lock,
            ranging_semantics=self.ranging, ammo_id=4171219760)

    def test_bound_asymmetric_four_contact_weapon_sample_uses_real_decoders(self):
        from wows_autopilot.ship_identity import SCHLIEFFEN, VON_ZUCKERHOFF
        for pid in (SCHLIEFFEN,VON_ZUCKERHOFF):
            with self.subTest(parameter_id=pid):
                self._bound_weapon_sample(pid)

    def _bound_weapon_sample(self,pid):
        from tools.prepare_asymmetric_battle import make_stage
        from wows_autopilot.asymmetric_battle_plan import BoundAsymmetricWeaponUI, observed_battle_binding
        self.lock=type(self).lock
        f=self.fixture()
        for row in (f.frame,f.payload):
            row['own_ship']['parameter_binding']['parameter_id']=pid
        f.payload['own_parameter_id']=pid
        plan=make_stage('asymmetric-battle-fixture');f.capture=plan['capture_id']
        f.frame['probe_sampling']['capture_limits']=plan['capture_limits']
        f.frame['components']['global']['battleInfo'][0]['data'].update(battleType='observed-asymmetric-type',
            battleTypeGameParamsId=4266503088,mapName='IDS_SPACES/15_NE_NORTH',scenario='asymm_2point_coop',isReplayPlaying=False)
        plan.update(stage='battle_bound',director_asymmetric_authorized=True,battle_binding=observed_battle_binding(f.frame),
            battle_identity=dict(session=f.frame['session'],battle_serial=f.frame['battle_serial'],own_entity_id=f.world.own_id,
                own_parameter_id=pid,source_sequence=f.world.sequence,source_game_clock=f.world.game_clock))
        scope=BoundAsymmetricWeaponUI(plan)
        self.lock=load_reviewed_main_lock(ROOT,allow_multi_target=True,formal_ui=scope)
        self.ranging=load_reviewed_ranging(ROOT,formal_ui=scope)
        for data in (f.payload,f.reply):data['capture_id']=f.capture
        for data in (f.reply['projection'],f.payload):data['request_id']=f.capture+':test'
        hostiles=f.payload['visible_ships'];entities=f.payload['components']['visible_entities']
        while len(hostiles)<4:
            peer=dict(hostiles[0],uiId=999000+len(hostiles));hostiles.append(peer)
            entities[str(peer['uiId'])]={'target':{'flags':0}}
        f.payload['visible_hostile_count']=len(hostiles)
        f.frame['utc']=datetime.now(timezone.utc).isoformat()
        self.assertEqual(self.decode(f)['state'],FAST_STATE)
        self.assertTrue(self.ranging.supports(f.frame,f.target))
        self.assertEqual(self.lock.observe(f.frame).target_id,f.target)
        self.assertEqual(f.frame['own_ship']['parameter_binding']['parameter_id'],pid)
        other=copy.deepcopy(f.frame)
        other['own_ship']['parameter_binding']['parameter_id']=3319740208 if pid==4074714928 else 4074714928
        self.assertIsNone(self.lock.observe(other))
        self.assertFalse(self.ranging.supports(other,f.target))
        peer=next(s for s in hostiles if s['uiId']!=f.target)
        entities[str(peer['uiId'])]['target']['flags']=self.schema['main_lock_bit_candidate']
        self.assertEqual(self.decode(f)['state'],WAIT_STATE)
        f.frame['components']['global']['battleInfo'][0]['data']['scenario']='ST_Test'
        self.assertFalse(self.ranging.supports(f.frame,f.target))
        self.assertIsNone(self.lock.observe(f.frame))

    def test_fast_domain_does_not_refresh_world_or_compatibility_frame_clock(self):
        f = self.fixture(); original = copy.deepcopy(f.frame)
        decoded = self.decode(f)
        self.assertEqual(decoded['state'], FAST_STATE, decoded)
        self.assertEqual(f.frame, original)
        self.assertEqual(decoded['weapon_frame']['game_clock'], f.world.game_clock)
        self.assertEqual(decoded['weapon_frame']['sequence'], f.world.sequence)
        self.assertAlmostEqual(f.now-decoded['observed_at'], .006)
        self.assertAlmostEqual(f.now-f.world.game_clock, .4)
        self.assertEqual(decoded['ui']['weapon_observation_id'], decoded['release_observation']['observation_id'])
        self.assertEqual(decoded['lock'].target_id, f.target)
        self.assertFalse(decoded['weapon_release_authorized'])

    def test_missing_stale_ammo_or_lock_never_fall_back_to_ready_full_frame(self):
        mutations = [lambda f: setattr(f, 'reply', None),
                     lambda f: f.reply.pop('own_weapon'),
                     lambda f: setattr(f, 'now', f.now+.2),
                     lambda f: f.payload['own_ship']['fire_control']['selected_ammo_ids'].update(main=4172268336),
                     lambda f: f.payload['components']['visible_entities'][str(f.target)]['target'].update(flags=0)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                f = self.fixture();mutate(f)
                decoded = self.decode(f)
                self.assertEqual(decoded['state'], WAIT_STATE, decoded)
                self.assertFalse(decoded['full_frame_weapon_fallback_allowed'])
                self.assertNotIn('weapon_frame', decoded)

    def test_foreign_capture_battle_own_or_packet_id_is_rejected(self):
        mutations = [lambda f: f.reply.update(capture_id='foreign'),
                     lambda f: f.payload.update(battle_serial=99),
                     lambda f: f.payload.update(own_ui_id=99),
                     lambda f: f.payload.update(request_id='another-request'),
                     lambda f: f.payload.update(projection_tick=102)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                f = self.fixture();mutate(f)
                with self.assertRaises(ValueError):self.decode(f)

    def test_camera_transition_or_incomplete_lock_collection_waits(self):
        mutations = [lambda f: f.payload['components']['global']['camera'][0]['data'].update(isAnimating=True),
                     lambda f: f.payload['components']['global']['camera'][0]['data'].update(yaw=0.),
                     lambda f: f.payload.update(target_snapshot_complete=False),
                     lambda f: f.payload.update(visible_hostile_count=99)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                f = self.fixture();mutate(f)
                self.assertEqual(self.decode(f)['state'], WAIT_STATE)

    def test_hoop_flight_and_ui_are_from_same_fast_observation(self):
        f = self.fixture()
        f.payload['components']['global']['aimAssist'][0]['data']['collisionTime'] = 6.7
        f.payload['own_ship']['fire_control']['hoop']['hitPos']['y'] += 1
        decoded = self.decode(f)
        self.assertEqual(decoded['state'], FAST_STATE, decoded)
        self.assertEqual(decoded['flight_time_s'], 6.7)
        self.assertEqual(decoded['release_observation']['hoop'], f.payload['own_ship']['fire_control']['hoop'])
        self.assertNotEqual(decoded['release_observation']['hoop'], f.frame['own_ship']['fire_control']['hoop'])
        self.assertEqual(decoded['ui']['weapon_observed_at'], decoded['observed_at'])

    def test_visibility_does_not_depend_on_legacy_indicator(self):
        f = self.fixture()
        before = self.decode(f)['release_observation']
        f.payload['components']['global']['terrainAim'] = [{'entity_id': f.world.own_id, 'data': {'value': True}}]
        self.assertEqual(before, self.decode(f)['release_observation'])
        self.assertNotIn('terrain_impact', before)

    def test_unbounded_callback_or_future_weapon_read_waits(self):
        f = self.fixture();f.payload['read_finished_game_clock'] = f.now+.01
        self.assertEqual(self.decode(f)['state'], WAIT_STATE)
        f = self.fixture();f.reply['projection']['projection_game_clock'] -= .1;f.reply['game_clock'] -= .1
        self.assertEqual(self.decode(f)['state'], WAIT_STATE)


class FastWeaponCoreTests(unittest.TestCase):
    def fixture(self):
        f = aim_fixtures.StructuredMainAimTests();f.setUp()
        prepared = f.warmed()['main_preparation']
        # A synthetic fast domain at the same fresh geometric epoch; the full
        # battlefield is intentionally .4 s older. No world timestamp is moved.
        f.world = replace(f.world, game_clock=f.now-.4)
        f.frame['game_clock'] = f.world.game_clock
        f.frame['probe_sampling'] = {'capture_limits': {'id': 'fast-test'}}
        f.frame['own_ship']['parameter_binding'] = {'parameter_id': 9001}
        metadata = {'schema': 1, 'domain': 'own_weapon_fast', 'observation_id': 'fast:1/1',
                    'capture_id': 'fast-test', 'context': ['test', 1], 'target_id': 7,
                    'own_id': f.world.own_id, 'own_parameter_id': 9001, 'full_source_frame': f.world.sequence,
                    'source_frame': f.world.sequence, 'projection_tick': 60, 'request_id': 'fast:1',
                    'observed_at': f.now-.005, 'read_finished_at': f.now-.003,
                    'geometry_read_started_at': prepared['measurement']['read_started_game_clock'],
                    'ammo_id': 42, 'flight_time_s': 5.,
                    'hoop': {'hitPos': dict(zip(('x', 'y', 'z'), prepared['position_native']))}}
        prepared['weapon_observation'] = metadata
        return f, prepared

    def test_fast_weapon_stamp_does_not_hide_old_geometry_or_old_global_clock(self):
        f, prepared = self.fixture()
        fresh = f.core.freshness(prepared, f.world, f.now, 0.).assess(0.)
        self.assertAlmostEqual(fresh['ages_seconds']['weapon'], .005)
        self.assertAlmostEqual(f.now-f.world.game_clock, .4)
        prepared['measurement']['read_started_game_clock'] -= .2
        fresh = f.core.freshness(prepared, f.world, f.now, 0.).assess(0.)
        self.assertIn('geometry', fresh['expired_or_future'])
        self.assertNotIn('weapon', fresh['expired_or_future'])

    def test_release_reads_fast_hoop_and_flight_not_full_frame_values(self):
        f, prepared = self.fixture()
        prepared['lead'] = f.core.make_lead(prepared, 5., final=True)
        f.frame['components']['global']['terrainAim']=[{'entity_id':1,'data':{'value':True}}]
        # Archived warnings do not affect the current geometry check.
        # This old full-frame hoop is deliberately unusable.
        f.frame['own_ship']['fire_control']['hoop'] = {'hitPos': {'x': 99999., 'y': 0., 'z': 99999.}}
        check = f.core.check_release(prepared, f.world, f.frame, 5., f.now,
                                    trajectory_complete=True, settled_seconds=1., final_started_at=f.now-.2,
                                    ready_gun_ids=(0,))
        self.assertTrue(check['conditions']['fresh_weapon_frame'])
        self.assertTrue(check['conditions']['hoop_ray'])
        self.assertEqual(check['weapon_observation_domain'], 'own_weapon_fast')
        mismatch = f.core.check_release(prepared, f.world, f.frame, 6., f.now,
                                       trajectory_complete=True, settled_seconds=1., final_started_at=f.now-.2,
                                       ready_gun_ids=(0,))
        self.assertFalse(mismatch['conditions']['fast_weapon_binding'])

    def test_missing_fast_domain_keeps_projection_requests_without_old_aim_fallback(self):
        f = aim_fixtures.StructuredMainAimTests();f.setUp();f.sample(0)
        prepared = f.core.prepare(f.world, f.frame, 7, f.reply, f.lock, 5., f.now,
                                 fast_weapon_observation={'state': WAIT_STATE, 'reasons': ['missing']})
        self.assertEqual(prepared['state'], WAIT_STATE)
        self.assertIsNotNone(prepared['projection_decision'])
        self.assertNotIn('lead', prepared)

    def test_weapon_wait_retains_valid_geometry_and_motion_history(self):
        f = aim_fixtures.StructuredMainAimTests();f.setUp()
        for sequence in range(6):
            f.sample(sequence)
            prepared = f.core.prepare(f.world, f.frame, 7, f.reply, None, None, f.now,
                                     fast_weapon_observation={'state': WAIT_STATE, 'reasons': ['ammo_unavailable']})
            self.assertEqual(prepared['state'], WAIT_STATE)
            self.assertNotIn('lead', prepared)
        self.assertIsNotNone(prepared['measurement'])
        self.assertEqual(prepared['motion']['model_kind'], 'short_window_constant_velocity')
        self.assertGreaterEqual(prepared['motion']['history_span_s'], .4-1e-9)

    def test_observation_only_does_not_require_fast_weapon_readiness(self):
        f = aim_fixtures.StructuredMainAimTests();f.setUp()
        for sequence in range(6):
            f.sample(sequence)
            prepared = f.core.prepare(f.world, f.frame, 7, f.reply, None, None, f.now, observe_only=True,
                                     fast_weapon_observation={'state': WAIT_STATE, 'reasons': ['missing']})
        self.assertEqual(prepared['state'], 'acquisition_motion_ready')
        self.assertNotIn('lead', prepared)

    def test_expected_data_wait_does_not_spend_alignment_budget(self):
        f = actor_fixtures.MainWeaponExecutorTests();f.setUp()
        for i in range(12):
            now = 100+i*2.
            f.actor.context = ('s', 1, 7)
            f.actor.pending = {'lead': {'observed_at': now}, 'at': now}
            f.actor.waiting_reason = ['fresh_weapon_frame', 'insufficient_weapon_headroom']
            f.actor.synchronize(('s', 1, 7), now+1.2)
        self.assertEqual(f.actor.attempts, 0)
        self.assertFalse(f.actor.stopped)
        self.assertTrue(all(not e['counted_alignment_failure'] for e in f.actor.events))

    def test_real_nonconvergence_refreshes_solution_without_cooldown(self):
        # feedback.md 33: no give-up / cool-down; each aged final is refreshed from the next observation.
        f = actor_fixtures.MainWeaponExecutorTests();f.setUp()
        for i in range(7):
            now = 100+i*2.;f.actor.context = ('s', 1, 7)
            f.actor.pending = {'lead': {'observed_at': now}, 'at': now};f.actor.waiting_reason = ['aim_error']
            f.actor.synchronize(('s', 1, 7), now+1.2)
        f.actor.pending = {'lead': {'observed_at': 114.}, 'at': 114.};f.actor.waiting_reason = ['hoop_ray']
        self.assertIsNone(f.actor.synchronize(('s', 1, 7), 115.2))
        self.assertIsNone(f.actor.candidate)
        self.assertEqual(f.actor.attempts,8)
        self.assertLessEqual(f.actor.final_not_before,f.actor.clock())
        self.assertFalse(f.actor.stopped)
        self.assertEqual(f.actor.events[-1]['kind'],'final_cancelled')
        self.assertFalse(any(e['kind']=='aim_reacquisition' for e in f.actor.events))


if __name__ == '__main__':
    unittest.main()
