import json,unittest
from pathlib import Path
from wows_autopilot.ranging_validation import assess_ranging


class RangingValidationTests(unittest.TestCase):
    def test_locked_target_persistent_disagreement_is_not_accepted_as_transient(self):
        path=Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/fire-control-20261203T181332240273Z/frames.jsonl'
        frames=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        rejected=[f for f in frames if not assess_ranging(f)['consistent']]
        self.assertEqual([f['sequence'] for f in rejected],list(range(142,167)))
        self.assertGreater(rejected[-1]['game_clock']-rejected[0]['game_clock'],12)
        self.assertTrue(all(assess_ranging(f)['range_disagreement_m']>1000 for f in rejected))

    def test_first_live_capture_rejects_startup_mismatch_and_range_sentinel(self):
        path=Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/fire-control-20261203T172733206103Z/frames.jsonl'
        frames=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        results=[assess_ranging(f) for f in frames]
        self.assertEqual(results[0]['state'],'ranging_sources_disagree')
        self.assertGreater(results[0]['range_disagreement_m'],12000)
        self.assertEqual(sum(r['consistent'] for r in results),141)
        self.assertEqual(sum(r['state']=='ui_range_invalid_or_out_of_range' for r in results),38)
        self.assertLess(results[-1]['range_disagreement_m'],5)
