import unittest
import json
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.rehearse_formal_shore import rehearse
from tools.run_shore_measurement import ROOT,ShoreMeasurement,check_frame
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps


class FormalShoreMeasurementTests(unittest.TestCase):
    def test_frozen_map_name_and_geometry_use_real_first_shore_frame(self):
        plan=json.loads((ROOT/'output/wp-plans/WP6-first-shore/plan.json').read_bytes())
        archive=ROOT/'evidence/telemetry/trials'/plan['capture_id']
        with (archive/'probe-journal-full.jsonl').open(encoding='utf8') as f:frame=json.loads(next(f))
        check_frame(plan,frame)
        plan['room']['mapName']='IDS_SPACES/23_SHARDS'
        with self.assertRaisesRegex(ValueError,'map'):check_frame(plan,frame)
        plan['room']['mapName']='IDS_SPACES/22_TIERRA_DEL_FUEGO'
        check_frame(plan,frame)
        plan['map_identity']='0'*64
        utc=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,utc)
        with TemporaryDirectory() as tmp,self.assertRaisesRegex(ValueError,'map geometry mismatch'):
            ShoreMeasurement(plan,Path(tmp),world,frame,None,None)
        frame['components']['global']['battleInfo'][0]['data']['mapName']='IDS_SPACES/23_SHARDS'
        del plan['room']['mapName']
        with self.assertRaisesRegex(ValueError,'map'):check_frame(plan,frame)
        plan['room']['mapName']='IDS_SPACES/23_SHARDS'
        check_frame(plan,frame)

    def test_handoff_uses_scoped_combat_execution_for_every_post_contact_pulse(self):
        r=rehearse()
        self.assertTrue(r['stopped'])
        self.assertEqual(r['terminal'],'observed_departure_and_handoff')
        self.assertLess(r['contact']['game_clock'],r['departure']['confirmed_clock'])
        self.assertLessEqual(r['departure']['confirmed_clock'],r['handoff']['clock'])
        actions=r['formal_actions']
        self.assertTrue(actions)
        for item in actions:
            self.assertTrue(item['pulse_proof']['allowed'])
            self.assertEqual(item['action']['kind'],'navigation')
            self.assertEqual(item['pulse_proof']['source_sequence'],item['sequence'])
            self.assertEqual(item['action']['key'],item['pulse_proof']['proposed_key'])
        end_keys=[v['key'] for v in r['stop']['input_receipts']]
        self.assertEqual([key for _,key in r['inputs']],['w','e','e','q','q']+
                         [a['action']['key'] for a in actions]+end_keys)

    def test_warning_without_contact_ends_under_neutral_recovery(self):
        r=rehearse(warning_only=True)
        self.assertTrue(r['stopped']);self.assertEqual(r['terminal'],'state4_without_contact')
        self.assertIsNone(r['contact']);self.assertEqual(r['formal_actions'],[])

    def test_observed_obstruction_without_state_four_still_uses_combat_pilot(self):
        r=rehearse(no_warning=True)
        self.assertTrue(r['contact']['obstructed'])
        self.assertIsNone(r['contact']['evidence'])
        self.assertEqual(r['terminal'],'observed_departure_and_handoff')
        self.assertTrue(r['formal_actions'])
