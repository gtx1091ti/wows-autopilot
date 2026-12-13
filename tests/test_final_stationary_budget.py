import json,tempfile,unittest
from pathlib import Path
from tools.run_final_stationary_lab import reserve_training_shot

class FinalStationaryBudgetTests(unittest.TestCase):
    def test_reserved_uncertain_inputs_still_count_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'budget.json'
            for n in range(4):reserve_training_shot(path,{'run':'a' if n<2 else 'retry','insertion_verified':False})
            with self.assertRaisesRegex(ValueError,'exhausted'):reserve_training_shot(path,{'run':'another_retry'})
            self.assertEqual(len(json.loads(path.read_text())['reservations']),4)
