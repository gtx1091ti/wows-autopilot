"""Causal motion correction tests use game clocks and synthetic ship profiles only."""
from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from tools.audit_sampled_navigation import CompactMotion
from tools.audit_motion_axes import components, trajectories, summarize, adjustments, deployed
from wows_autopilot.control_rollout import MotionState, Controls


class Model:
    def __init__(self, max_speed=32., power=2., rate=0.):
        self.parameters=NS(km_per_second_per_knot=.003,
                           propulsion=NS(max_forward=max_speed,power_forward=power,boost_limit_forward=5.))
        self.rate=rate

    def advance(self,s,c,dt):
        return replace(s,speed_knots=s.speed_knots+self.rate*dt,north=s.north+s.speed_knots*.003*dt)


def sample(i,speed=14.,power=1.,gear=4):
    t=10.+i*.5
    s=MotionState(0.,0.,0.,speed,0.,0.,power,gear,n_points=5)
    packet=dict(clock='game_seconds',rows=[(t-k/60,0.,-k/60*speed*.1) for k in range(25,-1,-1)])
    return CompactMotion(t,i,s,Controls(gear,0),(0.,i*.5*speed*.003),packet,.03,speed,s,0.,None,0,None,[])


class TestResidual(unittest.TestCase):
    def test_power_bounded_for_different_ship_resources(self):
        for maximum,power in ((25.,1.),(36.,2.),(43.,3.)):
            m=Model(maximum,power)
            rows=[sample(1,13.,power*.75),sample(2,15.,power*.75)]
            self.assertAlmostEqual(adjustments(rows,m)[2],power*.25)
            self.assertAlmostEqual(deployed(rows[-1]).engine_power,power*.75)
            self.assertEqual(adjustments(rows,Model(maximum,power,rate=4.))[2],0.)

    def test_guard_context_and_unconfirmed_acceleration(self):
        a=sample(1,14.)
        b=sample(2,14.5)
        for idx,value in ((0,20.),(1,3),(5,None),(11,4),(13,['engine']),
                          (2,replace(b[2],speed_knots=13.))):
            r=list(b);r[idx]=value
            self.assertEqual(adjustments([a,CompactMotion(*r)],Model())[r[1]],0.)
        for attr in ('engine_downshift','engine_cruising','obstructed'):
            r=list(b);r[8]=replace(r[8],**{attr:True})
            self.assertEqual(adjustments([a,CompactMotion(*r)],Model())[2],0.)
        self.assertEqual(adjustments([a,sample(2,14.5,gear=3)],Model())[2],0.)

    def test_slowdown_after_upshift_is_causal_and_not_accumulated(self):
        m=Model()
        rows=[sample(1,16.,gear=3),sample(2,15.),sample(3,14.)]
        self.assertEqual(adjustments(rows,m)[3],0.)
        self.assertEqual(adjustments(rows[1:],m)[3],0.)
        self.assertEqual(adjustments(rows,Model(rate=-4.))[3],0.)
        self.assertEqual(adjustments([sample(1,14.),sample(2,15.)],Model(rate=3.))[2],0.)
        self.assertEqual(adjustments(rows+[sample(4,15.)],m)[3],adjustments(rows,m)[3])
        self.assertEqual(deployed(rows[2]).engine_power,1.)

    def test_recorded_delta_removed_once_when_replaying(self):
        row=list(sample(3,14.))
        row[8]=replace(row[8],engine_power=.9)
        row[9],row[10]=.1,.5
        self.assertAlmostEqual(deployed(CompactMotion(*row)).engine_power,1.5)
        self.assertAlmostEqual(adjustments([sample(2,13.),CompactMotion(*row)],Model())[3],.5)

    def test_observer_history_is_independent_of_residual(self):
        from pathlib import Path
        from unittest.mock import patch
        from wows_autopilot.motion_observer import MotionObserver
        from wows_autopilot.motion_runtime import load_shared_motion
        model,_=load_shared_motion(Path(__file__).resolve().parents[1],
                                   candidate_path='output/controlled-motion-candidate-v9.json')
        obs=MotionObserver(model.parameters,42,42,allow_moving_start=True,dynamics=model)
        control=MotionObserver(model.parameters,42,42,allow_moving_start=True,dynamics=model)
        for n in range(14):
            t=n*.5+1
            z=t*14.*model.parameters.km_per_second_per_knot
            ship=NS(own=True,map_xy=(.5,.5-z/42),metric_xz_km=(0,z),native_xz=(0,z/.03),heading_degrees=0.)
            world=NS(source_session='s',battle_serial=1,map_name='test',sequence=n,game_clock=t,
                     speed_knots=14.,telegraph=4,rudder_command=0,rudder_radians=0.,ships=(ship,),
                     native_unit_km=.03,native_position_samples=sample(n).packet['rows'])
            world.native_position_samples=tuple((stamp-9.,x,y) for stamp,x,y in world.native_position_samples)
            with patch.object(obs.power_residual.__class__,'observe',return_value=.2):
                actual=obs.sample(world)
            with patch.object(control.power_residual.__class__,'observe',return_value=0.):
                baseline=control.sample(world)
            self.assertEqual(obs.previous,control.previous)
            self.assertAlmostEqual(actual.state.engine_power-baseline.state.engine_power,.2)
            self.assertAlmostEqual(actual.residual_power_delta,.2)

    def test_command_windows_and_axis_frame(self):
        rows=[sample(i) for i in range(11)]
        s=rows[0][2]
        self.assertEqual(len(list(trajectories(rows,{},Model()))),1)
        self.assertFalse(list(trajectories(rows,{4:[(12.01,'w')]},Model())))
        rows[4]=rows[4]._replace(warning=4)
        report=summarize(list(trajectories(rows,{},Model())))
        self.assertEqual(report['flagged']['n'],1)
        self.assertNotIn('clear',report)
        e=components(replace(s,x=.105,north=.002,heading_deg=359.),s,(0.,0.),(.1,0.),1.)
        self.assertAlmostEqual(e[1],5.)
        self.assertAlmostEqual(e[2],-2.)
        self.assertAlmostEqual(e[3],-2.)
