"""Actual captured state through production ammo feedback and main release gate."""
import copy
import json
from pathlib import Path
import unittest

from tools.analyze_ammunition_semantics import analyze_capture
from tools.replay_ammunition_feedback import declared_keymap, read_capture, replay_frames, verified_keymap
from wows_autopilot.ammunition_feedback import AmmunitionFeedback

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / 'evidence/telemetry/trials/ammo-observation-20261205T101140Z'
FIRST = ROOT / 'evidence/telemetry/trials/ammo-observation-20261205T091502Z'


class AmmunitionFeedbackLiveReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frames, cls.inputs = read_capture(CAPTURE)
        cls.schema = json.loads((ROOT / 'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))
        cls.keymap = declared_keymap('13699633', 4074714928)

    def replay(self, frames=None, inputs=None):
        return replay_frames(frames if frames is not None else self.frames,
                             inputs if inputs is not None else self.inputs, self.schema, self.keymap)

    def test_real_capture_request_ack_and_loaded_ready_are_separate(self):
        result = self.replay()
        self.assertTrue(all(result['checks'].values()))
        self.assertEqual([r['source_frame'] for r in result['requests']], [59, 114])
        self.assertEqual([e['source_frame'] for e in result['selection_acknowledgments']], [60, 115])
        self.assertEqual([e['source_frame'] for e in result['reload_revalidations']], [114, 169])
        self.assertTrue(all(e['ammunition_gate_blocked'] for e in result['selection_acknowledgments']))
        self.assertTrue(result['complete_forced_reload_round_trip'])
        self.assertEqual(result['native_inputs_in_replay'], 0)
        self.assertFalse(result['weapon_release_authorized'])
        self.assertEqual(len(result['excluded_single_key_or_unmapped_inputs']), 1)

    def test_he_ready_then_next_ap_request_in_same_frame_blocks_again(self):
        result = self.replay()
        sequence = [o for o in result['observations'] if o['sequence'] == 114]
        self.assertEqual([o['stage'] for o in sequence], ['observation', 'recorded_request'])
        self.assertEqual([o['ammunition_gate_blocked'] for o in sequence], [False, True])

    def test_final_ready_is_required_not_just_selection_ack(self):
        frames = copy.deepcopy(self.frames)
        for row in frames[-1]['components']['global']['gun']:
            if row['data'].get('type') == 0:
                row['data']['state'] = 3
        result = self.replay(frames)
        self.assertEqual(len(result['selection_acknowledgments']), 2)
        self.assertEqual(len(result['reload_revalidations']), 1)
        self.assertFalse(result['complete_forced_reload_round_trip'])
        self.assertIn('ammunition', result['final_release_blockers'])

    def test_partial_historical_burst_is_not_claimed_as_force_reload_request(self):
        result = self.replay(inputs=self.inputs[:-1])
        self.assertEqual(len(result['requests']), 1)
        self.assertFalse(result['complete_forced_reload_round_trip'])

    def test_incomplete_first_capture_cannot_issue_verified_asset(self):
        frames, inputs = read_capture(FIRST)
        result = self.replay(frames, inputs)
        self.assertFalse(result['complete_forced_reload_round_trip'])
        with self.assertRaisesRegex(ValueError, 'both complete'):
            verified_keymap(analyze_capture(FIRST, self.schema), result, frames, FIRST)

    def test_verified_asset_is_specific_and_does_not_grant_release(self):
        result = self.replay()
        keymap = verified_keymap(analyze_capture(CAPTURE, self.schema), result, self.frames, CAPTURE)
        self.assertTrue(keymap['native_verified'])
        self.assertEqual(keymap['ship_parameter_id'], 4074714928)
        self.assertEqual(keymap['build'], '13699633')
        self.assertFalse(keymap['weapon_release_authorized'])
        self.assertIn('Projectile or impact ammunition identity', keymap['verification_scope']['not_verified'])
        self.assertTrue(AmmunitionFeedback(keymap, ui_schema=self.schema).keymap['native_verified'])

    def test_wrong_ship_cannot_use_verified_asset_builder(self):
        frames = copy.deepcopy(self.frames)
        frames[0]['own_ship']['parameter_binding']['parameter_id'] = 123
        with self.assertRaisesRegex(ValueError, 'tested build and Schlieffen'):
            verified_keymap(analyze_capture(CAPTURE, self.schema), self.replay(), frames, CAPTURE)


if __name__ == '__main__':
    unittest.main()
