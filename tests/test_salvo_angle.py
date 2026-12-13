"""WP9 salvo angle planner (run with the stage package first on sys.path)."""
import json,sys,unittest
from dataclasses import replace
from math import sin,cos,radians
from pathlib import Path
STAGE=Path(__file__).resolve().parents[1];ROOT=STAGE
sys.path.insert(0,str(STAGE))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot import salvo_angle as sa


def setUpModule():
    global M,T
    c=json.loads((ROOT/'output/controlled-motion-candidate-v8.json').read_text(encoding='utf8'))
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),c)
    M=HeadingCaptureController(p,kinematics=c['parameters'])
    b=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    ref=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text(encoding='utf8'))['ships'][0]
    T=sa.schlieffen_turrets(b['raw_ship'],ref['A_Hull']['ANGLES'])


def cruising(gear):
    s=MotionState(0.,0.,0.,0.,0.,0.,0.)
    for _ in range(400):s=M.advance(s,Controls(gear,0),.5)
    return replace(s,x=0.,north=0.)


def at(bearing,distance=14.):
    return {'x':distance*sin(radians(bearing)),'north':distance*cos(radians(bearing)),'vx':0.,'vn':0.}


class SalvoAngleTests(unittest.TestCase):
    def test_full_battery_band_matches_gameparams(self):
        band=sa.full_battery_band(T)
        self.assertAlmostEqual(band.low,34.25,places=2);self.assertAlmostEqual(band.high,147.,places=2)
        self.assertEqual(sum(t.barrels for t in T),8);self.assertEqual({t.degrees_per_second for t in T},{6.})

    def test_already_in_band_and_aimed_holds_course(self):
        r=sa.plan_salvo_turn(M,cruising(3),Controls(3,0),at(80),T,sa.AngleBand(40,140),10.)
        self.assertTrue(r['feasible']);self.assertEqual(r['kind'],'hold');self.assertEqual(r['rudder_effort'],0)

    def test_bow_on_target_gets_a_timed_turn_into_the_band(self):
        band=sa.AngleBand(40,140);r=sa.plan_salvo_turn(M,cruising(3),Controls(3,0),at(0),T,band,20.)
        self.assertTrue(r['feasible']);self.assertEqual(r['kind'],'turn')
        self.assertTrue(band.contains(r['relative_at_deadline']));self.assertEqual(r['ready_mounts'],4)
        self.assertIsNotNone(r['open_at_s']);self.assertGreater(r['release_at_s'],r['open_at_s'])
        self.assertLess(abs(r['yaw_rate_at_deadline']),1.)

    def test_turn_direction_follows_the_band_side(self):
        # Target 20 deg to starboard, turrets on it: reaching a starboard band needs a port turn.
        r=sa.plan_salvo_turn(M,cruising(3),Controls(3,0),at(20),T,sa.AngleBand(40,140,1),20.)
        self.assertTrue(r['feasible']);self.assertLess(r['rudder'],0)
        r=sa.plan_salvo_turn(M,cruising(3),Controls(3,0),at(-20),T,sa.AngleBand(40,140,-1),20.)
        self.assertTrue(r['feasible']);self.assertGreater(r['rudder'],0)

    def test_infeasible_deadline_minimises_wait_and_beats_reacting_after_reload(self):
        s=cruising(3);band=sa.AngleBand(40,140)
        r=sa.plan_salvo_turn(M,s,Controls(3,0),at(5),T,band,4.)
        self.assertFalse(r['feasible'])
        long=sa.planned_trace_metric(M,s,Controls(3,0),at(5),T,band,4.,r)
        late=sa.baseline_reactive(M,s,Controls(3,0),at(5),T,band,4.)
        self.assertIsNotNone(long['ready_but_blocked_s'])
        self.assertLess(long['ready_but_blocked_s'],late['ready_but_blocked_s'])

    def test_side_switch_cost_exceeds_reload(self):
        # Aft mounts cannot traverse across the bow: switching sides costs more than a reload.
        self.assertGreater(sa.side_switch_cost(T,60.),27.)
        self.assertAlmostEqual(sa.traverse_time(T,60.,60.),0.)

    def test_intent_binding(self):
        band,deadline=sa.from_intent({'side':-1,'salvo':{'deadline':130.,'band':{'low':34.25,'high':147}}},100.)
        self.assertEqual((band.low,band.high,band.side),(34.25,147.,-1));self.assertEqual(deadline,30.)
        self.assertTrue(band.contains(-90));self.assertFalse(band.contains(90))

    def test_never_authorises_release(self):
        r=sa.plan_salvo_turn(M,cruising(2),Controls(2,0),at(60),T,sa.AngleBand(40,140),5.)
        self.assertFalse(r['weapon_release_authorized']);self.assertEqual(r['game_inputs_sent'],0)


if __name__=='__main__':unittest.main()
