from dataclasses import replace
import json
from pathlib import Path
import unittest

from wows_autopilot.control_rollout import MotionState, Controls
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.terminal_clearance import validate_terminal_terrain

ROOT=Path(__file__).resolve().parents[1]

class TerminalClearanceTests(unittest.TestCase):
    def setUp(self):
        self.model=load_shared_motion(ROOT)[0]
        self.arena={'widthKm':42.,'heightKm':42.,'obstacles':[]}
        self.goal={'x':0.,'n':0.}
        self.from_point={'x':0.,'n':-1.}
        self.state=MotionState(21,20.4,0,15,.3,0,0)
    def check(self):
        return validate_terminal_terrain(self.model,self.state,Controls(3,2),self.arena,self.goal,self.from_point,1,12)
    def test_extension_detects_obstacle_beyond_stop(self):
        self.arena['obstacles']=[dict(x=0.,n=.65,radiusKm=.1)]
        result=self.check()
        self.assertFalse(result['allowed'])
        self.assertEqual(result['reason'],'terminal_extension_blocked')
        self.assertAlmostEqual(result['extension_gap_km'],.475)
    def test_checks_two_alternate_platforms_for_latched_full_helm(self):
        result=self.check()
        self.assertTrue(result['allowed'])
        self.assertEqual({r['platform_reference'] for r in result['branches']},{None,0,50})
        self.assertEqual({r['delay'] for r in result['branches']},{.5,1.,2.})
        self.assertTrue(all(r['stopped'] for r in result['branches']))
