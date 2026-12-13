"""Frozen map transform checks using synthetic frames and real local UI sources."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.test_static_navigation_map import fixture
from tests import test_static_navigation_map as navigation_fixtures
from wows_autopilot.map_visualization import MapVisualizationAssets
from wows_autopilot.navigation_map_binding import validate_navigation_map_binding
from wows_autopilot.static_map_dimensions import StaticMapDimensions


ROOT = Path(__file__).resolve().parents[1]


class NavigationMapBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets = MapVisualizationAssets(ROOT)

    def fixture(self):
        world, frame = fixture(width=48., height=36., ratio=2., margin=(.25, .25))
        world.age_seconds = 0.
        rect = self.assets._draw_rect('spaces/15_ne_north', frame)
        report = dict(source_session=world.source_session, battle_serial=world.battle_serial,
            source_frame=world.sequence, drawRect=rect, metric_calibration=copy.deepcopy(world.map_calibration),
            frozen_map_identity='synthetic-test-geometry')
        public = dict(mapName=world.map_name, frame='centered_east_north_km', widthKm=48., heightKm=36.)
        return world, frame, report, public

    def check(self, world, frame, report, public):
        return validate_navigation_map_binding(report, world, frame, public_map=public, assets=self.assets)

    def test_later_fresh_frame_with_same_transform_is_allowed_without_asset_io(self):
        world, frame, report, public = self.fixture()
        frame.update(sequence=11, game_clock=100.5)
        world.sequence, world.game_clock = 11, 100.5
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('no per-frame file IO')), \
                patch.object(Path, 'read_text', side_effect=AssertionError('no per-frame file IO')):
            result = self.check(world, frame, report, public)
        self.assertEqual(result['state'], 'frozen_navigation_map_binding_verified')
        self.assertEqual(result['drawRect'], dict(x=-.5, y=-.5, width=2., height=2.))
        self.assertEqual((result['width_km'], result['height_km']), (48., 36.))
        self.assertFalse(result['execute'])

    def test_same_size_translation_and_crop_changes_are_rejected(self):
        for axis in ('x', 'y', 'ratio'):
            world, frame, report, public = self.fixture()
            border = frame['components']['global']['mapBorder'][0]['data']
            if axis == 'ratio': border['ratio'] = 2.1
            else: border['relativeMargin'][axis] = .3
            with self.subTest(axis=axis), self.assertRaisesRegex(ValueError, 'drawRect changed'):
                self.check(world, frame, report, public)

    def test_missing_duplicate_and_wrong_entity_border_fail_closed(self):
        for change in ('missing', 'duplicate', 'entity', 'nan', 'boolean'):
            world, frame, report, public = self.fixture()
            groups = frame['components']['global']
            if change == 'missing': del groups['mapBorder']
            elif change == 'duplicate': groups['mapBorder'] *= 2
            elif change == 'entity': groups['mapBorder'][0]['entity_id'] = 1234
            elif change == 'nan': groups['mapBorder'][0]['data']['ratio'] = float('nan')
            else: groups['mapBorder'][0]['data']['ratio'] = True
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'unavailable'):
                self.check(world, frame, report, public)

    def test_changed_height_and_unknown_dimension_are_rejected(self):
        for height in (42., None, True):
            world, frame, report, public = self.fixture()
            world.map_height_km = height
            with self.subTest(height=height), self.assertRaises(ValueError):
                self.check(world, frame, report, public)

    def test_verified_owned_crosscheck_can_differ_slightly_from_static_nominal(self):
        world, frame = navigation_fixtures.StaticNavigationMapTests().owned_fixture()
        world.age_seconds = 0.
        proof = StaticMapDimensions(ROOT).resolve(world.map_name, frame)
        proof.update(method='static_map_current_frame_dimensions', map_key=world.map_calibration['map_key'])
        report = dict(source_session=world.source_session, battle_serial=world.battle_serial,
            source_frame=world.sequence, drawRect=proof['drawRect'], metric_calibration=proof)
        public = dict(mapName=world.map_name, frame='centered_east_north_km', widthKm=36., heightKm=36.)
        for width, accepted in ((35.9963, True), (35., False)):
            world.map_width_km = world.map_calibration['width_km'] = width
            world.map_calibration['width_native'] = width/world.native_unit_km
            if accepted:
                result = self.check(world, frame, report, public)
                self.assertEqual(result['observed_dimension_relative_tolerance'], .02)
                self.assertEqual(result['frozen_width_km'], 36.)
            else:
                with self.assertRaisesRegex(ValueError, 'dimensions'):
                    self.check(world, frame, report, public)
        world.map_width_km = world.map_calibration['width_km'] = 35.9963
        world.map_calibration['width_native'] = 35.9963/world.native_unit_km
        world.map_calibration['capture_id'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'owned projection proof'):
            self.check(world, frame, report, public)

    def test_arena_dimensions_with_owned_projection_stay_bound(self):
        # Live battle 3: CombatLoop sets the world dimensions to the reviewed arena while the
        # calibration is the owned projection a few millimetres different. Must not fail.
        world, frame = navigation_fixtures.StaticNavigationMapTests().owned_fixture()
        world.age_seconds = 0.
        proof = StaticMapDimensions(ROOT).resolve(world.map_name, frame)
        proof.update(method='static_map_current_frame_dimensions', map_key=world.map_calibration['map_key'])
        report = dict(source_session=world.source_session, battle_serial=world.battle_serial,
            source_frame=world.sequence, drawRect=proof['drawRect'], metric_calibration=proof)
        public = dict(mapName=world.map_name, frame='centered_east_north_km', widthKm=36., heightKm=36.)
        measured = 36.0000053
        world.map_calibration['width_km'] = measured
        world.map_calibration['width_native'] = measured/world.native_unit_km
        world.map_width_km = 36.
        result = self.check(world, frame, report, public)
        self.assertEqual(result['observed_dimension_relative_tolerance'], .02)
        # The proof's own provenance is still enforced.
        world.map_calibration['width_native'] = 35./world.native_unit_km
        with self.assertRaisesRegex(ValueError, 'owned native dimensions'):
            self.check(world, frame, report, public)

    def test_static_dimensions_do_not_receive_measurement_tolerance(self):
        world, frame, report, public = self.fixture()
        world.map_calibration = dict(report['metric_calibration'], method='static_map_current_frame_dimensions')
        world.map_width_km = 47.9963
        with self.assertRaisesRegex(ValueError, 'dimensions'):
            self.check(world, frame, report, public)

    def test_foreign_context_map_scenario_build_and_old_frames_are_rejected(self):
        for change in ('session', 'battle', 'map', 'scenario', 'build', 'regressed', 'stale', 'inactive'):
            world, frame, report, public = self.fixture()
            info = frame['components']['global']['battleInfo'][0]['data']
            if change == 'session': world.source_session = frame['session'] = 'foreign'
            elif change == 'battle': world.battle_serial = frame['battle_serial'] = 2
            elif change == 'map': world.map_name = info['mapName'] = 'IDS_SPACES/17_NA_FAULT_LINE'
            elif change == 'scenario': info['scenario'] = 'other'
            elif change == 'build': frame['game_version'] = '15,11,0,999'
            elif change == 'regressed': world.sequence = frame['sequence'] = 9
            elif change == 'stale': world.age_seconds = .76
            else: frame['battle_started'] = False
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(world, frame, report, public)

    def test_forged_frozen_source_and_public_dimensions_are_rejected(self):
        for change in ('hash', 'source_sequence', 'source_battle_bool', 'unknown_method', 'public_height', 'missing_proof'):
            world, frame, report, public = self.fixture()
            if change == 'hash': report['drawRect']['ui_formula_source_hashes'] = {}
            elif change == 'source_sequence': report['drawRect']['source_frame'] = 8
            elif change == 'source_battle_bool': report['drawRect']['battle_serial'] = True
            elif change == 'unknown_method': report['metric_calibration']['method'] = 'square_assumption'
            elif change == 'public_height': public['heightKm'] = 48.
            else: del report['metric_calibration']
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(world, frame, report, public)


if __name__ == '__main__':
    unittest.main()
