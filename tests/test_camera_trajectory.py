import unittest
from math import hypot
from wows_autopilot.camera_trajectory import CameraTrajectory

class CameraTrajectoryTests(unittest.TestCase):
    def test_response_mismatch_returns_to_planning_without_unbounded_calibration(self):
        trajectory=CameraTrajectory();position=[329.,-160.];pending=[];generation=0;actual=(1.2628,.38)
        for n in range(1801):
            now=n/120
            if n%60==0:pending.append((now+.1,now,tuple(position),n))
            while pending and pending[0][0]<=now+1e-8:
                _,captured,error,seq=pending.pop(0)
                if trajectory.correction_exhausted(now) and hypot(*error)>4:
                    generation+=1;self.assertLessEqual(generation,2);trajectory.halt()
                trajectory.observe(('target',generation),seq,error,captured,now)
                self.assertTrue(all(abs(v)<=60 for v in trajectory.offset_target))
            delta=trajectory.step(now)
            if delta:
                trajectory.committed(delta,now)
                for i in (0,1):position[i]-=delta[i]*actual[i]
        self.assertGreater(generation,0)
        self.assertLess(hypot(*position),4)

    def test_low_frequency_delayed_observations_do_not_gate_continuous_movement(self):
        trajectory=CameraTrajectory();position=[1724.,120.];pending=[];sent_times=[];start_stamp=None
        for n in range(361):
            now=n/120
            if n%60==0:pending.append((now+.1,now,tuple(position),n))
            while pending and pending[0][0]<=now+1e-8:
                _,captured,error,seq=pending.pop(0)
                report=trajectory.observe(('target','bow'),seq,error,captured,now)
                if start_stamp is None:start_stamp=report['started_at']
                self.assertEqual(trajectory.started,start_stamp)
            delta=trajectory.step(now)
            if delta:
                trajectory.committed(delta,now);sent_times.append(now)
                for i in (0,1):position[i]-=delta[i]*trajectory.scale[i]
        self.assertLess(hypot(*position),4)
        interior=[t for t in sent_times if .4<t<2]
        self.assertGreater(len(interior),60)
        self.assertLess(max(b-a for a,b in zip(interior,interior[1:])),.06)

    def test_large_observation_changes_are_bounded_and_do_not_restart_plan(self):
        trajectory=CameraTrajectory();trajectory.observe('a',1,(1000,0),0,0);started=trajectory.started
        for n in range(2,30):trajectory.observe('a',n,(5000,0),n*.01,n*.01)
        self.assertEqual(trajectory.started,started)
        self.assertLessEqual(abs(trajectory.offset_target[0]),trajectory.total_limit)
        self.assertEqual(trajectory.sent,[0,0])

    def test_target_change_and_stale_observation_do_not_execute_old_plan(self):
        trajectory=CameraTrajectory();trajectory.observe('a',1,(1000,0),0,0)
        self.assertIsNotNone(trajectory.step(.1))
        trajectory.observe('b',2,(0,0),.2,.2)
        self.assertIsNone(trajectory.step(.3));trajectory.halt()
        self.assertIsNone(trajectory.step(.4))
        trajectory.observe('c',3,(1000,0),1,1)
        self.assertIsNone(trajectory.step(2))


class WideAcquisitionFinishTests(unittest.TestCase):
    def test_planned_wide_turn_finishes_without_fresh_projection(self):
        # Live battle 14: a 1230-count wide turn was cut every 0.85 s and took 14 s.
        from wows_autopilot.camera_trajectory import CameraTrajectory
        t=CameraTrajectory(pixels_per_count=(1.,1.))
        t.observe('k',1,(1230.,0.),0.,0.,calibrate=False,finish_planned=True)
        sent=0;now=0.
        while now<3:
            now+=.01;d=t.step(now)
            if d:t.committed(d,now);sent+=d[0]
        self.assertEqual(sent,1230)

    def test_unplanned_trajectory_still_stops_on_stale_observation(self):
        from wows_autopilot.camera_trajectory import CameraTrajectory
        t=CameraTrajectory(pixels_per_count=(1.,1.))
        t.observe('k',1,(1230.,0.),0.,0.,calibrate=False)
        sent=0;now=0.
        while now<3:
            now+=.01;d=t.step(now)
            if d:t.committed(d,now);sent+=d[0]
        self.assertLess(sent,1230)
