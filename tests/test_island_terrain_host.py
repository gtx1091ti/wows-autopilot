import unittest
from tools.check_wp2b_candidate_host import ROOT, exercise
from tools.run_island_training import terrain_evidence

class IslandTerrainHostTests(unittest.TestCase):
    def test_real_spawn_capture_contract_and_independent_trigger_criteria(self):
        spec=ROOT/'output/wp-reports/WP2b-island-host-smoke-20261207T003815Z/sweep.json'
        result=exercise(spec,171)
        self.assertTrue(result['trigger']['passed'])
        self.assertEqual(result['indices'],[0,1])
        self.assertTrue(result['recovery']['stopped_observed'])
        self.assertEqual(set(result['inputs']),{'navigation_key'})
        fallback=[r for r in result['trace'] if (r['terrain_guard'] or {}).get('candidateCount') is not None]
        self.assertFalse(terrain_evidence(fallback)['passed'])
        hit=next(r for r in result['trace'] if r['sequence'] in result['trigger']['enumerated_frames'])
        self.assertGreater(hit['terrain_guard']['rankedForward'][0]['turn'],0)
