"""A selection ACK must never be promoted to a complete reload without edges."""
import copy
import json
from pathlib import Path
import unittest

from tools.analyze_ammunition_semantics import analyze_capture, analyze_frames

ROOT = Path(__file__).resolve().parents[1]
FIRST = ROOT / 'evidence/telemetry/trials/ammo-observation-20261205T091502Z'
SECOND = ROOT / 'evidence/telemetry/trials/ammo-observation-20261205T100106Z'


class AmmunitionEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads((ROOT / 'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))
        with (FIRST / 'frames.jsonl').open(encoding='utf-8') as stream:
            cls.base = json.loads(next(stream))

    def frame(self, sequence, ammo='AP', states=(1, 1, 1, 1)):
        frame = copy.deepcopy(self.base)
        frame.update(sequence=sequence, game_clock=100 + sequence * .5)
        shell = 4171219760 if ammo == 'AP' else 4172268336
        fire = frame['own_ship']['fire_control']
        fire['selected_ammo_ids']['main'] = shell
        fire['ammo_parameters']['main'].update(id=shell, ammoType=ammo)
        mains = [r for r in frame['components']['global']['gun'] if r['data'].get('type') == 0]
        for row, state in zip(mains, states):
            row['data']['state'] = state
        return frame

    def test_live_first_capture_has_one_complete_cycle_and_incomplete_return(self):
        result = analyze_capture(FIRST, self.schema)
        self.assertEqual(result['successful_key_pulses'], 5)
        self.assertEqual(len(result['changes']), 2)
        he, ap = result['changes']
        self.assertEqual(he['to_ammo']['type'], 'HE')
        self.assertTrue(he['ui_reload_complete'])
        self.assertEqual(he['sequence'], 105)
        self.assertEqual(he['ready']['sequence'], 159)
        self.assertAlmostEqual(he['observed_reload_seconds'], 27.06, delta=.05)
        self.assertTrue(he['selected_id_changed_before_ready'])
        self.assertFalse(ap['ui_reload_complete'])
        self.assertEqual(ap['sequence'], 160)
        self.assertFalse(result['round_trip_ui_reload_complete'])
        self.assertEqual(result['ui_field_values']['selectedAmmo'], [0])
        self.assertEqual(result['ui_field_values']['selectedNextAmmo'], [0])
        self.assertEqual(result['ui_field_values']['canForceReload'], [[False]])

    def test_live_second_capture_has_no_switch_evidence(self):
        result = analyze_capture(SECOND, self.schema)
        self.assertEqual(result['successful_key_pulses'], 0)
        self.assertEqual(result['changes'], [])
        self.assertFalse(result['round_trip_ui_reload_complete'])

    def test_selection_and_ready_without_new_reload_edge_are_insufficient(self):
        result = analyze_frames([self.frame(1), self.frame(2, 'HE'), self.frame(3, 'HE')], [], self.schema)
        self.assertFalse(result['changes'][0]['ui_reload_complete'])

    def test_existing_reload_is_not_a_new_ammunition_reload(self):
        result = analyze_frames([self.frame(1, states=(3,) * 4), self.frame(2, 'HE', (3,) * 4),
                                 self.frame(3, 'HE')], [], self.schema)
        self.assertFalse(result['changes'][0]['ui_reload_complete'])

    def test_every_mount_must_show_new_reload(self):
        result = analyze_frames([self.frame(1), self.frame(2, 'HE', (3, 3, 3, 1)),
                                 self.frame(3, 'HE')], [], self.schema)
        self.assertFalse(result['changes'][0]['ui_reload_complete'])
        self.assertEqual(len(result['changes'][0]['post_change_reload_seen']), 3)

    def test_missing_mount_does_not_shrink_required_battery(self):
        missing = self.frame(2, 'HE', (3,) * 4)
        missing['components']['global']['gun'] = [r for r in missing['components']['global']['gun']
            if not (r['data'].get('type') == 0 and r['data']['index'] == 3)]
        result = analyze_frames([self.frame(1), missing, self.frame(3, 'HE')], [], self.schema)
        self.assertEqual(len(result['changes'][0]['required_gun_ids']), 4)
        self.assertFalse(result['changes'][0]['ui_reload_complete'])

    def test_complete_round_trip_uses_two_new_per_mount_cycles(self):
        frames = [self.frame(1), self.frame(2, 'HE', (3,) * 4), self.frame(3, 'HE'),
                  self.frame(4, 'AP', (3,) * 4), self.frame(5)]
        result = analyze_frames(frames, [], self.schema)
        self.assertTrue(result['round_trip_ui_reload_complete'])
        self.assertFalse(result['projectile_ammunition_verified'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_cannot_bridge_battle_contexts(self):
        altered = self.frame(2)
        altered['session'] = 'another-battle'
        with self.assertRaisesRegex(ValueError, 'multiple battle contexts'):
            analyze_frames([self.frame(1), altered], [], self.schema)

    def test_unbound_own_ui_cannot_supply_reload_evidence(self):
        altered = self.frame(2, 'HE', (3,) * 4)
        altered['components']['global']['selfVehicle'][0]['entity_id'] += 1
        result = analyze_frames([self.frame(1), altered, self.frame(3, 'HE')], [], self.schema)
        self.assertFalse(result['changes'][0]['ui_reload_complete'])
        self.assertEqual(len(result['invalid_ui_frames']), 1)


if __name__ == '__main__':
    unittest.main()
