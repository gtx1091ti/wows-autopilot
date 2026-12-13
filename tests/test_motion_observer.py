import unittest
from types import SimpleNamespace as N
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,step
from wows_autopilot.propulsion import PropulsionParameters

class MotionObserverTests(unittest.TestCase):
    def test_terminal_input_hold_keeps_sampling_and_can_resume_in_same_frame(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        runtime=N(controller=N(motion=self.observer),_motion_sample=None)
        for seq,clock in enumerate((0,.506,.508+0.5,1.51,2.013),550):
            w=self.world(clock,gear=0 if seq==550 else 4)
            w.sequence=seq;w.ships[0].alive=True;w.ships[0].hp=1000
            CombatRuntime.observe_own_motion(runtime,w)
        sample=runtime._motion_sample
        CombatRuntime.observe_own_motion(runtime,w)
        self.assertIs(runtime._motion_sample,sample)
        self.assertEqual(sample.sequence,554)
        self.assertGreater(sample.state.engine_power,0)

    def setUp(self):
        self.params=MotionParameters(propulsion=PropulsionParameters(34,13.4,1.8,.45,12,6,2.5,2.5,6,6))
        self.observer=MotionObserver(self.params,48,48)

    def world(self,clock,gear=0,speed=0,session='a'):
        ship=N(own=True,map_xy=(.5,.2),metric_xz_km=(0,0),heading_degrees=180)
        return N(source_session=session,battle_serial=0,map_name='North',ships=(ship,),
                 telegraph=gear,rudder_command=0,rudder_radians=0,speed_knots=speed,game_clock=clock)

    def test_engine_power_persists_between_fresh_observations(self):
        self.observer.update(self.world(0))
        self.observer.update(self.world(.5,1))
        first,_=self.observer.update(self.world(1,1))
        second,_=self.observer.update(self.world(1.5,1))
        self.assertGreater(first.engine_power,0)
        self.assertGreater(second.engine_power,first.engine_power)
    def test_authorized_reconnect_starts_from_observed_forward_speed(self):
        observer=MotionObserver(self.params,48,48,allow_moving_start=True)
        state,control=observer.update(self.world(100.,4,31.))
        self.assertEqual(state.speed_knots,31.)
        self.assertEqual(control.telegraph,4)
        self.assertEqual(observer.previous[1].speed_knots,31.)

    def test_missing_interval_reanchors_to_measured_speed_without_integrating_stale_controls(self):
        self.observer.update(self.world(0))
        self.observer.update(self.world(.5,4))
        state,controls=self.observer.update(self.world(5,2,13.75))
        self.assertEqual((state.speed_knots,state.yaw_rate_deg_s,controls.telegraph),(13.75,0.,2))
        self.assertEqual(len(self.observer.history),1)

    def test_new_session_cannot_reuse_engine_history_while_moving(self):
        self.observer.update(self.world(0))
        with self.assertRaises(ValueError):self.observer.update(self.world(.5,1,8,'b'))

    def test_formula_step_rejects_missing_hidden_state(self):
        with self.assertRaises(ValueError):step(MotionState(0,0,0,10,0,0),Controls(4,0),self.params,.25)

    def test_small_speed_measurement_noise_does_not_reverse_full_ahead_power(self):
        self.observer.update(self.world(0))
        north=0
        for i in range(1,241):
            world=self.world(i*.5,4,34)
            north+=(34.2 if i%2 else 33.9)*self.params.km_per_second_per_knot*.5
            world.ships[0].metric_xz_km=(0,north)
            world.ships[0].heading_degrees=0
            state,_=self.observer.update(world)
        self.assertGreater(state.engine_power,self.params.propulsion.power_forward*.95)
