import copy
import json
import math
import shutil
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.director_training_bridge import DirectorTrainingBridge, checked_public_map
from wows_autopilot.world_state import component_rows

ROOT = Path(__file__).resolve().parents[1]


def public_map(width=36, height=36):
    return {'mapName': 'test-ocean', 'calibrationId': 'synthetic-explicit-map-v1',
        'source': 'unit-test geometry, not a verified client map',
        'frame': 'centered_east_north_km', 'widthKm': width, 'heightKm': height,
        'obstacles': [], 'searchWaypoints': [{'x': 0, 'n': 0}, {'x': 8, 'n': 9}]}


def observation(sequence=1, clock=10, *, enemies=(), width=36, height=36):
    own = NS(entity_id=1, own=True, team_id=1, alive=True, hp=76100, max_hp=76100,
        map_xy=(.5, .95), native_xz=(0, 0), heading_degrees=0, parameter_id=4074714928)
    world = NS(source_session='session', battle_serial=1, sequence=sequence, game_clock=clock,
        map_name='test-ocean', age_seconds=0, map_width_km=width, map_height_km=height,
        native_unit_km=None, ships=(own, *enemies))
    guns = [{'index': index, 'type': 0, 'state': 1, 'yaw': math.pi if index in (2, 3) else 0}
        for index in range(4)]
    frame = {'game_version': '1,0,13699633', 'components': {'global': {
        'gun': [{'data': row} for row in guns]}, 'visible_entities': {}},
        'own_ship': {'fire_control': {'ammo_parameters': {'main': {'ammoType': 'AP'}}}}}
    motion = MotionState(width/2, height*.05, 0, 0, 0, 0, 0)
    return world, frame, motion, Controls(0, 0), {}, (width/2, height/2), None


def enemy(*, alive=True):
    return NS(entity_id=9, own=False, team_id=2, alive=alive, hp=97200 if alive else 0,
        max_hp=97200, map_xy=(.5+6/36, .5+5/36), heading_degrees=0,
        parameter_id=4276041424)


@unittest.skipUnless(shutil.which('node'), 'Node runtime required')
class DirectorTrainingBridgeTests(unittest.TestCase):
    def test_launch_only_the_director_worker_and_close_on_catalog_failure(self):
        from unittest.mock import patch
        with patch('wows_autopilot.foundation_replay_bridge.FoundationWorker') as idle, \
             patch('wows_autopilot.director_training_bridge.DirectorWorker') as director:
            bridge = DirectorTrainingBridge(ROOT, public_map())
            self.assertIs(bridge.worker, director.return_value)
            self.assertIn('ships', bridge.catalog_metadata)
            self.assertIsNone(bridge.context)
            self.assertEqual(len(bridge.history),0)
            idle.assert_not_called()
            director.assert_called_once()
            bridge.close()
            director.return_value.close.assert_called_once()
            director.reset_mock()
            with patch('wows_autopilot.foundation_replay_bridge.load_surface_catalog', side_effect=ValueError('catalog')):
                with self.assertRaisesRegex(ValueError, 'catalog'):
                    DirectorTrainingBridge(ROOT, public_map())
            director.return_value.close.assert_called_once()
            idle.assert_not_called()

    def make_bridge(self, map_value=None):
        bridge = DirectorTrainingBridge(ROOT, map_value or public_map())
        self.addCleanup(bridge.close)
        return bridge

    def test_shells_and_reload_evidence_refresh_the_correct_battle_proposal(self):
        from unittest.mock import Mock
        bridge=self.make_bridge()
        bridge.observe_live_salvos(ROOT/'not-a-live-file')
        self.assertIs(bridge.salvo_observer.catalog,bridge.catalog)
        def tick(seq,age=None,state='observed'):
            now=10+seq*.1
            sources=[] if age is None else [dict(id='9',parameterId=4276041424,
                mounts=3,baseReload=30,fired=[dict(index=1,age=age,interval=30)])]
            bridge.salvo_observer.observe=Mock(return_value=dict(
                clock=now,lag=.1,state=state,shells=[],sources=sources))
            return bridge.observe(*observation(seq,now,enemies=(enemy(),)))
        self.assertTrue(tick(1)['refreshed'])
        self.assertFalse(tick(2)['refreshed'])
        seen=tick(3,1.)
        self.assertTrue(seen['refreshed'])
        receipt=seen['proposal']['strategy']['salvoObservation']
        self.assertEqual(receipt['sources'][0]['observed'],1)
        self.assertEqual(receipt['sources'][0]['guardIn'],0)
        self.assertFalse(tick(4,1.1)['refreshed'])
        self.assertTrue(tick(5,.2)['refreshed'])
        self.assertTrue(tick(6,state='stale')['refreshed'])
        self.assertFalse(tick(7,state='stale')['refreshed'])

    def test_close_torpedo_candidate_refresh_before_normal_planning_interval(self):
        from unittest.mock import patch
        bridge = self.make_bridge()
        target = enemy()
        def tick(seq, distance, ready, observed=None):
            target.map_xy = (.5, .95-distance/36.)
            target.distance_km = distance if observed is None else observed
            observed = {'ready_launchers': ready}
            with patch('wows_autopilot.foundation_replay_bridge.torpedo_ui_snapshot', return_value=observed):
                return bridge.observe(*observation(seq, 10+seq*.1, enemies=(target,)))['refreshed']

        self.assertTrue(tick(1, 4.1, []))
        self.assertFalse(tick(2, 4.1, [1]))
        self.assertTrue(tick(3, 3.9, [1]))
        self.assertFalse(tick(4, 3.9, [1]))
        self.assertTrue(tick(5, 3.9, []))
        self.assertTrue(tick(6, 4.1, []))
        self.assertFalse(tick(7, 3.99, [1], 4.022))
        self.assertTrue(tick(8, 3.99, [1], 3.998))
        self.assertTrue(tick(9, 3.99, [1], 4.001))

    def test_contact_loss_tracks_bearing_without_a_fire_order(self):
        bridge=self.make_bridge()
        bridge.worker.line_layout=dict(spawn=dict(x=0,n=-16.2),teamOrigin=dict(x=0,n=-16.2),objectives=[],enemyRoster=['9'])
        t=enemy();t.map_xy=(.4,.65)
        def decision(i,enemies):
            return bridge.observe(*observation(i,10+i*5,enemies=enemies))['proposal']
        self.assertEqual(decision(1,(t,))['execution']['fireTarget'],'9')
        lost=decision(2,())
        self.assertIsNone(lost['execution']['fireTarget'])
        self.assertEqual(lost['strategy']['watchBearing']['source'],'last_seen')
        self.assertAlmostEqual(lost['strategy']['watchBearing']['heading'],341.565,places=3)
        self.assertEqual(lost['tactical']['side'],-1)
        again=decision(3,(t,))
        self.assertEqual(again['execution']['fireTarget'],'9')
        self.assertNotIn('watchBearing',again['strategy'])

    def test_one_enemy_position_jump_reanchors_motion_without_losing_the_battle(self):
        bridge = self.make_bridge(); target = enemy()
        bridge.observe(*observation(enemies=(target,)))
        target.map_xy=(target.map_xy[0],target.map_xy[1]-.004)
        normal=bridge.observe(*observation(sequence=2,clock=12,enemies=(target,)))
        old_speed=normal['observed_enemies'][0]['speed']
        self.assertGreater(old_speed,0)
        target.map_xy=(.2,.2)
        jumped=bridge.observe(*observation(sequence=3,clock=12.5,enemies=(target,)))
        self.assertEqual(jumped['proposal']['status'],'planning_proposal')
        self.assertEqual(len(jumped['enemy_motion_rejections']),1)
        contact=jumped['observed_enemies'][0]
        self.assertEqual(contact['id'],str(target.entity_id))
        self.assertEqual(contact['speed'],old_speed)
        self.assertFalse(contact['motionEstimate']['speedIsMeasured'])
        target.map_xy=(.2,.196)
        recovered=bridge.observe(*observation(sequence=4,clock=14.5,enemies=(target,)))
        self.assertFalse(recovered['enemy_motion_rejections'])
        self.assertTrue(recovered['observed_enemies'][0]['motionEstimate']['speedIsMeasured'])

    def test_stale_axis_commitment_cannot_poison_the_next_frame(self):
        bridge=self.make_bridge()
        contact=enemy()
        bridge.observe(*observation(enemies=(contact,)))
        for i,angle in enumerate((0,180),2):
            bridge.commitment=dict(target='9',battleId='session/1',mode='track',angle=angle,gear=4,side=1)
            result=bridge.observe(*observation(i,10+i*.5,enemies=(contact,)))
            self.assertTrue(result['refreshed'])
            self.assertEqual(result['proposal']['sourceSequence'],i)
            self.assertNotIn(bridge.commitment.get('angle'),(0,180))

    def test_reappearing_contact_restarts_navigation_history_in_packet(self):
        bridge = self.make_bridge()
        boat = enemy()
        ally = enemy()
        ally.entity_id, ally.team_id = 57, 1
        sent = []
        request = bridge.worker.request

        def collect(packet):
            sent.append(copy.deepcopy(packet))
            return request(packet)

        bridge.worker.request = collect
        for i, offset in enumerate((0., 1.5, 2., 3., 4., 4.5)):
            ally.map_xy = (.35, .72 - offset * .001)
            boat.map_xy = (.6, .62 - offset * .001)
            boat.heading_degrees = (350 + 4*offset) % 360
            result = bridge.observe(*observation(i+1,10+offset,enemies=() if i == 2 else (boat, ally)))
            if i == 1:
                self.assertGreater(sent[-1]['visibleAllies'][0]['vn'], 0)
            if i == 3:
                self.assertEqual(sent[-1]['visibleAllies'][0]['vn'], 0)
                contact = sent[-1]['visibleEnemies'][0]
                self.assertEqual(contact['motionEstimate']['state'], 'gap_drift_hint')
                self.assertFalse(contact['motionEstimate']['speedIsMeasured'])
                self.assertEqual(contact['yaw'], 0)
            if i == 4:
                self.assertEqual(result['observed_enemies'][0]['motionEstimate']['state'], 'blended_map_drift')
        report = result['observed_enemies'][0]
        self.assertTrue(report['motionEstimate']['speedIsMeasured'])
        self.assertEqual(report['motionEstimate']['continuousSpanSeconds'], 1.5)
        self.assertAlmostEqual(report['yaw'], 4.)

    def test_actual_director_preserves_opening_goal_and_public_destination(self):
        bridge = self.make_bridge()
        args = list(observation())
        args[5] = (20, 20)  # A legacy center/objective must not replace director.
        result = bridge.observe(*args)
        proposal = result['proposal']
        self.assertTrue(proposal['diagnostics']['director']['used'])
        self.assertEqual(proposal['strategy']['goal'], 'approach_opening_contact_line')
        self.assertEqual(proposal['strategy']['destination'], {'x': 0, 'n': 0})
        self.assertEqual(proposal['strategy']['navigation']['destinationSource'], 'approach_opening_contact_line')
        self.assertIsNone(result['focus_id'])
        self.assertFalse(result['execute'])
        self.assertFalse(proposal['weaponReleaseAuthorized'])
        self.assertTrue(bridge.offline_only)
        self.assertIn('mount_identity_or_yaw_binding_unverified', proposal['integrationVetoes'])
        self.assertIn('motion_and_threat_model_scope_unvalidated', proposal['integrationVetoes'])

    def test_obstacle_changes_director_route(self):
        arena = public_map()
        arena['obstacles'] = [{'x': 0, 'n': -8, 'radiusKm': 1.2}]
        result = self.make_bridge(arena).observe(*observation())
        navigation = result['proposal']['strategy']['navigation']
        self.assertTrue(navigation['routeReachable'])
        self.assertGreater(len(navigation['route']), 1)
        self.assertNotEqual(navigation['waypoint']['x'], 0)
        self.assertTrue(navigation['publicMapOnly'])
        self.assertFalse(navigation['hiddenEnvironmentRead'])

    def test_rectangle_dimensions_do_not_use_square_map_shortcut(self):
        bridge = self.make_bridge(public_map(36, 48))
        result = bridge.observe(*observation(width=36, height=48))
        self.assertAlmostEqual(result['observed_own']['n'], -21.6)
        self.assertEqual(result['public_map']['heightKm'], 48)

    def test_cache_preserves_source_and_deadline_and_is_detached(self):
        bridge = self.make_bridge()
        first = bridge.observe(*observation())
        original = copy.deepcopy(first['proposal'])
        first['proposal']['expiresAt'] = 999
        first['proposal']['tactical']['side'] = -123
        second = bridge.observe(*observation(2, 10.5))
        self.assertFalse(second['refreshed'])
        self.assertEqual(second['proposal'], original)
        self.assertEqual(second['proposal']['sourceSequence'], 1)
        self.assertEqual(second['proposal']['issuedAt'], 10)
        self.assertEqual(second['proposal']['expiresAt'], 12)

    def test_lost_contact_enters_search_without_firing_at_memory(self):
        bridge = self.make_bridge()
        bridge.observe(*observation(enemies=(enemy(),)))
        result = bridge.observe(*observation(2, 30))
        self.assertIsNone(result['focus_id'])
        self.assertIsNone(result['proposal']['execution']['fireTarget'])
        self.assertEqual(result['proposal']['diagnostics']['missingContacts'], ['9'])
        self.assertEqual(result['proposal']['strategy']['navigation']['destinationSource'], 'search_last_observed_area')
        self.assertEqual(result['confirmed_removed'], [])

    def test_confirmed_kill_releases_contact_and_selects_public_search_sector(self):
        bridge = self.make_bridge()
        bridge.observe(*observation(enemies=(enemy(),)))
        result = bridge.observe(*observation(2, 12, enemies=(enemy(alive=False),)))
        self.assertEqual(result['confirmed_removed'], ['9'])
        self.assertEqual(result['proposal']['diagnostics']['missingContacts'], [])
        self.assertEqual(result['proposal']['strategy']['navigation']['destinationSource'], 'search_next_public_sector')

    def test_map_name_dimensions_and_staleness_reject_before_worker(self):
        bridge = self.make_bridge()
        for field, value in (('map_name', 'other'), ('map_width_km', 48), ('age_seconds', .76)):
            args = observation()
            setattr(args[0], field, value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                bridge.observe(*args)
        self.assertEqual(bridge.calls, 0)

    def test_public_map_cannot_change_midbattle(self):
        bridge = self.make_bridge()
        bridge.observe(*observation())
        bridge.worker.public_map['obstacles'].append({'x': 1, 'n': 1, 'radiusKm': .5})
        with self.assertRaisesRegex(ValueError, 'geometry changed'):
            bridge.observe(*observation(2, 12))

    def test_real_recorded_frames_prepare_through_combat_loop_without_io(self):
        path = ROOT/'evidence/telemetry/trials/moving-aim-20261204T122043193916Z/frames.jsonl'
        frames = []
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                frame = json.loads(line)
                if frame.get('battle_started'):
                    frames.append(frame)
                if len(frames) == 3:
                    break
        info = component_rows(frames[0], 'battleInfo')[0]
        arena = public_map()
        arena['mapName'] = info['mapName']
        bridge = self.make_bridge(arena)
        controller = CombatLoop(json.loads((ROOT/'output/live-motion-profile.json').read_text()),
            {'map': info['mapName'], 'scenario': info['scenario'], 'build': '13699633',
             'width_km': 36, 'height_km': 36}, ROOT/'assets/parameters/13699633',
            NS(width=3840, height=2160), lambda x, n: not (0 < x < 36 and 0 < n < 36),
            decision_provider=bridge)
        for frame in frames:
            utc = datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
            decision = controller.prepare(frame, frame['game_clock'], utc, planning_only=True)
            self.assertTrue(decision['offline_only'])
            self.assertTrue(decision['foundation']['proposal']['diagnostics']['director']['used'])


class PublicMapInputTests(unittest.TestCase):
    def test_missing_geometry_or_provenance_does_not_become_empty_ocean(self):
        for key in ('obstacles', 'searchWaypoints', 'source', 'mapName', 'calibrationId'):
            value = public_map()
            del value[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                checked_public_map(value)

    def test_hypothetical_hidden_data_is_not_forwarded(self):
        value = public_map()
        value['enemySpawnPositions'] = [{'x': 3, 'n': 7}]
        value['searchWaypoints'][0]['hiddenEnemy'] = 99
        clean = checked_public_map(value)
        self.assertNotIn('enemySpawnPositions', clean)
        self.assertEqual(clean['searchWaypoints'][0], {'x': 0, 'n': 0})


if __name__ == '__main__':
    unittest.main()
