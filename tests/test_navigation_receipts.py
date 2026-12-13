import unittest
from wows_autopilot.control_rollout import Controls
from wows_autopilot.navigation_receipts import receipt_programs


class ReceiptTests(unittest.TestCase):
    def records(self):
        return [{'kind':'sample','sequence':1,'game_clock':10.,'utc':'2026-12-06T00:00:00','telegraph':4,'rudder_command':2},
                {'kind':'input','sequence':1,'command_game_clock':10.1,'key':'q'},
                {'kind':'sample','sequence':2,'game_clock':10.5,'telegraph':4,'rudder_command':1}]

    def test_rudder_changes_when_pressed_not_next_observation(self):
        segments,events=receipt_programs(self.records())
        self.assertEqual([c for c,_ in segments[0]],[Controls(4,2),Controls(4,1)])
        self.assertAlmostEqual(segments[0][0][1],.1);self.assertAlmostEqual(segments[0][1][1],.4)
        self.assertFalse(events[0]['estimated'])

    def test_unexplained_control_changes_are_rejected(self):
        records=self.records();records[-1]['rudder_command']=-1
        with self.assertRaises(ValueError):receipt_programs(records)

    def test_outside_interval_timestamp_is_rejected(self):
        records=self.records();records[1]['command_game_clock']=11.
        with self.assertRaises(ValueError):receipt_programs(records)
