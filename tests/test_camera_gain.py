import unittest
from wows_autopilot.camera_gain import gain_after_stroke


class CameraGainTests(unittest.TestCase):
    def test_repeated_complete_strokes_converge_under_a_faster_vertical_response(self):
        scale=(1.2628,.523);error=(100.,180.);actual=(1.2628,.76)
        for _ in range(4):
            sent=tuple(round(error[i]/scale[i]) for i in (0,1))
            after=tuple(error[i]-actual[i]*sent[i] for i in (0,1))
            scale,_=gain_after_stroke(scale,error,after,sent);error=after
        self.assertLess(abs(error[0]),2)
        self.assertLess(abs(error[1]),2)

    def test_small_and_wrong_sign_observations_do_not_change_gain(self):
        scale,observed=gain_after_stroke((1.,.5),(1.,20.),(0.,40.),(1,20))
        self.assertEqual(scale,(1.,.5))
        self.assertEqual(observed,(None,-1.))


if __name__=='__main__':unittest.main()
