import unittest
from wows_autopilot.projection_pair import compare_projection_pair

class ProjectionPairTests(unittest.TestCase):
    def projection(self,x=960):
        return {'points':[{'name':'bow','screen':{'position':{'x':960,'y':540},'behindCamera':False}},
            {'name':'predicted_hit','screen':{'position':{'x':x,'y':540},'behindCamera':False}}]}

    def test_depth_difference_does_not_imply_different_screen_ray(self):
        hit={'x':0,'y':1,'z':400}
        result=compare_projection_pair(self.projection(), 'bow',hit,hit)
        self.assertTrue(result['same_screen_ray_within_tolerance'])
        self.assertFalse(result['physical_impact_or_target_surface_verified'])

    def test_lateral_offset_and_changed_point_do_not_get_accepted(self):
        hit={'x':0,'y':1,'z':400}
        result=compare_projection_pair(self.projection(980),'bow',hit,hit)
        self.assertFalse(result['same_screen_ray_within_tolerance'])
        result=compare_projection_pair(self.projection(),'bow',hit,dict(hit,y=1.2))
        self.assertEqual(result['state'],'hoop_changed_during_projection')
        self.assertFalse(result['same_screen_ray_within_tolerance'])
