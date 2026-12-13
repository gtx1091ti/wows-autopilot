import unittest
import json,tempfile,hashlib
from pathlib import Path
from unittest.mock import patch
from wows_autopilot.battle_outcome import build_outcome,validate_outcome


class BattleOutcomeTests(unittest.TestCase):
    def build(self,extra=None,annotation=None):
        return build_outcome({'capture_id':'case',**(extra or {})},summary_source='summary.json',summary_sha256='a'*64,manual_annotation=annotation)

    def test_battle_inactive_is_not_victory_or_unattended_success(self):
        r=self.build({'battle_terminal':{'recognized':True,'battle_outcome':'unknown'}})
        self.assertEqual(r['result']['value'],'unknown');self.assertIsNone(r['automation']['unattended_complete_verified'])
        self.assertIn('terminal_unverified',[x['code'] for x in r['classification']])

    def test_no_damage_statistics_remain_unknown_despite_fire_inputs(self):
        r=self.build({'complete_fire_input_events':21})
        self.assertEqual(r['metrics']['main_fire_events']['value'],21)
        self.assertIsNone(r['metrics']['damage_main']['value']);self.assertIsNone(r['metrics']['main_hit_rate']['value'])

    def test_takeover_annotation_must_match_capture(self):
        self.assertIsNone(self.build(annotation={'capture_id':'other','manual_takeover_confirmed':True})['automation']['manual_takeover_confirmed'])
        self.assertTrue(self.build(annotation={'capture_id':'case','manual_takeover_confirmed':True})['automation']['manual_takeover_confirmed'])

    def test_symptom_not_inferred_as_death_and_unknowns_not_silenced(self):
        r=self.build({'failure':'matching living own ship with positive health required'})
        self.assertEqual(r['classification'][0]['code'],'binding_or_own_state');self.assertEqual(r['result']['value'],'unknown')
        self.assertEqual(self.build({'failure':'new unexpected failure'})['classification'][0]['code'],'undetermined')

    def test_unavailable_cannot_be_reported_as_zero(self):
        r=self.build();r['metrics']['damage_main']['value']=0
        with self.assertRaises(ValueError):validate_outcome(r)

    def test_outcome_failure_cannot_block_archive_finalization(self):
        from tools.run_director_training import finalize_with_outcome
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);summary=folder/'director-training-summary.json';summary.write_text('{"capture_id":"fixture"}')
            with patch('wows_autopilot.battle_outcome.write_outcome',side_effect=ValueError('injected result failure')):
                finalize_with_outcome(folder,summary)
            error=json.loads((folder/'battle-outcome-error.json').read_text())
            manifest=json.loads((folder/'battle-archive-manifest.json').read_text())
            self.assertEqual(error['exception_type'],'ValueError')
            self.assertEqual(error['summary_sha256'],hashlib.sha256(summary.read_bytes()).hexdigest())
            self.assertIn('battle-outcome-error.json',manifest['files'])
            self.assertIn('director-training-summary.json',manifest['files'])


if __name__=='__main__':unittest.main()
