import unittest
from tools.matched_helm_replay import match, recent_rate, course_delta
from types import SimpleNamespace


class MatchedHelmTests(unittest.TestCase):
    def test_pair_within_capture_without_replacement(self):
        row=dict(capture='x',h=5,gear=4,command=2,speed=20,rate=1,rudder=.5,repeated=True)
        mirrored=dict(row,command=-2,rate=-1,rudder=-.5,repeated=False)
        self.assertEqual(match([row,mirrored,dict(row,speed=21)]),[(row,mirrored)])
        for change in [dict(capture='y'),dict(speed=24),dict(rate=1),dict(rudder=-.2),dict(gear=2),dict(h=1)]:
            self.assertEqual(match([row,dict(mirrored,**change)]),[])

    def test_short_gap_and_north_crossing(self):
        history=[(.5*i,0,.01*i) for i in range(5)]
        s=SimpleNamespace(speed_knots=10,heading_deg=359,course_slip_deg=0)
        self.assertEqual(recent_rate(history),0)
        self.assertEqual(course_delta(history,0,s,2.1),1)
        self.assertIsNone(course_delta(history,0,s,1.9))
        self.assertIsNone(recent_rate(history[:-1]+[(3,0,.04)]))
