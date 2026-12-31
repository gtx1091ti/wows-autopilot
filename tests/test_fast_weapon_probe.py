"""Fast local weapon reads under fake APIs; never load or operate the client."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_telemetry_probe as fixtures


class Entity(dict):
    def __init__(self, identity, **components):
        super().__init__(components)
        self.id = identity


class HiddenEntity(Entity):
    def __getitem__(self, key):
        raise AssertionError('hidden target component was read')


class FastWeaponProbeTests(unittest.TestCase):
    def fixture(self, directory, clock):
        config = {'revision': 1, 'enable_projection_queries': True, 'enable_fast_projection': True,
                  'capture_limits': {'id': 'fast-weapon', 'wall_seconds': 2., 'samples': 10}}
        (Path(directory)/'fields.json').write_text(json.dumps(config))
        names = ('selfVehicle', 'avatar', 'ship', 'vehicle', 'camera', 'stage', 'aimAssist', 'aimLock',
                 'gun', 'gunTarget', 'weapon', 'target')
        scope = fixtures.TelemetryProbeTests().load(directory, NS(isBattleStarted=lambda: True),
            NS(getEntityCollections=lambda name: []), NS(**dict((n, n) for n in names)))
        scope['utils'].getTimeFromGameStart = lambda: 100.+clock[0]
        scope['utils'].getGameVersion = lambda: '15,11,0,13699633'
        own = NS(uiId=10, teamId=0, isAlive=lambda: True)
        own_entity = Entity(10, selfVehicle=NS(selectedWeapon=0, selectedAmmo=0, selectedNextAmmo=0),
            avatar=NS(ship=NS(ref=Entity(999, ship=NS(id=4074714928)))), vehicle=NS(id=1234),
            aimAssist=NS(distance=13., collisionTime=6.48, shootVisibilityDistance=14.))
        camera = Entity(20, camera=NS(yaw=.1, frustumAngle=.14, isBinocular=True, isAnimating=False,
                                      isTactical=False, observing=False, observedShipId=1234))
        stage = Entity(21, stage=NS(width=1920, height=1080, scale=2.))
        lock = Entity(22, aimLock=NS(cameraDiffYaw=0., lockRelativeShipYaw=.4, angleLock=False,
                                    sectorLock=False, observeLock=False))
        guns = [Entity(30+i, gun=NS(id=i*256, index=i, type=0, state=1, yaw=.1, status=0),
                       gunTarget=NS(azimuth=0., offset=0., invalid=False, unreachable=False, rotated=True)) for i in range(4)]
        torpedo = Entity(40, gun=NS(id=2, type=2), gunTarget=NS(invalid=True))
        weapon = Entity(50, weapon=NS(type=0, state=1, canForceReload=False))
        targets = [Entity(7, target=NS(flags=1, atbaPriorityTarget=False)),
                   Entity(8, target=NS(flags=0, atbaPriorityTarget=False)), HiddenEntity(99)]
        collections = {'selfVehicle': [own_entity], 'camera': [camera], 'stage': [stage],
            'aimAssist': [own_entity], 'aimLock': [lock], 'gun': guns+[torpedo],
            'gunTarget': guns+[torpedo], 'weapon': [weapon], 'target': targets}
        calls = []
        def fresh(name):
            calls.append(name)
            return collections.get(name, [])
        def no_position():
            raise AssertionError('enemy position should not be read')
        ships = [own, NS(uiId=7, teamId=1, isAlive=lambda: True, getPosition=no_position),
                 NS(uiId=8, teamId=1, isAlive=lambda: True, getPosition=no_position),
                 NS(uiId=11, teamId=0, isAlive=lambda: True), NS(uiId=12, teamId=1, isAlive=lambda: False)]
        ammo = NS(id=4171219760, ammoType='AP', bulletSpeed=835., bulletMass=1050., bulletDiametr=.42, bulletAirDrag=.244)
        vector = NS(x=1., y=2., z=3.)
        hoop = NS(isReady=True, gunPos=vector, gunDir=vector, hitPos=vector, hitDir=vector,
                  pitch=0., hoopH=1., hoopV=1.)
        battle = NS(isBattleStarted=lambda: True, getSelfPlayerShip=lambda: own,
                    getSelectedAmmoId=lambda kind: ammo.id, getAmmoParams=lambda identity: ammo,
                    getSelfHoopRanging=lambda: hoop, getAllShips=lambda: ships)
        scope['battle'], scope['dataHub'] = battle, NS(getEntityCollections=fresh)
        projection = {'state': 'projected_observations', 'request_id': 'request-one', 'source_sequence': 1, 'points': []}
        scope['projection_snapshot'] = lambda fast=False: projection
        return NS(scope=scope, battle=battle, own=own, own_entity=own_entity, camera=camera,
                  guns=guns, collections=collections, calls=calls, projection=projection,
                  ammo=ammo, ships=ships, hoop=hoop)

    def test_native_fast_snapshot_on_single_barrel_cs_battery_and_real_failure_reason(self):
        with tempfile.TemporaryDirectory() as d:
            f=self.fixture(d,[0.])
            # The in-client sandbox does not expose ValueError. Forbid
            # accidental use of the name even on an unavailable branch.
            f.scope['ValueError']=None
            f.ammo.id,f.ammo.ammoType=4193239792,'CS'
            f.ammo.bulletDiametr=.090
            f.own_entity['avatar'].ship.ref['ship'].id=3550361328
            guns=[Entity(200+i,gun=NS(id=i*256,index=i,type=0,state=1,yaw=.1,status=0),
                         gunTarget=NS(azimuth=0.,offset=0.,invalid=False,unreachable=False,rotated=i<9))
                  for i in range(16)]
            f.collections.update(gun=guns,gunTarget=guns)
            snapshot=f.scope['fast_own_weapon_snapshot']
            packet=snapshot(f.projection,1)
            self.assertEqual(packet['state'],'observed',packet.get('reason'))
            main=packet['own_ship']['fire_control']['ammo_parameters']['main']
            self.assertEqual((main['id'],main['ammoType']),(4193239792,'CS'))
            self.assertEqual(len(packet['components']['global']['gun']),16)
            self.assertFalse(packet['weapon_release_authorized'])
            f.ammo.ammoType='UNKNOWN'
            for tick in (2,3):
                if tick==3:
                    f.ammo.ammoType='CS'
                    f.battle.getSelectedAmmoId=lambda kind:12345
                rejected=snapshot(f.projection,tick)
                self.assertEqual(rejected['state'],'unavailable')
                self.assertIn('current selected main ammo parameters disagree',rejected['reason'])
                self.assertFalse(rejected['weapon_release_authorized'])

    def test_fresh_own_guns_ammo_and_complete_visible_flags_ignore_slow_caches(self):
        clock = [0.]
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
            f = self.fixture(tmp, clock)
            f.scope['FRAME_COLLECTIONS']['gun'] = ['stale cached collection']
            f.scope['FRAME_BINDINGS'][10] = {'parameter_id': 999}
            f.scope['FRAME_BINDINGS_READY'][0] = True
            f.scope['FRAME_SHIP_DATA'][10] = {'alive': False}
            before = (Path(tmp)/'snapshot.json').read_bytes()
            clock[0] = .05
            f.scope['fast_projection_tick'](100.05)
            packet = json.loads((Path(tmp)/'projection-snapshot.json').read_text())
            own = packet['own_weapon']
            self.assertEqual(own['state'], 'observed')
            self.assertEqual((own['own_ui_id'], own['own_parameter_id']), (10, 4074714928))
            self.assertEqual(own['projection_tick'], packet['projection_tick'])
            self.assertEqual(own['request_id'], packet['projection']['request_id'])
            self.assertEqual(own['source_frame'], packet['source_frame'])
            self.assertEqual(own['capture_id'], 'fast-weapon')
            self.assertEqual(own['session'], packet['session'])
            self.assertTrue(own['target_snapshot_complete'])
            self.assertEqual(own['visible_hostile_count'], 2)
            self.assertEqual([s['uiId'] for s in own['visible_ships']], [7, 8])
            self.assertEqual(set(own['components']['visible_entities']), {'7', '8'})
            self.assertEqual(len(own['components']['global']['gun']), 4)
            self.assertEqual(f.calls.count('gun'), 1)
            self.assertFalse(own['source_update_times_available'])
            self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(), before)
            self.assertEqual(f.scope['CAPTURE_SAMPLES'][0], 1)
            # Same .5s source frame, but the next fast callback sees real changes.
            f.guns[0]['gun'].state = 3
            f.ammo.id, f.ammo.ammoType = 4172268336, 'HE'
            clock[0] = .11
            f.scope['fast_projection_tick'](100.11)
            next_packet = json.loads((Path(tmp)/'projection-snapshot.json').read_text())
            self.assertEqual(next_packet['source_frame'], packet['source_frame'])
            self.assertEqual(next_packet['own_weapon']['components']['global']['gun'][0]['data']['state'], 3)
            self.assertEqual(next_packet['own_weapon']['own_ship']['fire_control']['ammo_parameters']['main']['ammoType'], 'HE')
            self.assertEqual(f.scope['FRAME_COLLECTIONS']['gun'], ['stale cached collection'])

    def test_read_clock_is_independent_of_callback_entry_clock(self):
        clock = [0.]
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
            f = self.fixture(tmp, clock)
            def slow_hoop():
                clock[0] += .02
                return f.hoop
            f.battle.getSelfHoopRanging = slow_hoop
            clock[0] = .05
            f.scope['fast_projection_tick'](100.05)
            packet = json.loads((Path(tmp)/'projection-snapshot.json').read_text())
            self.assertEqual(packet['game_clock'], 100.05)
            self.assertAlmostEqual(packet['own_weapon']['read_started_game_clock'], 100.05)
            self.assertAlmostEqual(packet['own_weapon']['read_finished_game_clock'], 100.07)
            self.assertAlmostEqual(packet['own_weapon']['callback_read_interval_s'], .02)

    def test_invalid_or_pending_projection_never_reads_own_weapon(self):
        for state in ('idle_no_projection_request', 'waiting_for_ui_projection', 'unavailable'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: 0.):
                f = self.fixture(tmp, [0.])
                f.projection['state'] = state
                f.scope['fast_projection_tick'](100.1)
                packet = json.loads((Path(tmp)/'projection-snapshot.json').read_text())
                self.assertNotIn('own_weapon', packet)
                self.assertEqual(f.calls, [])

    def test_missing_visible_target_or_wrong_own_camera_cannot_claim_complete(self):
        for failure in ('target_missing', 'spectating', 'wrong_own', 'gun_target_missing'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: 0.):
                f = self.fixture(tmp, [0.])
                if failure == 'target_missing': f.collections['target'] = f.collections['target'][:1]
                elif failure == 'spectating': f.camera['camera'].observing = True
                elif failure == 'wrong_own': f.own_entity.id = 100
                else: f.collections['gunTarget'] = f.guns[:3]
                result = f.scope['fast_own_weapon_snapshot'](f.projection, 1)
                self.assertEqual(result['state'], 'unavailable')
                self.assertFalse(result['target_snapshot_complete'])
                self.assertIn('read_finished_game_clock', result)

    def test_multiple_visible_lock_flags_are_preserved_for_decoder_to_reject(self):
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: 0.):
            f = self.fixture(tmp, [0.])
            f.collections['target'][1]['target'].flags = 1
            result = f.scope['fast_own_weapon_snapshot'](f.projection, 1)
            self.assertEqual(result['state'], 'observed')
            self.assertEqual([e['target']['flags'] for e in result['components']['visible_entities'].values()], [1, 1])

    def test_fast_read_cannot_publish_after_wall_deadline_or_pause(self):
        for reason in ('deadline', 'pause'):
            clock = [0.]
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
                f = self.fixture(tmp, clock)
                clock[0] = .1
                f.scope['fast_projection_tick'](100.1)
                path = Path(tmp)/'projection-snapshot.json'
                previous = path.read_bytes()
                def delayed():
                    if reason == 'deadline': clock[0] = 2.1
                    else: (Path(tmp)/'pause.json').write_text('{}')
                    return f.hoop
                f.battle.getSelfHoopRanging = delayed
                clock[0] = .2
                f.scope['fast_projection_tick'](100.2)
                self.assertFalse(f.scope['ALIVE'][0])
                self.assertEqual(path.read_bytes(), previous)
                self.assertEqual(f.scope['CAPTURE_SAMPLES'][0], 1)

    def test_encoding_cost_cannot_extend_capture_publication(self):
        clock = [0.]
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
            f = self.fixture(tmp, clock)
            def encode(value):
                if isinstance(value, dict) and 'own_weapon' in value:
                    clock[0] = 2.1
                return json.dumps(value)
            f.scope['utils'].jsonEncode = encode
            clock[0] = .1
            f.scope['fast_projection_tick'](100.1)
            self.assertFalse(f.scope['ALIVE'][0])
            self.assertFalse((Path(tmp)/'projection-snapshot.json').exists())

    def test_original_sample_cap_and_inactive_battle_prevent_fast_publication(self):
        for reason in ('sample_cap', 'battle_end'):
            clock = [0.]
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
                f = self.fixture(tmp, clock)
                if reason == 'sample_cap': f.scope['CAPTURE_SAMPLES'][0] = 10
                else: f.battle.isBattleStarted = lambda: False
                clock[0] = .1
                f.scope['fast_projection_tick'](100.1)
                self.assertFalse(f.scope['ALIVE'][0])
                self.assertFalse((Path(tmp)/'projection-snapshot.json').exists())
                self.assertEqual(f.calls, [])


if __name__ == '__main__':
    unittest.main()
