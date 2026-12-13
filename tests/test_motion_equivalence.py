import unittest
from dataclasses import replace
from wows_autopilot.motion_equivalence import group_equivalent_hypotheses
from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis,EnemySteeringHypothesis,rollout
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState


class MotionEquivalenceTests(unittest.TestCase):
    def setUp(self):
        p=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        steering=EnemySteeringHypothesis(MotionParameters(propulsion=p),.5,((0,1),),'source A',7001)
        self.h=EnemyPropulsionHypothesis('a','s/1',10,2,p,PropulsionState(20,1.78,4),4,0,.02,
            'parameters A','history A',7001,steering=steering)

    def test_different_histories_with_identical_future_state_merge_without_path_change(self):
        other=replace(self.h,name='b',parameters_source='parameters B',state_source='history B',gear_commands=((0,4),),
            steering=replace(self.h.steering,source='source B',parameters=replace(self.h.steering.parameters,propulsion=None)))
        grouped=group_equivalent_hypotheses((self.h,other))
        self.assertEqual(grouped['distinct_count'],1)
        self.assertEqual(grouped['members'],{'a':('a','b')})
        a,b=rollout((0,0),self.h,12),rollout((0,0),other,12)
        self.assertEqual(a['path'].points,b['path'].points)
        self.assertEqual(a['states'],b['states'])
        self.assertEqual(a['steering_states'],b['steering_states'])

    def test_future_commands_power_and_boost_expiry_remain_distinct(self):
        variants=[self.h,replace(self.h,name='power',state=replace(self.h.state,power=1.779999999)),
            replace(self.h,name='gear',gear_commands=((0,4),(1,0))),
            replace(self.h,name='rudder',steering=replace(self.h.steering,rudder_commands=((0,1),(1,0)))),
            replace(self.h,name='boost',boost_expires_in_s=1.,parameters_after_boost=self.h.parameters)]
        self.assertEqual(group_equivalent_hypotheses(variants)['distinct_count'],len(variants))


if __name__=='__main__':unittest.main()
