"""Host binding uses declared quotas, with the probe's documented default normalization."""
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tools import run_director_training as host
from wows_autopilot.world_state import WorldBuilder


class TrainingTerminalHostTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/director-training-20261205T122843Z'
        read=lambda name:json.loads((self.folder/name).read_text(encoding='utf8'))
        self.frame=read('final-snapshot.json');self.status=read('final-paused-status.json')
        self.plan=read('director-plan.json');self.archived_pause=read('final-pause.json')
        self.context=(self.frame['session'],self.frame['battle_serial'])
        self.now=datetime.fromisoformat(self.status['utc']).replace(tzinfo=timezone.utc)+timedelta(seconds=.01)
        self.world=WorldBuilder().build(self.frame,self.now)

    def classify(self,*,plan=None,pause=None):
        # The original host overwrote pause.json. A reconstructed producer pair
        # is a labelled synthetic adapter fixture, not a recovered observation.
        records={'snapshot.json':self.frame,'paused-status.json':self.status,
                 'pause.json':copy.deepcopy(self.status) if pause is None else pause}
        with patch.object(host,'read',side_effect=lambda path:records.get(Path(path).name)),\
             patch.object(host,'datetime',NS(now=lambda tz:self.now)):
            return host.observe_training_terminal(self.plan['capture_id'],self.context,plan or self.plan,self.world)[0]

    def test_normalizes_only_omitted_default_while_binding_declared_quotas(self):
        self.assertEqual(self.plan['capture_limits']['start_when'],'battle_active')
        self.assertNotIn('start_when',self.status['capture_limits'])
        result=self.classify()
        self.assertTrue(result['recognized'],result)
        self.assertFalse(result['victory_verified'])
        changed=copy.deepcopy(self.plan);changed['capture_limits']['samples']-=1
        self.assertFalse(self.classify(plan=changed)['recognized'])

    def test_real_host_overwritten_pause_is_not_promoted_to_original_probe_receipt(self):
        self.assertFalse(self.classify(pause=self.archived_pause)['recognized'])


if __name__=='__main__':unittest.main()
