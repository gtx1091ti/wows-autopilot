"""WP8 item 3: control_rollout emergency branch picks an escape turn, not braking (run with stage first on sys.path)."""
import sys,unittest
from pathlib import Path
STAGE=Path(__file__).resolve().parents[1];sys.path.insert(0,str(STAGE))
from wows_autopilot.control_rollout import Controls,MotionState,ControlRolloutPlanner
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.control_rollout import MotionParameters
import wows_autopilot.control_rollout as cr
import os;assert os.path.normcase(str(STAGE)) in os.path.normcase(cr.__file__)

PARAMS=MotionParameters(propulsion=PropulsionParameters(34.1,13.425,1.78,.445,11.5,5.75,2.5,2.5,6,6))


class EmergencyEscapeTests(unittest.TestCase):
    def test_fast_ship_facing_wall_turns_instead_of_braking(self):
        # 25 kn northbound, wall 0.25 km ahead across the whole width: every program collides.
        d=ControlRolloutPlanner(PARAMS).decide(MotionState(0,0,0,25,0,0,1.,3,False),Controls(3,0),(0,10),blocked=lambda x,n:n>.25)
        self.assertEqual(d['tactical_mode'],'emergency_escape_turn')
        self.assertEqual(abs(d['control']['rudder']),2)
        self.assertIn(d['control']['telegraph'],(3,2))
        self.assertEqual(d['emergency_choice'],'escape_turn')

    def test_turns_toward_the_side_with_more_room(self):
        # Oblique wall: farther on the right (k>0) or on the left (k<0). Every program collides.
        p=ControlRolloutPlanner(PARAMS);s=MotionState(0,0,0,25,0,0,1.,3,False)
        for k,side in ((.5,2),(-.5,-2)):
            d=p.decide(s,Controls(3,0),(0,10),blocked=lambda x,n:n>.7+k*x)
            self.assertEqual(d['tactical_mode'],'emergency_escape_turn')
            self.assertEqual(d['control']['rudder'],side)

    def test_low_speed_close_quarters_still_brakes(self):
        d=ControlRolloutPlanner(PARAMS).decide(MotionState(0,0,0,6,0,0,.3,1,False),Controls(1,0),(0,10),blocked=lambda x,n:n>.03)
        self.assertEqual(d['tactical_mode'],'emergency_deceleration')
        self.assertEqual(d['emergency_choice'],'low_speed_brake')
        self.assertLessEqual(d['control']['telegraph'],0)

    def test_clear_water_is_unchanged(self):
        d=ControlRolloutPlanner(PARAMS).decide(MotionState(0,0,0,25,0,0,1.,3,False),Controls(3,0),(0,10))
        self.assertEqual(d['tactical_mode'],'engage');self.assertIsNone(d['emergency_choice'])


if __name__=='__main__':unittest.main()
