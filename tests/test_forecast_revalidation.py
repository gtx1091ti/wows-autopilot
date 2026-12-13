import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from math import pi, sin, cos
from wows_autopilot.main_fire_control import TargetPrediction, WORLD_FRAME
from wows_autopilot.path_intercept import TargetPath
from wows_autopilot.forecast_revalidation import revalidate_forecast


class ForecastRevalidationTests(unittest.TestCase):
    def setUp(self):
        self.prediction=TargetPrediction('s/1',10,2,100.,WORLD_FRAME,'synthetic','full',
            TargetPath([(0.,0.,10.),(10.,0.,10.5)]),
            TargetPath([(0.,0.,10.1),(10.,0.,10.6)]),.3,'coarse:7001:bow',
            TargetPath([(0.,0.,0.),(10.,0.,0.)]),TargetPath([(0.,20.,1.),(10.,20.,1.)]))
        self.result={'inference':dict(context='s/1',target_id=2,ship_parameter_id=7001,source_frame=10,
            observed_at=100.,speed_source='synthetic'),
            'forecast':dict(state='all_candidates_projected',predictions=(self.prediction,))}
        self.world=NS(source_session='s',battle_serial=1,sequence=12,game_clock=101.,
            ships=(NS(entity_id=2,alive=True,parameter_id=7001,metric_xz_km=(0.,10.05)),))
        self.rows=[dict(sequence=11,game_clock=100.5,speed_knots=20.,heading_radians=0.,position_km=(0.,10.025)),
                   dict(sequence=12,game_clock=101.,speed_knots=20.,heading_radians=0.,position_km=(0.,10.05))]

    def test_revalidation_preserves_future_displacement_and_changes_epoch_explicitly(self):
        result=revalidate_forecast(self.world,self.result,self.rows,speed_source='synthetic')
        self.assertEqual(result['state'],'revalidated_current_forecasts')
        prediction=result['predictions'][0]
        self.assertEqual(prediction.source_frame,12)
        self.assertEqual(prediction.observed_at,101.)
        self.assertEqual(result['inference_source_frame'],10)
        self.assertAlmostEqual(prediction.path.at(5)[1],10.3)
        self.assertAlmostEqual(prediction.impact_path.at(5)[1],10.4)
        self.assertEqual(prediction.speed_path.at(5),(20.,1.))

    def test_small_pose_correction_rotates_both_motion_and_body_part(self):
        angle=.02
        self.rows[-1]['heading_radians']=angle
        projected=revalidate_forecast(self.world,self.result,self.rows,speed_source='synthetic')['predictions'][0]
        self.assertAlmostEqual(projected.path.at(5)[0],sin(angle)*.25)
        self.assertAlmostEqual(projected.impact_path.at(5)[0],sin(angle)*.35)
        self.assertAlmostEqual(projected.heading_path.at(5)[0],angle)

    def test_recent_braking_rejects_the_old_full_power_forecast(self):
        self.rows[-1]['speed_knots']=15.
        result=revalidate_forecast(self.world,self.result,self.rows,speed_source='synthetic')
        self.assertEqual(result['state'],'new_motion_rejects_all_forecasts')
        self.assertEqual(result['predictions'],())

    def test_mismatch_staleness_and_missing_interval_do_not_relabel_old_results(self):
        self.world.sequence=15;self.world.game_clock=103.
        self.assertEqual(revalidate_forecast(self.world,self.result,self.rows,speed_source='synthetic')['state'],'forecast_expired')
        self.world.sequence=12;self.world.game_clock=101.
        with self.assertRaisesRegex(ValueError,'current world'):
            revalidate_forecast(self.world,self.result,self.rows[:1],speed_source='synthetic')
        with self.assertRaisesRegex(ValueError,'aligned'):
            revalidate_forecast(self.world,self.result,self.rows,speed_source='hud_display')
        self.world.sequence=13;self.world.game_clock=101.5
        row=dict(self.rows[-1],sequence=13,game_clock=101.5)
        self.assertEqual(revalidate_forecast(self.world,self.result,[row],speed_source='synthetic')['state'],'validation_observation_gap')

    def test_one_rejected_branch_does_not_discard_other_consistent_branches(self):
        fast=replace(self.prediction,model_id='fast',speed_path=TargetPath([(0,30,1),(10,30,1)]))
        self.result['forecast']['predictions']=(fast,self.prediction)
        result=revalidate_forecast(self.world,self.result,self.rows,speed_source='synthetic')
        self.assertEqual(result['original_candidate_count'],2)
        self.assertEqual([p.model_id for p in result['predictions']],['full'])


if __name__=='__main__':unittest.main()
