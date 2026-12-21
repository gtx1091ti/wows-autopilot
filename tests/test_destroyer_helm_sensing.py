"""Causal observation checks and bounded helm-only training controls."""
from collections import deque
import json
from pathlib import Path
from dataclasses import replace
from math import radians
import unittest

import numpy as np

from experiments.destroyers.helm_archive import TICK, packets, reconstruct
from experiments.destroyers.helm_open_loop import native_grid
from experiments.destroyers.helm_response import HelmResponse
from experiments.destroyers.helm_render_review import shot_sample
from experiments.destroyers.training_input import TrainingSession
from experiments.destroyers.helm_tracker import Frame, Tracker, derivative, rack_heading
from experiments.destroyers.helm_training import Axes, demand, VALIDATION
from experiments.destroyers.motion import Change, KNOT, XY, centre, origin, release_course
from experiments.destroyers.observations import Observation
from experiments.destroyers.scenarios import KLEBER, MARCEAU, KIT, platform
from wows_autopilot.control_rollout import Controls


class ReceiptOrder(unittest.TestCase):
    def test_independent_axes_no_duplicate(self):
        a=Axes()
        self.assertEqual(a.next(0.,Controls(0,0),Controls(4,-2)),('w','q'))
        a.sent(0.,'w')
        a.sent(0.,'q')
        self.assertEqual(a.next(.23,Controls(1,0),Controls(4,-2)),('w',))
        a.sent(.23,'w')
        self.assertEqual(a.next(.24,Controls(1,-1),Controls(4,-2)),('q',))
        self.assertEqual(a.next(.30,Controls(2,-1),Controls(4,0)),('e',))
        with self.assertRaises(RuntimeError):
            a.next(.50,Controls(3,-1),Controls(4,0))

    def test_no_unconfirmed_or_unknown_actions(self):
        a=Axes()
        a.sent(0.,'e')
        with self.assertRaises(RuntimeError):
            a.sent(.1,'e')
        self.assertEqual(a.next(.4,Controls(0,0),Controls(0,2)),())
        with self.assertRaises(RuntimeError):
            a.next(1.1,Controls(0,0),Controls(0,2))
        with self.assertRaises(ValueError):
            a.sent(1.,'3')
        with self.assertRaises(ValueError):
            demand(-.1)

    def test_unused_validation_orders_and_stop(self):
        self.assertEqual(demand(31.,VALIDATION),Controls(4,1))
        self.assertEqual(demand(33.79,VALIDATION),Controls(4,1))
        self.assertEqual(demand(33.8,VALIDATION),Controls(4,0))
        a=Axes()
        for step in range(900):
            t=step/10
            for key in a.next(t,Controls(*a.expected),demand(t,VALIDATION)):
                a.sent(t,key)
        self.assertEqual(a.expected,[0,0])
        self.assertEqual(a.counts,[8,10])
        self.assertEqual(a.pending,{})

    def test_calibration_coverage_and_budgets(self):
        a=Axes()
        for step in range(1900):
            t=step/10
            for key in a.next(t,Controls(*a.expected),demand(t)):
                a.sent(t,key)
        self.assertEqual(a.expected,[0,0])
        self.assertEqual(a.counts,[12,38])
        self.assertEqual(a.pending,{})
        a.counts[1]=40
        with self.assertRaises(RuntimeError):
            a.next(191.,Controls(0,0),Controls(0,-1))


class CausalHistory(unittest.TestCase):
    def test_rudder_is_effective_at_receipt_no_future_nearest(self):
        pose=np.array([(i*TICK,0.,i*.01,0.) for i in range(8)])
        orders=np.array([[TICK, radians(30.)],[2*TICK+1.e-5,-radians(30.)]])
        tape=list(packets(pose,orders,.42,radians(30.)))
        self.assertEqual([q.order for q in tape[:4]],[0,2,2,-2])
        self.assertAlmostEqual(tape[2].helm,2*TICK*.42)
        self.assertEqual(tape[:3],list(packets(pose[:3],orders[:1],.42,radians(30.))))
        with self.assertRaises(ValueError):
            list(packets(pose,orders*.3,.42,radians(30.)))

    def test_missing_movement_steps_are_not_scored(self):
        pose=np.array([(i*TICK,0.,i*54*KNOT*TICK,0.) for i in (0,1,2,4,5,6)])
        self.assertEqual(list(native_grid(pose)),[0,1,2,4,5,6])
        track=list(packets(pose,(),.42,radians(30.)))
        self.assertIsNone(track[3].interval)
        pose[3,0]=3*TICK
        with self.assertRaises(ValueError):
            native_grid(pose)

    def test_attribution_requires_the_same_equipped_boat_and_evidence(self):
        ship,base,state=platform(KLEBER,KIT,True,True,True)
        concealed=platform(KLEBER,KIT,True,False,True)[1]
        pose=np.array([(i*TICK,0.,i*58*KNOT*TICK,0.) for i in range(4)])
        history=list(packets(pose,(),.42,radians(30.)))
        obs=Observation(history[-1].time,state,Controls(4,0),True,55.,base,base,ship,'equipment')
        self.assertIs(reconstruct(obs,history).model.base,base)
        guess=reconstruct(obs,history,concealed)
        self.assertIs(guess.model.base,concealed)
        self.assertEqual(guess.speed_source,'consistent_with_skill')
        self.assertGreater(guess.predictions().at(1.).speed_knots,58.)
        self.assertIsNone(reconstruct(obs,history[:2],concealed))
        with self.assertRaises(ValueError):
            reconstruct(obs,history,platform(MARCEAU,KIT,True,False,True)[1])
        with self.assertRaises(ValueError):
            reconstruct(obs,history+[history[-1]],concealed)

    def test_over_cap_coasting_is_not_concealment(self):
        ship,base,state=platform(KLEBER,KIT,True,True,True)
        concealed=platform(KLEBER,KIT,True,False,True)[1]
        position=np.r_[0,np.cumsum(np.array([58.,57.8,57.6])*KNOT*TICK)]
        pose=np.array([(i*TICK,0.,z,0.) for i,z in enumerate(position)])
        track=list(packets(pose,(),.42,radians(30.)))
        obs=Observation(track[-1].time,state,Controls(4,0),True,55.,base,base,ship,'equipment')
        guess=reconstruct(obs,track,concealed)
        self.assertIs(guess.model.base,base)
        self.assertGreater(guess.predictions().at(.3).engine_power,0.)


class DeckFrame(unittest.TestCase):
    def setUp(self):
        self.ship,self.base,self.own=platform(MARCEAU,KIT)
        self.model=HelmResponse(self.base)

    def test_orientation_wrap_and_invalid_geometry(self):
        p=replace(self.own,x=1.2,north=-2.4,heading_deg=359.45)
        mounts=self.ship.tubes.mounts
        points=[origin(p,m.offset) for m in reversed(mounts)]
        self.assertAlmostEqual(rack_heading(mounts,points,centre(p),.5),p.heading_deg)
        self.assertIsNone(rack_heading(mounts,points[:3],centre(p),.5))
        self.assertIsNone(rack_heading(mounts,points,centre(p),80.))
        self.assertIsNone(rack_heading(mounts,[points[0]]*4,centre(p),.5))
        points[0]+=XY(.018,.020)
        self.assertIsNone(rack_heading(mounts,points,centre(p),.5))

    def test_velocity_end_fit_on_irregular_reads(self):
        rows=deque()
        for i in range(32):
            t=i/60
            if i%6:
                rows.append(Frame(t,XY(.01*t*t,.11*t),(359.+3*t+.5*t*t)%360,Controls(4,0),0.))
        speed,w,d=derivative(rows)
        self.assertAlmostEqual(w,3+rows[-1].time,places=7)
        self.assertAlmostEqual(speed,XY(.02*rows[-1].time,.11).norm()/KNOT,places=7)

    def test_receipt_is_pending_only_for_the_render_forecast(self):
        track=Tracker()
        for i in range(61):
            pending=track.push(Frame(i/60,XY(0.,.11*i/60),0.,Controls(4,int(i>=55)),0.),self.model)
        self.assertEqual(pending.effective,Controls(4,0))
        self.assertEqual(len(pending.pending),1)
        self.assertEqual(pending.pending[0].rudder,1)
        self.assertAlmostEqual(pending.pending[0].at,.36-5/60)
        pred=pending.course(.9,[Change(.2,rudder=-1)])
        self.assertEqual(pred.at(.25).rudder_fraction,0.)
        self.assertGreater(pred.at(.55).rudder_fraction,0.)
        self.assertLess(pred.at(.9).rudder_fraction,0.)
        self.assertIsNone(track.push(Frame(2.,XY(0.,.3),0.,Controls(4,0),0.),self.model))
        self.assertAlmostEqual(pending.course(.4).at(.3).x,pred.at(.3).x)
        self.assertEqual(track.phase.calibrations,0)

    def test_current_helm_retained_while_hull_uses_its_own_time(self):
        row=json.loads((Path(__file__).parent/'fixtures/dd-marceau-ocean.json').read_bytes())
        session=TrainingSession(dict(own=MARCEAU,other=4284429648,run='lab',session='lab'))
        tracker=Tracker()
        for i in range(60):
            row=dict(row,time=30.+i/60,seq=i+1)
            s=session.read(row)
            projected=tracker.read(s)
        self.assertIsNotNone(projected)
        past=replace(projected,initial=replace(projected.initial,rudder_fraction=-.144))
        shadow=shot_sample(s,past)
        self.assertEqual(shadow.self_state.rudder_fraction,s.self_state.rudder_fraction)
        self.assertIsNone(s.helm_forecast)
        shadow=replace(shadow,control=Controls(4,0))
        route=release_course(shadow,0,.4)
        self.assertEqual(route.at(0.).rudder_fraction,-.144)
        stale=dict(s.row,time=s.row['time']+.01)
        with self.assertRaises(ValueError):
            release_course(replace(shadow,row=stale),0,.4)
        with self.assertRaises(ValueError):
            shot_sample(replace(s,row=stale),past)

    def test_model_fits_prior_turn_without_future_telemetry(self):
        track=Tracker()
        actual=self.own
        responses=[]
        for i in range(9*60):
            rudder=int((i//60)%3==1)
            actual=self.model.advance(actual,Controls(4,rudder),1/60)
            responses.append(actual)
            pose=responses[max(0,i-17)]
            f=track.push(Frame(i/60,centre(pose),pose.heading_deg,Controls(4,rudder),
                               actual.rudder_fraction),self.model)
        self.assertGreater(track.phase.calibrations,5)
        self.assertLess(abs(f.phase_s-17/60),.065)
