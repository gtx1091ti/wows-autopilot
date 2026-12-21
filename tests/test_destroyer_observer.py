"""Fake ModsAPI notifications. No client, account or live inputs."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Record
from unittest import TestCase
from collections import defaultdict


class Components:
    def __getattr__(self, key):
        return key


class Entity(dict):
    def __init__(self, key, **components):
        super().__init__(components)
        self.id = key


class Observer(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.rows = data = defaultdict(list)
        self.callbacks = []
        self.info = Record(battleType='TrainingBattle', isReplayPlaying=False, scenario='ST_Test',
                           mapName='IDS_SPACES/00_CO_OCEAN')
        data['battleInfo'].append(Entity(1, battleInfo=self.info))
        data['selfVehicle'].append(Entity(10, weaponController=Record(selectedWeapon=2)))
        for uid, pid in [(10, 4179507024), (11, 4181669328)]:
            data['avatar'].append(Entity(uid, avatar=Record(ship=Record(ref={'ship': Record(id=pid)}), teamId=uid)))
            data['vehicle'].append(Entity(uid, vehicle=Record(visibilityFlags=1, appearing=False),
                    mapPosition=Record(yaw=0., position=Record(x=.5, y=.5)),
                    health=Record(value=34000, isAlive=True)))
        data['camera'].append(Entity(12, camera=Record(yaw=1., observing=False)))
        ship = Record(uiId=10, teamId=10, isAlive=lambda: True,
                      getHealthData=lambda: None,
                      getPosition=lambda: Record(x=0, z=123),
                      getTorpedoesModulesState=lambda: [], getModernizations=lambda: [],
                      getSignals=lambda: [], getCommanderSkills=lambda: [],
                      getConsumablesState=lambda: [])
        globals_ = dict(long=int, unicode=str, events=Record(**{name: self.callbacks.append for name in
                        ('onBattleShown', 'onBattleQuit', 'onGotRibbon')}), callbacks=Record(
                        perTick=lambda handler: handler, cancel=lambda x: None),
                        constants=Record(UiComponents=Components()), dataHub=Record(getEntityCollections=data.get),
                        battle=Record(getSelfPlayerShip=lambda: ship, isBattleStarted=lambda: True,
                                      getAllShips=lambda: [ship], getAllTorpedoes=lambda: [],
                                      getSelectedAmmoId=lambda slot: 4282794832),
                        utils=Record(getModDir=lambda: str(root), jsonEncode=json.dumps, jsonDecode=json.loads,
                                     timeNowUTC=lambda: 'now', isFile=lambda name: Path(name).is_file(),
                                     getGameVersion=lambda: '15,11,0,13699633', getTimeFromGameStart=lambda: 12.))
        src = Path(__file__).resolve().parents[1] / 'experiments/destroyers/observer/Main.py'
        exec(compile(src.read_bytes(), str(src), 'exec'), globals_)
        self.lab = globals_

    def arm(self):
        (self.root / 'plan.json').write_text(json.dumps(dict(run='one', own=4179507024, other=4181669328)))
        self.callbacks[0]()
        self.lab['tick']()

    def test_unarmed(self):
        self.callbacks[0]()
        self.assertIsNone(self.lab['RUN'][0])

    def test_bounded_and_hidden_exclusion(self):
        self.arm()
        row = json.loads((self.root / 'one.jsonl').read_text())
        self.assertEqual(set(row['poses']), {'10'})
        self.assertEqual(row['slot'], 2)
        self.callbacks[1]()
        self.callbacks[0]()
        self.assertIsNone(self.lab['RUN'][0])

    def test_no_formal_or_replay(self):
        for key, value in [('battleType', 'EventBattle'), ('isReplayPlaying', True), ('mapName', 'other')]:
            original = getattr(self.info, key)
            setattr(self.info, key, value)
            self.arm()
            self.assertFalse((self.root / 'one.jsonl').exists())
            setattr(self.info, key, original)

    def test_uses_validated_current_marker_without_optional_enemy_raw_pose(self):
        # Actual Ocean session showed health={} and no native enemy position.
        # Keep the current marker only when distance, identity and life agree.
        ui = self.rows['vehicle'][1]
        ui['mapPosition'].position.x = .6
        ui['distance'] = Record(distanceToShipBW=120., distanceToShip=3.6)
        ui['target'] = Record(flags=4)
        self.lab['battle'].getAllShips = lambda: [Record(uiId=11, isAlive=lambda: True)]
        self.arm()
        path = self.root / 'one.jsonl'
        marker = json.loads(path.read_text())['poses']['11']
        self.assertAlmostEqual(marker['pos'][0], 120.)
        self.assertAlmostEqual(marker['hp'], 34000.)
        self.lab['RUN'][0]['due'] = 0.
        ui['distance'].distanceToShip = 8.
        self.lab['tick']()
        self.assertNotIn('11', json.loads(path.read_text().splitlines()[-1])['poses'])

    def test_first_exception_survives_end(self):
        del self.rows['vehicle'][0]['health']
        self.arm()
        self.callbacks[1]()
        status = json.loads((self.root / 'status.json').read_text())
        self.assertEqual(status['first_error'][:2], ['map_hud', 'KeyError'])

    def test_client_generators_and_partial_slots(self):
        own = self.lab['battle'].getSelfPlayerShip()
        own.getTorpedoesModulesState = lambda: iter([Record(position=Record(x=1, z=2), state=0, currentHP=50)])
        own.getConsumablesState = lambda: iter([Record(icon='engine', currentState=4)])
        own.getSignals = lambda: iter([None, Record(id=5, iconPath='flag.png')])
        own.getCommanderSkills = lambda: [[Record(name='trigger_speed', isLearned=True)]]
        self.lab['battle'].getAllTorpedoes = lambda: iter([])
        self.lab['battle'].getAllShips = lambda: iter([own])
        self.arm()
        evidence = json.loads((self.root / 'one.jsonl').read_text())
        self.assertEqual(evidence['modules'][0]['hp'], 50)
        self.assertTrue(evidence['swift'])
        self.assertEqual(len(evidence['equipment'][1]), 1)

    def test_no_other_players(self):
        self.rows['avatar'].append(Entity(12, avatar=Record(ship=Record(ref={'ship':Record(id=5)}), teamId=11)))
        self.arm()
        self.assertIsNone(self.lab['RUN'][0])
        self.assertFalse((self.root / 'one.jsonl').exists())
