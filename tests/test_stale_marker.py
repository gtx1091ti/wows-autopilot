from dataclasses import replace
from math import sin,cos,radians
import unittest
from wows_autopilot.motion_observer import align_repeated_marker
from wows_autopilot.control_rollout import MotionState


class StaleMarkerTests(unittest.TestCase):
    def test_model_step_requires_same_marker_and_independent_progress(self):
        from wows_autopilot.motion_observer import marker_turn_step,MotionSample
        from wows_autopilot.control_rollout import Controls
        from unittest.mock import Mock
        model=Mock()
        first=MotionSample('s',1,10,3.,self.state,Controls(4,1))
        second=replace(first,sequence=11,game_clock=3.5,state=replace(self.state,north=.025))
        model.advance.return_value=replace(self.state,heading_deg=.25)
        def check(sample,marker=(1,2)):
            return marker_turn_step((first,(1,2),359),(sample,marker,359),model)
        self.assertAlmostEqual(check(second),1.25)
        self.assertIsNone(check(second,(1,3)))
        for change in (dict(sequence=12),dict(session='b'),dict(game_clock=4.1),
                       dict(state=self.state),dict(state=replace(second.state,obstructed=True))):
            self.assertIsNone(check(replace(second,**change)))
        model.advance.assert_called_once_with(first.state,first.controls,.5)

    def setUp(self):
        self.state=MotionState(0,0,359,20,.6,1)
        self.samples=[]
        x=n=0
        for i in range(5):
            if i:
                angle=radians(357+(i-.5))
                x+=.025*sin(angle)
                n+=.025*cos(angle)
            self.samples.append((i*.5,(x,n),(.5,.5),359,20,0.))

    def test_crosses_north_and_retains_engine_and_hull_state(self):
        actual=align_repeated_marker(self.samples,self.state)
        self.assertAlmostEqual(actual.heading_deg%360,0)
        self.assertAlmostEqual(actual.yaw_rate_deg_s,1.5)
        self.assertEqual(replace(actual,heading_deg=359,yaw_rate_deg_s=1),self.state)

    def test_fresh_orientation_gap_obstruction_and_reverse_are_untouched(self):
        latest=self.samples[-1]
        for patch in ({2:(.5,.51)},{3:358},{0:4.0},{1:self.samples[-2][1]},{1:(.5,.1)}):
            samples=list(self.samples)
            samples[-1]=tuple(patch.get(i,v) for i,v in enumerate(latest))
            self.assertIs(align_repeated_marker(samples,self.state),self.state)
        for state in (replace(self.state,obstructed=True),replace(self.state,speed_knots=-5)):
            self.assertIs(align_repeated_marker(self.samples,state),state)

