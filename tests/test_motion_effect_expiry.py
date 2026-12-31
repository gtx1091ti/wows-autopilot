"""A predicted consumable expiry is distinct from the later live observation."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace as NS
from unittest import TestCase, skipUnless

from tests.test_fleet_motion import frame, LAT, ENGINE, FLAG, HEAVY
from tests import test_motion_observer as observers
from wows_autopilot.fleet_motion import FleetModels, bind_motion_profile, boost_remaining
from wows_autopilot.control_rollout import MotionState, Controls

ROOT=Path(__file__).resolve().parents[1]
BOOST=dict(currentState=3,icon='PCY015_SpeedBoosterPremium',endTime=122.375)


class TimedBoostTests(TestCase):
    def setUp(self):
        self.models=FleetModels(bind_motion_profile(frame(LAT,[ENGINE,HEAVY],[FLAG])))
        self.active,self.bundle=self.models.for_world(NS(mobility=(46.023,8.662,True)))
        self.normal=self.models.for_world(NS(mobility=(39.123,8.662,False)))[0]
        self.state=MotionState(2.,-1.,28.,33.,.38,1.4,engine_power=2.25,engine_previous_gear=4,
                               course_slip_deg=3.5,turn_drag_fraction=.4)
        self.helm=Controls(4,2)

    def test_sandbox_recipe_tracks_current_effect_and_verifies_source_and_gear(self):
        from wows_autopilot.fleet_motion import replay_motion_model
        live=self.active.replay_recipe
        restored=replay_motion_model(json.loads(json.dumps(live)))
        self.assertEqual(restored.parameters,self.active.parameters)
        self.assertEqual(restored.after_boost.parameters,self.active.after_boost.parameters)
        self.assertNotEqual(live['configuration_sha256'],self.normal.replay_recipe['configuration_sha256'])
        for broken in [None,{},dict(live,source_sha256='bogus'),dict(live,equipment=[]),
                       dict(live,mobility=[39.123,8.662,False]),dict(live,candidate_sha256='old')]:
            with self.assertRaises(ValueError):replay_motion_model(broken)

    def test_lower_telegraph_with_speed_below_new_target_does_not_force_braking(self):
        m=self.active
        p=m.parameters.propulsion
        s=replace(self.state,speed_knots=p.max_forward*.61,engine_power=p.power_forward*.7)
        less=m.advance(s,Controls(3,0),.25)
        self.assertFalse(less.engine_downshift)
        self.assertGreater(less.engine_power,s.engine_power)
        slowing=m.advance(replace(s,speed_knots=p.max_forward*.92),Controls(3,0),.25)
        self.assertTrue(slowing.engine_downshift)
        self.assertLess(slowing.engine_power,0.)

    def test_turn_drag_curve_is_bounded_monotone_and_has_no_jump_at_neutral(self):
        from wows_autopilot.motion_dynamics import turn_drag_target
        for f in (0,.5,.75,.80,.90,1.,1.25):
            values=[turn_drag_target(i/1000,f,.29,.10) for i in range(1001)]
            self.assertEqual(values[0],0.)
            self.assertEqual(values[-1],1.)
            self.assertTrue(all(x<=y for x,y in zip(values,values[1:])))
        self.assertLess(turn_drag_target(.001,.99,.29,.1),.006)

    def test_timer_is_only_for_one_active_booster_with_valid_clock(self):
        self.assertEqual(boost_remaining([BOOST],120.),2.375)
        for invalid in [[],[BOOST,BOOST],[dict(BOOST,currentState=4)],[dict(BOOST,icon='PCY016_SonarSearchPremium')],
                        [dict(BOOST,endTime=None)],[dict(BOOST,endTime=119.)],[dict(BOOST,endTime=float('nan'))]]:
            self.assertIsNone(boost_remaining(invalid,120.))

    def test_split_once_inside_step_or_exactly_on_boundary_preserves_skill(self):
        self.assertAlmostEqual(self.active.after_boost.parameters.propulsion.max_forward,39.123)
        self.assertIsNone(self.active.after_boost.after_boost)
        self.assertEqual(self.normal.parameters.propulsion.boost_limit_forward,6.)
        self.assertEqual(self.active.parameters.propulsion.boost_limit_forward,10.)
        for sign,gear in [(1,4),(-1,-1)]:
            for remaining in (.13,.25):
                with self.subTest(sign=sign,remaining=remaining):
                    s=replace(self.state,engine_power=sign*1.2,engine_previous_gear=gear)
                    helm=Controls(gear,-2)
                    a=self.active.advance(replace(s,boost_remaining_s=remaining),helm,.25)
                    b=self.active.advance(s,helm,remaining)
                    name='power_forward' if sign==1 else 'power_reverse'
                    ratio=getattr(self.normal.parameters.propulsion,name)/getattr(self.active.parameters.propulsion,name)
                    b=replace(b,engine_power=b.engine_power*ratio)
                    if remaining<.25:b=self.normal.advance(b,helm,.25-remaining)
                    self.assertEqual(a.boost_remaining_s,0.)
                    for _ in range(24):
                        for k in ('speed_knots','engine_power','heading_deg','x','north','course_slip_deg'):
                            self.assertAlmostEqual(getattr(a,k),getattr(b,k),places=9)
                        a=self.active.advance(a,helm,.25)
                        b=self.normal.advance(b,helm,.25)

    def test_live_observer_uses_current_frame_without_timer_leaking_across_anchors(self):
        f=observers.MotionObserverTests();f.setUp()
        o=f.observer;o.fleet_models=self.models
        for t,boost in [(120.,True),(120.5,True),(121.,False)]:
            w=f.world(t);w.mobility=(46.023,8.662,True) if boost else (39.123,8.662,False)
            w.consumables=[BOOST] if boost else []
            state,_=o.update(w)
            self.assertEqual(state.boost_remaining_s,122.375-t if boost else None)
            self.assertIsNone(o.previous[1].boost_remaining_s)

    @skipUnless(shutil.which('node'),'Node required for board parity')
    def test_board_and_direct_steering_continue_after_expiry(self):
        a=replace(self.state,boost_remaining_s=2.375)
        rows=[]
        for gear,r in [(4,2)]*16+[(1,0)]*16+[(-1,-1)]*32+[(4,1)]*50:
            a=self.active.advance(a,Controls(gear,r),.25)
            rows.append((gear,r,[a.x,a.north,a.heading_deg,a.speed_knots,a.rudder_fraction,
                                   a.yaw_rate_deg_s,a.course_slip_deg,a.engine_power,a.boost_remaining_s]))
        payload={'bundle':self.bundle,'s':asdict(replace(self.state,boost_remaining_s=2.375)),'rows':rows}
        js="""
        const {bundle,s,rows}=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const board=require('./wows_autopilot/board_planner.js').create({motion:bundle.parameters,sharedMotion:bundle});
        let old=board.initial({x:s.x,n:s.north,h:s.heading_deg,speed:s.speed_knots,gear:s.engine_previous_gear,
             rudder:s.rudder_fraction,yaw:s.yaw_rate_deg_s,courseSlip:s.course_slip_deg,power:s.engine_power,
             turnDrag:s.turn_drag_fraction,boostRemainingS:s.boost_remaining_s});
        for(const [gear,r,expected] of rows){
          const a=old=board.step(old,gear,r,.25);
          const actual=[a.x,a.n,a.h,a.speed,a.rudder,a.yaw,a.courseSlip,a.power,a.boostRemainingS];
          actual.forEach((v,i)=>require('assert')(Number.isFinite(v)&&Math.abs(v-expected[i])<1e-8,[i,v,expected[i]]));
        }
        """
        subprocess.run(['node','-e',js],cwd=ROOT,input=json.dumps(payload),text=True,check=True)


class BrakeReleaseTests(TestCase):
    """Real ordered key offsets with positions translated to the origin."""
    def setUp(self):
        from tests.test_fleet_motion import LIB
        family=FleetModels(bind_motion_profile(frame(LIB,[])))
        self.model,self.bundle=family.for_world(NS(mobility=(30.,13.571,False)))
        self.start=MotionState(0.,0.,.04925913,23.38693538,.15600429,1.04467107,
                          engine_power=-.02297093,engine_previous_gear=3,engine_downshift=True,
                          course_slip_deg=1.97068129,turn_drag_fraction=.63534054)
        self.ticks=[]
        for duration,gear,rudder in [
              (.879665,2,0),(.0003925,3,0),(.6718187,3,1),(.0005258,4,1),
              (2.8793616,4,2),(.6064005,4,1),(3.48648531,4,0),(2.15015009,3,0),
              (.4816751,3,-1),(.4937689,3,-2),(18.5962311,4,-2)]:
            while duration>1e-9:
                t=min(duration,.25)
                self.ticks.append([gear,rudder,t])
                duration-=t

    def trajectory(self,state):
        for g,r,t in self.ticks:
            state=self.model.advance(state,Controls(g,r),t)
            yield state

    def test_applied_brake_cannot_turn_into_cruise_thrust_in_a_single_substep(self):
        s=replace(self.start,speed_knots=22.5,engine_previous_gear=2)
        x=self.model.advance(s,Controls(3,0),.001)
        self.assertTrue(x.engine_rebuilding)
        self.assertFalse(x.engine_cruising)
        self.assertLess(x.engine_power,.001)
        self.assertLess(x.speed_knots,s.speed_knots)
        # An ordinary new order cannot carry the previous detent's phase.
        for gear in (0,-1,4,2):
            self.assertFalse(self.model.advance(x,Controls(gear,0),.25).engine_rebuilding)

    def test_small_speed_uncertainty_at_a_detent_does_not_split_the_long_track(self):
        import math
        ends=[]
        for dv in (-.05,0,.05):
            trajectory=list(self.trajectory(replace(self.start,speed_knots=self.start.speed_knots+dv)))
            self.assertTrue(trajectory[4].engine_rebuilding)
            v=trajectory[-1]
            self.assertLess(math.hypot(v.north-1.65492462,v.x+.17098572)*1000,88.)
            ends.append(v)
        self.assertLess(math.hypot(ends[-1].x-ends[0].x,ends[-1].north-ends[0].north)*1000,4.)

    @skipUnless(shutil.which('node'),'Node required for board parity')
    def test_board_reversal_matches_rollout_even_at_a_submillisecond_axis_change(self):
        payload=dict(bundle=self.bundle,cases=[dict(id=1,initial=asdict(self.start),ticks=self.ticks)])
        obj=json.loads(subprocess.check_output(['node','tools/check_shared_motion.cjs'],
                      cwd=ROOT,input=json.dumps(payload).encode()))[0]
        for row,board,state in zip(obj['trace'],obj['board_trace'],self.trajectory(self.start),strict=True):
            for key in ('engine_power','speed_knots','x','north','heading_deg','engine_rebuilding','engine_cruising'):
                for step in (row,board):
                    self.assertAlmostEqual(step[key],getattr(state,key),places=8)


class BoosterBindingTests(TestCase):
    def test_named_boost_transition_agrees_with_worker_without_granting_duty(self):
        from wows_autopilot.fleet_motion import catalogue,resolve
        import subprocess
        import shutil
        if not shutil.which('node'):self.skipTest('Node required for worker parity')
        pid,row=next((int(k),v) for k,v in catalogue()['ships'].items() if len(v['boosts'])==2)
        cfg=resolve(pid,hull=next(iter(row['hull'])),engine=next(iter(row['engine'])))
        models=FleetModels(dict(cfg.identity(),initial_mobility=[None,None,False]))
        bundles=[models.for_world(NS(mobility=(None,None,s)))[1] for s in [False,*row['boosts']]]
        js="""
        const {sameInstallation,combatProfile}=require('./wows_autopilot/fleet_weapons');
        const [base,one,two]=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const assert=require('node:assert/strict');
        assert.ok(sameInstallation(base,one));
        assert.ok(sameInstallation(one,two));
        assert.ok(sameInstallation(two,base));
        two.identity.mobility[2]='fake@not_in_catalogue';
        assert.ok(!sameInstallation(base,two));
        assert.throws(()=>combatProfile(base.identity.ship_parameter_id));
        """
        subprocess.run(['node','-e',js],input=json.dumps(bundles),cwd=ROOT,text=True,check=True)

    def test_abilities_resolve_on_their_own_hull_even_with_two_options(self):
        from wows_autopilot.fleet_motion import catalogue,active_boost_selection,resolve,fleet_model
        from wows_autopilot.ship_identity import PORT_SHIPS
        catalogue_by_id=catalogue()['ships']
        total=0
        for key,row in catalogue_by_id.items():
            for ability,expected in row['boosts'].items():
                icon=ability.split('@')[0]
                own=dict(parameter_binding={'parameter_id':int(key)},consumables=[dict(BOOST,icon=icon)])
                selector=active_boost_selection(own)
                self.assertTrue(selector)
                if len(row['boosts'])>1:self.assertEqual(selector,ability)
                cfg=resolve(int(key),hull=next(iter(row['hull'])),engine=next(iter(row['engine'])),boost=selector)
                self.assertEqual(cfg.boost,expected)
                model,bundle=fleet_model(cfg)
                self.assertIsNotNone(model.after_boost)
                self.assertIsNotNone(bundle['after_boost'])
                total+=1
        self.assertEqual(total,371)
        from wows_autopilot.ship_identity import KLEBER_CLR,KLEBER,KLEBER_TE
        self.assertEqual(len(PORT_SHIPS),22)
        self.assertEqual(next(iter(catalogue_by_id[str(KLEBER_TE)]["boosts"].values()))["boostCoeff"],.30)
        for parameter in (KLEBER_CLR,KLEBER):
            self.assertIn('PCY015_SpeedBoosterPremium@FR_DD_8_10_PREM',
                          catalogue_by_id[str(parameter)]['boosts'])

    def test_missing_wrong_or_duplicate_status_does_not_invent_a_timer(self):
        from wows_autopilot.fleet_motion import active_boost_selection
        a=frame(LAT,[],boost=True)['own_ship']
        self.assertIs(active_boost_selection(a),True)
        a['consumables']=[dict(BOOST,icon='PCY064_SpeedBoosterPremium_TimeBased')]
        self.assertIs(active_boost_selection(a),False)
        a['consumables']=[BOOST,BOOST]
        self.assertIs(active_boost_selection(a),False)
