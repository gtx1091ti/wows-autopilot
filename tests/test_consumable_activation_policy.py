"""Minimal R/T/Y decisions and scoped Hydro ACK, with no native backend."""
import copy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_consumable_training_execution as fixtures
from wows_autopilot.battle_support import BattleSupport
from wows_autopilot.consumable_observation import consumable_trigger, decode_consumable_observation, _torpedo_capable
from wows_autopilot.windows_input import InputPreconditionRejected

ROOT = Path(__file__).resolve().parents[1]


class ConsumableActivationPolicyTests(unittest.TestCase):
    def fixture(self, limits=None):
        f = fixtures.ConsumableTrainingExecutionTests()
        f.setUpClass()
        state = f.fixture(limits=limits)
        state.fixture = f
        return state

    def torpedo(self, f, *, hostile=True, distance=4.):
        own = next(s for s in f.world.ships if s.own)
        unit = f.world.native_unit_km
        self.assertGreater(unit, 0)
        f.frame['visible_torpedoes'] = [{'uiId': 900, 'ownerTeamId': own.team_id+1 if hostile else own.team_id,
            'position': {'x': own.native_xz[0]+distance/unit, 'z': own.native_xz[1]}}]

    def nearby_ship(self, f, *, heading=180., velocity=(0., -1.), distance=6.5):
        own = next(s for s in f.world.ships if s.own)
        enemy = next(s for s in f.world.ships if not s.own and s.team_id != own.team_id)
        pos = (own.native_xz[0], own.native_xz[1]+distance/f.world.native_unit_km)
        enemy = replace(enemy, kind='Destroyer', parameter_id=12345, distance_km=distance,
                        native_xz=pos, heading_degrees=heading, native_velocity_xz=velocity)
        f.world = replace(f.world, ships=(own, enemy))
        raw = next(s for s in f.frame['visible_ships'] if s['uiId'] == enemy.entity_id)
        raw['parameter_binding']['parameter_id'] = 12345
        raw['position'] = {'x': pos[0], 'y': 0., 'z': pos[1]}
        f.frame['visible_torpedoes'] = []
        return enemy

    def test_fire_triggers_damage_control_at_healthy_hp_and_matches_support(self):
        f = self.fixture()
        self.assertGreater(next(s for s in f.world.ships if s.own).hp/next(s for s in f.world.ships if s.own).max_hp, .3)
        f.frame['own_ship']['status']['burning'] = 1
        observed = decode_consumable_observation(f.world, f.frame, f.world.game_clock, 'damage_control')
        self.assertTrue(observed['eligible'])
        support = BattleSupport(allowed_consumable_names={'damage_control'})
        support.update(f.world, f.frame, 0.)
        action = support.propose(f.world, f.frame, {}, NS(width=1920, height=1080), 0., None)
        self.assertEqual(action['name'], 'damage_control')
        self.assertEqual(action['reason'], observed['trigger_reason'])
        f.gate.authorize_consumable(action, f.world, f.frame)
        f.io.key_pulse('r')
        self.assertEqual(f.backend.events, [('key_down', 'r'), ('key_up', 'r')])
        self.assertEqual(f.gate.consumable_acknowledgments, [])

    def test_repair_uses_observed_pool_threshold_not_missing_hp_alone(self):
        f = self.fixture()
        own = next(s for s in f.world.ships if s.own)
        threshold = min(f.frame['own_ship']['health']['regenPerUsage'], .14*own.max_hp)
        f.frame['own_ship']['health']['regenerationHealth'] = threshold-1
        self.assertFalse(consumable_trigger(f.world, f.frame, 'repair')['triggered'])
        f.frame['own_ship']['health']['regenerationHealth'] = threshold
        self.assertTrue(consumable_trigger(f.world, f.frame, 'repair')['triggered'])
        f.frame['own_ship']['health']['regenerationHealth'] = 0
        low = replace(own, hp=own.max_hp*.2)
        f.world = replace(f.world, ships=tuple(low if s.own else s for s in f.world.ships))
        self.assertFalse(consumable_trigger(f.world, f.frame, 'repair')['triggered'])
        f.frame['own_ship']['health']['regenerationHealth'] = 100.
        self.assertTrue(consumable_trigger(f.world, f.frame, 'repair')['triggered'])

    def test_positive_integer_damage_status_triggers_without_inventing_fire_count(self):
        f=self.fixture()
        for field in ('burning','flooding'):
            for value,expected in ((True,True),(1,True),(2,True),(4,True),(0,False),
                    (False,False),(-1,False),(2.,False),('2',False),(None,False)):
                f.frame['own_ship']['status'].update(burning=0,flooding=0)
                f.frame['own_ship']['status'][field]=value
                with self.subTest(field=field,value=value):
                    observed=decode_consumable_observation(f.world,f.frame,f.world.game_clock,'damage_control')
                    self.assertEqual(observed['eligible'],expected)
                    self.assertEqual(observed['trigger_evidence'][field+'_active'],expected)
                    self.assertNotIn('fire_count',observed['trigger_evidence'])
                    support=BattleSupport(allowed_consumable_names={'damage_control'})
                    support.update(f.world,f.frame,0.)
                    action=support.propose(f.world,f.frame,{},NS(width=1920,height=1080),0.,None)
                    self.assertEqual(action is not None,expected)

    def test_real_181448_burning_two_is_ready_damage_control_evidence(self):
        from datetime import datetime,timezone
        from wows_autopilot.world_state import WorldBuilder
        path=ROOT/'evidence/telemetry/trials/director-training-20261205T181448Z/probe-journal-full.jsonl'
        with path.open(encoding='utf8') as stream:
            frame=next(frame for frame in (json.loads(line) for line in stream)
                if frame['own_ship']['status'].get('burning')==2)
        world=WorldBuilder().build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        observed=decode_consumable_observation(world,frame,world.game_clock,'damage_control')
        self.assertTrue(observed['eligible'])
        self.assertEqual(observed['current_state'],0);self.assertEqual(observed['charges'],5)
        self.assertEqual(observed['trigger_evidence']['burning'],2)
        self.assertTrue(observed['trigger_evidence']['burning_active'])

    def test_real_181448_hydro_uses_visible_distance_when_native_is_missing(self):
        from datetime import datetime,timezone
        from wows_autopilot.world_state import WorldBuilder
        path=ROOT/'evidence/telemetry/trials/director-training-20261205T181448Z/probe-journal-full.jsonl'
        with path.open(encoding='utf8') as stream:
            frame=next(frame for frame in (json.loads(line) for line in stream) if frame['sequence']==88)
        world=WorldBuilder(map_dimensions={'build':'13699633','map':'IDS_SPACES/00_CO_OCEAN','scenario':'ST_Test',
            'width_km':36.,'height_km':36.,'source':'recorded training arena declaration'}).build(frame,
                datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        enemy=next(s for s in world.ships if s.entity_id==38658)
        self.assertIsNone(enemy.native_xz);self.assertIsNotNone(enemy.metric_xz_km)
        observed=decode_consumable_observation(world,frame,world.game_clock,'hydro')
        self.assertTrue(observed['eligible']);self.assertEqual(observed['charges'],3)
        self.assertEqual(observed['trigger_evidence']['position_basis'],'observed_ship_distance')
        unknown=replace(world,map_width_km=None,map_height_km=None)
        self.assertTrue(consumable_trigger(unknown,frame,'hydro')['triggered'])
        away=replace(enemy,metric_velocity_xz_km_s=(-.01,-.02))
        world=replace(world,ships=tuple(away if s.entity_id==enemy.entity_id else s for s in world.ships))
        self.assertTrue(consumable_trigger(world,frame,'hydro')['triggered'])

    def test_approaching_non_training_fletcher_uses_expanded_facts_for_hydro(self):
        f=self.fixture(limits={'hydro':1});enemy=self.nearby_ship(f)
        parameter=4272830448
        f.world=replace(f.world,ships=tuple(replace(s,parameter_id=parameter) if s.entity_id==enemy.entity_id else s for s in f.world.ships))
        raw=next(s for s in f.frame['visible_ships'] if s['uiId']==enemy.entity_id)
        raw['parameter_binding']['parameter_id']=parameter;raw['subtype']='Destroyer'
        self.assertTrue(consumable_trigger(f.world,f.frame,'hydro')['triggered'])

    def test_no_evidence_friendly_or_far_torpedoes_never_trigger_hydro(self):
        f = self.fixture(limits={'hydro': 1})
        f.frame['visible_torpedoes'] = []
        self.assertFalse(consumable_trigger(f.world, f.frame, 'hydro')['triggered'])
        self.torpedo(f, hostile=False)
        self.assertFalse(consumable_trigger(f.world, f.frame, 'hydro')['triggered'])
        self.torpedo(f, distance=8.1)
        self.assertFalse(consumable_trigger(f.world, f.frame, 'hydro')['triggered'])
        self.torpedo(f)
        self.assertTrue(consumable_trigger(f.world, f.frame, 'hydro')['triggered'])

    def test_hydro_uses_8_km_inclusive_independent_of_heading(self):
        for capable, heading, velocity, distance, expected in (
                (True, 180., (0., -1.), 6.5, True),
                (True, 0., (0., 1.), 6.5, True),
                (True, 180., (0., 1.), 6.5, True),
                (False, 180., (0., -1.), 6.5, False),
                (None, 180., (0., -1.), 6.5, False),
                (True, 0., (0., 1.), 8., True),
                (True, 180., (0., -1.), 8.01, False)):
            with self.subTest(capable=capable, heading=heading, velocity=velocity, distance=distance):
                f = self.fixture(limits={'hydro': 1})
                self.nearby_ship(f, heading=heading, velocity=velocity, distance=distance)
                with patch('wows_autopilot.consumable_observation._torpedo_capable', return_value=capable):
                    result = consumable_trigger(f.world, f.frame, 'hydro')
                self.assertEqual(result['triggered'], expected)

    def test_hydro_includes_departing_battleship_with_torpedoes(self):
        f=self.fixture(limits={'hydro':1})
        enemy=self.nearby_ship(f,distance=8.,heading=0.,velocity=(0.,1.))
        f.world=replace(f.world,ships=tuple(replace(s,kind='Battleship',heading_degrees=None)
                        if s.entity_id==enemy.entity_id else s for s in f.world.ships))
        with patch('wows_autopilot.consumable_observation._torpedo_capable',return_value=True):
            self.assertTrue(consumable_trigger(f.world,f.frame,'hydro')['triggered'])

    def test_extracted_shimakaze_and_des_moines_torpedo_facts_are_distinct(self):
        ids = {}
        for name in ('PJSD012_Shimakaze_1943', 'PASC020_Des_Moines_1948'):
            ids[name] = json.loads((ROOT/'assets/parameters/13699633'/str(name+'.json')).read_text(encoding='utf-8'))['parameter_id']
        self.assertIs(_torpedo_capable(ids['PJSD012_Shimakaze_1943']), True)
        self.assertIs(_torpedo_capable(ids['PASC020_Des_Moines_1948']), False)

    def test_hydro_requires_permit_then_acks_on_new_state_and_charge(self):
        f = self.fixture(limits={'hydro': 1})
        with self.assertRaises(ValueError):
            f.io.key_pulse('y')
        with self.assertRaises(InputPreconditionRejected):
            f.gate.authorize_consumable(f.fixture.action('hydro'), f.world, f.frame)
        self.torpedo(f)
        action = f.fixture.action('hydro')
        f.gate.authorize_consumable(action, f.world, f.frame)
        receipt = f.io.key_pulse('y')
        self.assertEqual(f.backend.events, [('key_down', 'y'), ('key_up', 'y')])
        self.assertFalse(receipt['effect_verified'])
        self.assertEqual(f.gate.consumable_acknowledgments, [])
        f.frame['visible_torpedoes'] = []  # Trigger disappearance cannot erase an actual activation ACK.
        f.fixture.advance(f, 2, 100.5, state=3, charges=2, name='hydro')
        self.assertTrue(receipt['activation_observed'])
        self.assertTrue(f.gate.consumable_acknowledgments[-1]['confirmed'])
        self.assertEqual(f.scope.budget['consumable_reserved']['hydro'], 1)

    def test_hydro_trigger_vanishing_before_keydown_sends_nothing(self):
        f = self.fixture(limits={'hydro': 1})
        self.torpedo(f)
        f.gate.authorize_consumable(f.fixture.action('hydro'), f.world, f.frame)
        original = f.backend.assert_target
        def remove_threat():
            original()
            f.frame['visible_torpedoes'] = []
        f.backend.assert_target = remove_threat
        with self.assertRaises(InputPreconditionRejected):
            f.io.key_pulse('y')
        self.assertEqual(f.backend.events, [])
        self.assertFalse(f.raw.cancel.is_set())
        self.assertEqual(f.scope.budget['consumable_reserved']['hydro'], 1)

    def test_hydro_timeout_and_budget_never_repeat_blindly(self):
        f = self.fixture(limits={'hydro': 1})
        self.torpedo(f)
        action = f.fixture.action('hydro')
        f.gate.authorize_consumable(action, f.world, f.frame)
        f.io.key_pulse('y')
        f.fixture.advance(f, 2, 103.5)
        self.assertEqual(f.gate.consumable_pending['hydro']['state'], 'ack_timeout')
        f.decision['world'] = f.world
        f.proposal.update(sourceSequence=2, issuedAt=103.5, expiresAt=105.5)
        f.decision['weapon_preparation']['orders'][0]['expires_at'] = 105.5
        f.gate.accept(f.decision)
        with self.assertRaises(InputPreconditionRejected):
            f.gate.authorize_consumable(action, f.world, f.frame)
        self.assertEqual(f.backend.events, [('key_down', 'y'), ('key_up', 'y')])


if __name__ == '__main__':
    unittest.main()
