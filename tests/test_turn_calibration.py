import unittest
from pathlib import Path
from types import SimpleNamespace

from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_dynamics import ShipMotionModel
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.turn_calibration import TurnCalibration,STAGES,SCHEDULE,A2_SCHEDULE


def replay(model,schedule=SCHEDULE,*,scoring_rows=None):
    trial=TurnCalibration(model.parameters,dict(model.kinematics),schedule=schedule,
                          offline_score=scoring_rows is not None)
    ship=MotionState(7.488,28.567,135,0,0,0,0)
    current=Controls(0,0);minimum=36.;commands=0
    for i in range(1201):
        now=i*.5
        own=SimpleNamespace(native_xz=(ship.x/.03,ship.north/.03),heading_degrees=ship.heading_deg,
                            map_xy=(ship.x/36,1-ship.north/36))
        world=SimpleNamespace(game_clock=now,map_width_km=36,map_height_km=36,telegraph=current.telegraph,
                              rudder_command=current.rudder,rudder_radians=ship.rudder_fraction*0.5235987756,speed_knots=ship.speed_knots)
        phase,desired,review=trial.update(world,own)
        if scoring_rows is not None and phase!='stop':
            scoring_rows.append(dict(sequence=i,stage=review['stage'],game_clock=now,
                estimated_speed_knots=trial.position_speed.speed_knots,speed_knots=ship.speed_knots,
                speed_source=trial.position_speed.speed_source,telegraph=current.telegraph,
                rudder_command=current.rudder,rudder_radians=world.rudder_radians,heading_degrees=ship.heading_deg,
                native_position=dict(x=own.native_xz[0],z=own.native_xz[1])))
        minimum=min(minimum,ship.x,36-ship.x,ship.north,36-ship.north)
        if phase=='stop':
            return now,minimum,commands,trial.results
        if current.telegraph!=desired.telegraph:
            current=Controls(current.telegraph+(1 if desired.telegraph>current.telegraph else -1),current.rudder);commands+=1
        elif current.rudder!=desired.rudder and i%2==0:
            current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1));commands+=1
        ship=model.advance(ship,current,.5)
    raise AssertionError('budget exhausted')


class TurnCalibrationTest(unittest.TestCase):
    def test_four_entry_histories_use_fixed_schedule_and_observed_plateaus(self):
        from tools.refit_ocean_plateaus import score
        base,_=load_shared_motion(Path(__file__).resolve().parents[1])
        rows=[]
        elapsed,minimum,_,results=replay(base,A2_SCHEDULE,scoring_rows=rows)
        self.assertEqual(elapsed,sum(sec for _,_,sec in A2_SCHEDULE));self.assertGreater(minimum,4)
        for i in (1,3,5,7):
            self.assertTrue(score([r for r in rows if r['stage']==i],results[i])['passes'])

    def test_all_measured_stages_fit_both_dynamic_models(self):
        base,_=load_shared_motion(Path(__file__).resolve().parents[1])
        for model in (base,ShipMotionModel(base.parameters,dict(base.kinematics,turn_drag_gear_cap=True))):
            elapsed,minimum,commands,results=replay(model)
            self.assertLess(elapsed,600); self.assertGreater(minimum,4); self.assertLess(commands,220)
            self.assertEqual([(r['gear'],r['rudder']) for r in results],list(STAGES))
            for r in results:
                if r['rudder']:
                    self.assertGreaterEqual(r['stable_seconds'],40)
                    self.assertGreater(r['radius_km'],0)
