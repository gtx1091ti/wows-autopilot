import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from wows_autopilot.final_motion_estimate import choose_final_estimate
from wows_autopilot.target_motion import MotionEstimate
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.path_intercept import TargetPath


class FinalMotionEstimateTests(unittest.TestCase):
    def setUp(self):
        self.world=NS(source_session='s',battle_serial=1,sequence=10,game_clock=100.,native_unit_km=.03,
            ships=(NS(entity_id=2,alive=True,parameter_id=7001),))
        self.motion=MotionEstimate(('s',1),2,10,100.,(0,10),(0,.05),(10,10),0,.03,4,9,'constant_acceleration',{})
        self.dims=ShipDimensions(263,8,parameter_id=7001)
        self.evidence=dict(source_frame=10,observed_at=100.,state='no_resolved_speed_change',acceleration_supported=False)

    def test_stable_speed_uses_curved_motion_and_future_body_orientation(self):
        result=choose_final_estimate(self.world,self.motion,self.dims,'bow',self.evidence)
        self.assertEqual(result['selection']['family'],'constant_turn')
        p=result['prediction'];self.assertEqual(p.impact_reference_id,'coarse:7001:bow')
        self.assertLess(p.path.at(6)[0],1.)
        self.assertAlmostEqual(p.heading_path.at(6)[0],.18)
        self.assertFalse(result['selection']['all_candidate_agreement_claimed'])

    def test_supported_acceleration_requires_current_consistent_physics(self):
        evidence=dict(self.evidence,state='speeding_up',acceleration_supported=True,longitudinal_acceleration_knots_s=.8)
        missing=choose_final_estimate(self.world,self.motion,self.dims,'upper_belt',evidence)
        self.assertEqual(missing['state'],'waiting_for_revalidated_physics')
        p=choose_final_estimate(self.world,self.motion,self.dims,'upper_belt',self.evidence)['prediction']
        decelerating=replace(p,speed_path=TargetPath([(0,20,1),(20,10,0)]))
        result=choose_final_estimate(self.world,self.motion,self.dims,'upper_belt',evidence,
            physical_predictions=(decelerating,),physical_selection={'policy':'test'})
        self.assertEqual(result['state'],'physics_disagrees_with_speed_change')
        accelerating=replace(p,speed_path=TargetPath([(0,20,1),(20,30,1)]))
        result=choose_final_estimate(self.world,self.motion,self.dims,'upper_belt',evidence,
            physical_predictions=(accelerating,),physical_selection={'policy':'test'})
        self.assertEqual(result['selection']['family'],'bounded_propulsion')


if __name__=='__main__':unittest.main()
