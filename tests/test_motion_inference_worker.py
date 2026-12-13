import os,time,unittest
from types import SimpleNamespace as NS
from wows_autopilot.motion_inference_worker import MotionInferenceWorker
from wows_autopilot.enemy_motion_inference import MotionProfileHypothesis
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.coarse_aim_points import ShipDimensions


def job():
    propulsion=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
    profile=MotionProfileHypothesis('synthetic',7001,MotionParameters(propulsion=propulsion),'synthetic')
    world=NS(source_session='s',battle_serial=1,sequence=4,game_clock=2.,native_unit_km=.03,
        ships=(NS(entity_id=1,own=True,alive=True,team_id=0),
               NS(entity_id=2,own=False,alive=True,team_id=1,parameter_id=7001,metric_xz_km=(0.,10.))))
    observations=[dict(sequence=n,game_clock=n*.5,position_km=(0.,10.),speed_knots=0.,heading_radians=0.) for n in range(5)]
    return dict(job_id=1,world=world,dimensions=ShipDimensions(263,8,parameter_id=7001),aim_part='upper_belt',horizon_s=8,
        inference=dict(observations=observations,profiles=(profile,),context='s/1',target_id=2,ship_parameter_id=7001,
            initial_turn_rate_rad_s=0.,speed_source='synthetic',include_transitions=False))


class MotionInferenceWorkerTests(unittest.TestCase):
    def wait(self,worker):
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            result=worker.poll()
            if result is not None:return result
            time.sleep(.004)
        self.fail('worker did not finish')

    def test_real_process_has_no_backlog_and_freezes_mutable_input(self):
        with MotionInferenceWorker() as worker:
            ready=self.wait(worker)
            self.assertNotEqual(ready['worker_pid'],os.getpid())
            request=job()
            self.assertTrue(worker.offer(request))
            self.assertFalse(worker.offer(dict(request,job_id=2)))
            request['inference']['context']='mutated'
            result=self.wait(worker)
            self.assertEqual(result['job_id'],1)
            self.assertEqual(result['inference']['context'],'s/1')
            self.assertEqual(result['worker_pid'],ready['worker_pid'])
            self.assertFalse(result['weapon_release_authorized'])
            self.assertIsNone(worker.poll())
            with self.assertRaisesRegex(ValueError,'increase'):
                worker.offer(job())
        self.assertTrue(worker.closed)


if __name__=='__main__':unittest.main()
