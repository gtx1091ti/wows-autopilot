import hashlib
import tempfile
import unittest
from pathlib import Path

from tools.review_foundation_replay import audit_case, side_of


class ReplayAuditTests(unittest.TestCase):
    def report(self, root):
        (root / 'source.jsonl').write_bytes(b'unchanged source\n')
        row = {
            't': 0, 'focus': 1, 'refreshed': True, 'confirmed_removed': [],
            'strategy': {'goal': 'engage_or_pursue', 'phase': 'combat'},
            'own': {'x': 0, 'n': 0, 'h': 0, 'speed': 20},
            'enemies': [{'id': '1', 'x': -5, 'n': 5, 'h': 0}],
            'tactical': {'target': '1', 'side': 1, 'mode': 'heading', 'heading': 0},
            'main_order': {'target_id': 1, 'weapon_release_authorized': False},
            'secondary_order': {'target_id': 1, 'weapon_release_authorized': False},
            'suggested_controls': {'telegraph': 1}, 'recorded_controls': {'telegraph': 4},
        }
        return {'id': 'test', 'title': 'test', 'source': 'source.jsonl',
            'source_sha256': hashlib.sha256((root / 'source.jsonl').read_bytes()).hexdigest(),
            'rows': [row], 'processed_frames': 1, 'source_frames': 1, 'failure': None,
            'client_inputs': 0, 'native_input_backend_created': False,
            'evidence_kind': 'recorded_frames', 'events': []}

    def test_stable_side_metadata_is_not_physical_sector_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = self.report(root); result = audit_case(report, root)
            self.assertTrue(result['integration_checks_passed'])
            self.assertEqual(result['intent_side_switches'], [])
            self.assertEqual(result['sector_audit']['recorded_pose_disagrees_with_intent'], 1)
            self.assertEqual(result['sector_audit']['combat_requested_heading_static_side_disagrees'], 1)
            self.assertFalse(result['sector_audit']['physical_sector_maintenance_verified'])
            self.assertEqual(result['sector_audit']['recorded_mount_samples_available'], 0)

    def test_input_authority_or_target_owner_violation_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = self.report(root)
            report['rows'][0]['main_order'].update(target_id=2, weapon_release_authorized=True)
            result = audit_case(report, root)
            self.assertFalse(result['integration_checks_passed'])
            self.assertFalse(result['checks']['main_target_matches_global_owner'])
            self.assertFalse(result['checks']['no_weapon_release_authority'])

    def test_mutated_source_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = self.report(root)
            (root / 'source.jsonl').write_bytes(b'mutated')
            self.assertFalse(audit_case(report, root)['checks']['source_hash_unchanged'])

    def test_axis_deadband_does_not_invent_a_firing_side(self):
        self.assertIsNone(side_of(1))
        self.assertIsNone(side_of(179))
        self.assertEqual(side_of(45), 1)
        self.assertEqual(side_of(-45), -1)


if __name__ == '__main__':
    unittest.main()
