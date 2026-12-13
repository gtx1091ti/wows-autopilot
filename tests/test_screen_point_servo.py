import unittest
from wows_autopilot.screen_point_servo import ScreenPointServo,smooth_steps,acquisition_view_action

class ScreenPointServoTests(unittest.TestCase):
    def test_already_inside_next_fov_does_not_need_wide_fine_correction(self):
        kwargs={'wide_frustum_angle':1.2411384764057374,'binocular_frustum_angle':.13809747314571297}
        # Recorded pre-zoom offset: (-37, 26). It fits the narrower FOV.
        self.assertEqual(acquisition_view_action(False,False,(923,566),(1920,1080),**kwargs),'zoom_in')
        self.assertEqual(acquisition_view_action(False,False,(600,540),(1920,1080),**kwargs),'track_wide')
        self.assertEqual(acquisition_view_action(False,True,(923,566),(1920,1080),**kwargs),'turn_wide')

    def test_offscreen_switch_uses_wide_view_then_reacquires_in_binoculars(self):
        # A target can be outside the FOV while still in front of the camera.
        self.assertEqual(acquisition_view_action(True,False,(-764,540),(1920,1080)),'zoom_out')
        self.assertEqual(acquisition_view_action(False,False,(600,540),(1920,1080)),'track_wide')
        self.assertEqual(acquisition_view_action(False,False,(960,540),(1920,1080)),'zoom_in')
        self.assertEqual(acquisition_view_action(True,False,(990,540),(1920,1080)),'track_zoom')
        self.assertEqual(acquisition_view_action(True,False,(1200,530),(1920,1080),acquiring=False),'track_zoom')
        self.assertEqual(acquisition_view_action(False,True,None,(1920,1080)),'turn_wide')

    def test_closed_loop_captures_then_switches_without_reusing_stability(self):
        servo=ScreenPointServo();position=[1300.,300.]
        for sequence in range(150):
            r=servo.update(('ship1','bow'),sequence,position,(1920,1080))
            if r['delta']:
                for delta in smooth_steps(r['delta'],10):
                    position[0]-=delta[0]*1.5;position[1]-=delta[1]*1.5
            if r['state']=='settled':break
        self.assertEqual(r['state'],'settled')
        switched=servo.update(('ship2','stern'),sequence+1,(960,540),(1920,1080))
        self.assertEqual(switched['state'],'confirming')

    def test_smooth_segments_preserve_total_and_bound_each_step(self):
        for delta in ((20,-19),(-1,1),(0,17)):
            steps=smooth_steps(delta,10)
            self.assertEqual(tuple(sum(s[i] for s in steps) for i in (0,1)),delta)
            self.assertLessEqual(max(abs(v) for step in steps for v in step),2)
