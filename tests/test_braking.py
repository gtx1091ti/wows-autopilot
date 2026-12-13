from dataclasses import replace
import unittest
import json
from pathlib import Path
from math import hypot
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.motion_dynamics import ShipMotionModel
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.path_following import MetricRoute,RouteHelmController


class BrakingTests(unittest.TestCase):
    def test_recorded_brake_handoff_keeps_a_feasible_remaining_program(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/shards_brake_handoff.json').read_text())
        p=MotionParameters(**fixture['parameters']);model=ShipMotionModel(p,fixture['kinematics'])
        pk=dict(fixture['kinematics']);pk['turning_radius_km']*=fixture['plant_radius_factor'];pk['turn_drag_loss']*=fixture['plant_drag_factor']
        plant=ShipMotionModel(p,pk);state=MotionState(**fixture['initial']);current=Controls(**fixture['current'])
        planner=RouteHelmController(MetricRoute([(state.x,state.north),fixture['goal']]),model,gear=3,
            endpoint_tolerance_km=fixture['allowance_km'],stopping_error_bound=lambda s,g:fixture['reserve_km'] if g==0 else None)
        for tick in range(180):
            decision=planner.decide(state,current,now=tick*.5)
            self.assertFalse(decision.get('no_feasible_trajectory'),(tick,decision))
            if decision['complete']:
                self.assertTrue(decision['normal_precision_pass']);self.assertFalse(planner.recovery_used)
                return
            desired=decision['desired'];self.assertLessEqual(desired.telegraph,0)
            state=plant.advance(state,current,.12)
            if current.telegraph!=desired.telegraph:current=Controls(current.telegraph-1,current.rudder)
            elif current.rudder!=desired.rudder:current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1))
            for dt in (.1,.1,.1,.08):state=plant.advance(state,current,dt)
        self.fail('recorded normal-stop handoff did not finish')

    def setUp(self):
        self.p=MotionParameters(propulsion=PropulsionParameters(34.1,13.425,1.78,.433,12.4,8.2,2.5,2.5,6,6),rudder_rate_per_second=.124)
        self.k={'turn_drag_loss':.26,'turn_drag_exponent':.32,'turn_drag_tau_s':.4,'cruise_turn_compensation':1.,'braking_turn_drag_fraction':.09}
        self.model=ShipMotionModel(self.p,self.k)
        self.state=MotionState(0,0,0,17,0,0,.445,2,False,engine_cruising=True)

    def test_stop_point_depends_on_when_braking_starts(self):
        a=braking_trajectory(self.model,self.state,Controls(2,0))
        b=braking_trajectory(self.model,self.state,Controls(2,0),delay_s=.5)
        self.assertTrue(a['stopped']);self.assertTrue(b['stopped'])
        self.assertGreater(b['trace'][-1][1].north,a['trace'][-1][1].north+.01)

    def test_reverse_braking_releases_before_sustained_backing(self):
        r=braking_trajectory(self.model,self.state,Controls(2,0),brake_gear=-1)
        self.assertTrue(r['stopped']);self.assertTrue(r['reverse_released'])
        self.assertGreater(min(s.speed_knots for _,s in r['trace']),-.1)

    def test_closed_loop_stops_once_near_goal_with_small_plant_error(self):
        plant=ShipMotionModel(replace(self.p,propulsion=replace(self.p.propulsion,power_reverse=self.p.propulsion.power_reverse*.97)),self.k)
        planner=RouteHelmController(MetricRoute([(0,0),(0,2)]),self.model,gear=2)
        state=self.state;current=Controls(2,0);first_brake=None
        for tick in range(300):
            decision=planner.decide(state,current,now=tick*.5)
            self.assertFalse(decision.get('no_feasible_trajectory'))
            if decision['complete']:
                self.assertTrue(decision['normal_precision_pass']);self.assertFalse(planner.recovery_used)
                self.assertLess(hypot(state.x,state.north-2),.075);self.assertLess(first_brake,1.8)
                return
            desired=decision['desired']
            if desired.telegraph<=0 and first_brake is None:first_brake=state.north
            if first_brake is not None:self.assertLessEqual(desired.telegraph,0)
            if current.telegraph!=desired.telegraph:current=Controls(current.telegraph+(1 if desired.telegraph>current.telegraph else -1),current.rudder)
            elif current.rudder!=desired.rudder:current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1))
            for _ in range(5):state=plant.advance(state,current,.1)
        self.fail('normal braking did not complete')
