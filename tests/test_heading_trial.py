import unittest
from types import SimpleNamespace

from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.heading_trial import HeadingTrial


class HeadingTrialObservationTests(unittest.TestCase):
    def observation(self,t,*,jitter=0.,native_shift=0.):
        scale=.0026854;north=10+10*scale*t
        world=SimpleNamespace(map_width_km=36.,map_height_km=36.,game_clock=t,
                              telegraph=1,rudder_command=0,rudder_radians=0.,speed_knots=10.)
        own=SimpleNamespace(map_xy=((10+jitter)/36,1-(north+jitter)/36),
                            native_xz=((10+native_shift)/.03,north/.03),heading_degrees=0.)
        return world,own

    def test_minimap_render_jitter_does_not_become_physical_speed(self):
        trial=HeadingTrial(MotionParameters(km_per_second_per_knot=.0026854),{})
        trial.observe(*self.observation(0))
        for i in range(1,15):
            state,_=trial.observe(*self.observation(i*.5,jitter=.01*(-1)**i))
            self.assertAlmostEqual(state.speed_knots,10.,places=7)
            self.assertAlmostEqual(state.north,10+10*.0026854*i*.5,places=7)

    def test_native_discontinuity_and_stale_clock_are_rejected(self):
        for bad in (self.observation(0),self.observation(2),self.observation(.5,native_shift=.2)):
            trial=HeadingTrial(MotionParameters(),{});trial.observe(*self.observation(0))
            with self.assertRaises(ValueError):trial.observe(*bad)

    def test_missing_native_position_is_not_silently_replaced_by_minimap(self):
        world,own=self.observation(0);own.native_xz=None
        with self.assertRaises(ValueError):HeadingTrial(MotionParameters(),{}).observe(world,own)

    def test_large_low_speed_heading_gets_physical_time_budget(self):
        trial=HeadingTrial(MotionParameters(),{})
        trial.begin_capture(0,180,0,1,0);slow=trial.capture_timeout
        trial.begin_capture(0,180,0,4,0);fast=trial.capture_timeout
        self.assertGreater(slow,180);self.assertGreater(slow,fast);self.assertLessEqual(slow,360)

    def test_opposite_target_during_turn_keeps_state_and_finishes_new_goal(self):
        p=MotionParameters(rudder_rate_per_second=.124,yaw_tau=.86)
        trial=HeadingTrial(p,{},cases=((4,90.),),interruptions={0:(8.,-30.)})
        plant=HeadingCaptureController(p);state=MotionState(10.,20.,0.,0.,0.,0.,0.)
        applied=Controls(0,0);events=[]
        for tick in range(500):
            now=tick*.5
            world=SimpleNamespace(map_width_km=36.,map_height_km=36.,game_clock=now,
                                  telegraph=applied.telegraph,rudder_command=applied.rudder,
                                  rudder_radians=state.rudder_fraction*3.141592653589793/6,speed_knots=state.speed_knots)
            own=SimpleNamespace(map_xy=(state.x/36,1-state.north/36),native_xz=(state.x/.03,state.north/.03),heading_degrees=state.heading_deg)
            phase,desired,_=trial.update(world,own);events.extend(trial.events);trial.events.clear()
            if phase=='stop':break
            if applied.telegraph!=desired.telegraph:applied=Controls(applied.telegraph+(1 if desired.telegraph>applied.telegraph else -1),applied.rudder)
            elif applied.rudder!=desired.rudder:applied=Controls(applied.telegraph,applied.rudder+(1 if desired.rudder>applied.rudder else -1))
            for _ in range(5):state=plant.advance(state,applied,.1)
        else:self.fail('retarget failed to finish')
        replaced=[r for r in events if r['kind']=='heading_goal_superseded']
        self.assertEqual(len(replaced),1);self.assertGreater(replaced[0]['yaw_deg_s'],1.)
        self.assertEqual(len(trial.results),1);self.assertTrue(trial.results[0]['retargeted'])
        self.assertLess(abs(trial.results[0]['final_error_deg']),1.)
        self.assertGreater(trial.results[0]['wrong_way_excursion_deg'],0.)


if __name__=='__main__':unittest.main()
