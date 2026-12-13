import copy
import json
import math
import shutil
import unittest
from dataclasses import replace
from pathlib import Path

from wows_autopilot.main_factory import load_main_models
from wows_autopilot.surface_ship_facts import load_surface_catalog, surface_weapon_summary
from wows_autopilot.foundation_replay_bridge import FoundationReplayBridge
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.impact_aim_policy import candidate_groups, select_impact_region
from wows_autopilot.structured_main_aim import StructuredAimModel
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.ship_components import unique_component
from wows_autopilot.target_acquisition import TargetAcquisition
from tests import test_structured_main_aim as aim_fixtures
from tests.test_director_training_bridge import observation, public_map, enemy

ROOT = Path(__file__).resolve().parents[1]


class SurfaceShipRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_surface_catalog(ROOT)
        cls.models = load_main_models(ROOT)

    def test_all_surface_ids_load_into_the_real_main_factory(self):
        self.assertEqual(set(self.models), {int(k) for k in self.catalog['ships']})
        self.assertEqual(len(self.models), 1186)
        self.assertEqual(sum(not m.coarse_dimensions_only for m in self.models.values()), 4)
        for ident, model in self.models.items():
            self.assertEqual(model.dimensions.parameter_id, ident)
            if model.coarse_dimensions_only:
                self.assertIsNone(model.armor_selector)
                self.assertFalse(model.provenance['effective_loadout_known'])
                self.assertFalse(model.provenance['armor_mesh_available'])
                self.assertFalse(model.provenance['armor_angle_check_available'])

    def test_original_four_dimensions_propulsion_and_real_armor_remain_exact(self):
        for name in ('PGSB210_Schlieffen', 'PJSB018_Yamato_1944', 'PASC020_Des_Moines_1948', 'PJSD012_Shimakaze_1943'):
            raw = json.loads((ROOT/f'assets/parameters/13699633/{name}.json').read_text())
            hull, engine = unique_component(raw['raw_ship'], 'hull'), unique_component(raw['raw_ship'], 'engine')
            model = self.models[raw['parameter_id']]
            expected = ShipDimensions(hull['size'][0], hull['deckHeight'], parameter_id=raw['parameter_id'])
            self.assertEqual(model.dimensions, expected)
            self.assertEqual(model.max_speed_knots, PropulsionParameters.from_components(hull, engine, {'speedCoef': 1.05}).max_forward)
            self.assertIsNotNone(model.armor_selector)
            self.assertFalse(model.coarse_dimensions_only)
            self.assertIsNone(model.provenance)

    def test_expanded_hulls_keep_variant_choice_and_limits_in_model(self):
        model = next(m for m in self.models.values() if m.coarse_dimensions_only and m.provenance['hull_variant_count'] > 1)
        p = model.provenance
        selected = next(v for v in p['hull_variants'] if v['component'] == p['selected_nominal_hull_component'])
        self.assertEqual(model.dimensions.length, selected['length_m'])
        self.assertEqual(model.dimensions.deck_height, selected['deck_height_m'])
        self.assertGreaterEqual(model.dimensions.length, p['length_range_m'][0])
        self.assertLessEqual(model.dimensions.length, p['length_range_m'][1])
        self.assertEqual(model.dimensions.waterline_height, 0.)
        self.assertFalse(p['effective_loadout_known'])

    def test_coarse_auto_region_obeys_class_range_and_impact_pose_without_fake_plate_angles(self):
        for kind in ('Battleship', 'Cruiser', 'Destroyer', 'AirCarrier'):
            for distance in (5., 16., 16.01, 22.):
                for angle in (0., 45., 45.01, 70., 90.):
                    for end in ('bow', 'stern'):
                        pose = {'aspect_degrees': angle, 'range_km': distance, 'exposed_end': end, 'incoming_local_xz': (1., .2)}
                        result = select_impact_region(kind, pose, None, coarse_dimensions_only=True)
                        self.assertEqual(result['selected_part'], candidate_groups(kind, pose)[0][0])
                        self.assertFalse(result['armor_angle_checked'])
                        self.assertFalse(result['armor_mesh_available'])
                        self.assertFalse(result['exact_citadel_location_known'])
                        self.assertEqual(result['candidates'], [])
                        self.assertFalse(result['weapon_release_authorized'])

    def test_missing_armor_does_not_implicitly_enable_coarse_mode(self):
        pose = {'aspect_degrees': 70., 'range_km': 12., 'exposed_end': 'bow', 'incoming_local_xz': (1., .2)}
        self.assertIsNone(select_impact_region('Cruiser', pose, None)['selected_part'])
        with self.assertRaises(ValueError):
            select_impact_region('Cruiser', pose, object(), coarse_dimensions_only=True)
        with self.assertRaises(ValueError):
            StructuredAimModel(ShipDimensions(200, 8, parameter_id=7), 45, object(), coarse_dimensions_only=True)

    def test_coarse_model_flows_through_shared_auto_aim_and_final_lead(self):
        f = aim_fixtures.StructuredMainAimTests(); f.setUp()
        f.core.models[7001] = StructuredAimModel(ShipDimensions(220, 7, parameter_id=7001), 45,
            coarse_dimensions_only=True, provenance={'fixture': True, 'armor_mesh_available': False})
        for sequence in range(61):
            f.sample(sequence)
            result = f.prepare(structured_aim_part='auto')
        prepared = result['main_preparation']
        self.assertEqual(prepared['state'], 'structured_aim_ready')
        self.assertEqual(prepared['target_model_scope'], 'coarse_dimensions_only')
        self.assertTrue(prepared['armor_selection']['coarse_dimensions_only'])
        self.assertFalse(prepared['armor_selection']['armor_angle_checked'])
        final = f.core.make_lead(prepared, 5., final=True, aim_part=prepared['lead']['aim_part'], reselect=True)
        self.assertIsNotNone(final)
        self.assertTrue(final['impact_selection']['coarse_dimensions_only'])

    def test_special_fast_ship_degrades_one_target_without_tracker_exception_or_clipping(self):
        real = next(m for m in self.models.values() if m.max_speed_knots > 70)
        self.assertFalse(real.motion_estimator_supported)
        self.assertFalse(real.provenance['speed_bound_clipped'])
        f = aim_fixtures.StructuredMainAimTests(); f.setUp()
        model = StructuredAimModel(ShipDimensions(real.dimensions.length, real.dimensions.deck_height, parameter_id=7001),
            real.max_speed_knots, coarse_dimensions_only=True, provenance=real.provenance, motion_estimator_supported=False)
        f.core.models[7001] = model
        f.sample(0)
        result = f.prepare(reply=False)['main_preparation']
        self.assertEqual(result['state'], 'target_motion_model_unsupported')
        self.assertTrue(result['degraded_target_only'])
        self.assertEqual(result['declared_speed_bound_knots'], real.max_speed_knots)
        self.assertIsNone(f.core.track)
        # Current hull geometry remains available to target acquisition.
        acquisition = TargetAcquisition({7001: model}, {}, .03)
        acquisition_world=replace(f.world,ships=tuple(replace(s,heading_degrees=0.) if s.entity_id==7 else s for s in f.world.ships))
        self.assertIsNotNone(acquisition.decision(acquisition_world, f.frame, 7, f.now))
        # Returning to a supported model in the same battle warms normally.
        f.core.models[7001] = StructuredAimModel(ShipDimensions(200, 6, parameter_id=7001), 45, coarse_dimensions_only=True)
        f.sample(1)
        self.assertEqual(f.prepare(reply=False)['main_preparation']['state'], 'waiting_for_new_projection')

    @unittest.skipUnless(shutil.which('node'), 'Node worker required')
    def test_bridge_uses_expanded_catalog_without_changing_four_original_policy_numbers(self):
        bridge = FoundationReplayBridge(ROOT); self.addCleanup(bridge.close)
        self.assertEqual(len(bridge.catalog), 1186)
        for key in self.catalog['detailed_precedence_ids']:
            f = bridge.catalog[key]; kind = f['kind']; torpedoes = bool(f['batteries']['torpedoes'])
            old = {'source': 'offline_replay_envelope_v1: explicit conservative assumptions, not observed effective loadout',
                'version': 1, 'effectiveRangeKm': max(c['base_range_km'] or 0 for c in f['batteries']['artillery']) * 1.5,
                'advantageRangeKm': 8 if kind == 'Destroyer' else 12.5 if torpedoes else 9,
                'mainMultiplier': .35 if kind == 'Destroyer' else .6 if kind == 'Cruiser' else 1,
                'closePressure': 4 if kind == 'Destroyer' and torpedoes else 2 if torpedoes else .5,
                'speedUpperKnots': max(45, f['base_speed_knots'] * 1.2), 'turnRateUpperDegS': 3, 'accelerationUpperKnotsS': 2,
                'torpedoThreatBoundDeclared': torpedoes}
            self.assertEqual(bridge.profile_policy(int(key)), old)
        for key, fact in bridge.catalog.items():
            policy = bridge.profile_policy(int(key))
            self.assertGreater(policy['effectiveRangeKm'], 0)
            json.dumps(policy, allow_nan=False)
            if not surface_weapon_summary(fact)['has_main_battery']:
                self.assertFalse(policy['mainBatteryAvailable'])

    @unittest.skipUnless(shutil.which('node'), 'Node worker required')
    def test_real_director_process_accepts_non_four_carrier_and_retains_no_main_annotation(self):
        bridge = DirectorTrainingBridge(ROOT, public_map()); self.addCleanup(bridge.close)
        fact = next(f for f in bridge.catalog.values() if f['kind'] == 'AirCarrier')
        target = enemy(); target.parameter_id = fact['parameter_id']; target.hp = target.max_hp = fact['base_health']
        result = bridge.observe(*observation(enemies=(target,)))
        self.assertEqual(result['proposal']['status'], 'planning_proposal')
        binding = result['proposal']['diagnostics']['visibleContactBindings'][0]
        self.assertEqual(binding['parameterId'], fact['parameter_id'])
        self.assertFalse(binding['mainBatteryAvailable'])
        self.assertFalse(binding['airThreatModelled'])
        self.assertEqual(binding['maximumMainCaliberMm'], 0)
        self.assertFalse(result['execute'])


if __name__ == '__main__':
    unittest.main()
