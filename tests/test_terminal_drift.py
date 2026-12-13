"""Ruling 2026-12-07: the zero-power astern drift tail is bounded by DRIFT_S seconds."""
from dataclasses import replace
from pathlib import Path
import unittest
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.terminal_clearance import validate_terminal_terrain,neutral_trace,DRIFT_S

ROOT=Path(__file__).resolve().parents[1]

class DriftTests(unittest.TestCase):
    def setUp(self):
        self.model=load_shared_motion(ROOT)[0]
        # Archived stopped state from the -0.05,-0.05,-1 rehearsal (t=510.0).
        self.state=MotionState(x=18.01609044251747,north=15.964230305551114,heading_deg=91.16437475936469,
            speed_knots=-0.05856174899033741,rudder_fraction=0.,yaw_rate_deg_s=0.,engine_power=0.,
            engine_previous_gear=0,engine_downshift=True,course_slip_deg=0.,turn_drag_fraction=0.,engine_cruising=False)
    def test_band_speed_drift_is_time_bounded(self):
        s=replace(self.state,speed_knots=-.1586)
        points,stopped,_=neutral_trace(self.model,s,Controls(0,0),0,0,2.,1.04)
        travel=((points[-1].x-s.x)**2+(points[-1].north-s.north)**2)**.5
        scale=self.model.parameters.km_per_second_per_knot
        self.assertTrue(stopped)
        self.assertLess(travel,1.04*.1586*scale*(80+DRIFT_S)+1e-9)
    def test_stopped_ship_inside_radius_is_allowed(self):
        arena={'widthKm':42.,'heightKm':42.,'obstacles':[]}
        goal={'x':self.state.x-21-.039,'n':self.state.north-21}
        proof=validate_terminal_terrain(self.model,self.state,Controls(0,0),arena,goal,{'x':goal['x']-1,'n':goal['n']},0,0.)
        self.assertTrue(proof['allowed'],proof['reason'])
if __name__=='__main__':unittest.main()
