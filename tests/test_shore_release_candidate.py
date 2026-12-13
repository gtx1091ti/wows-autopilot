from dataclasses import replace
from pathlib import Path
import unittest
import subprocess
from unittest.mock import patch
from wows_autopilot.control_feedback import FORECAST_ACK_INTERVAL

from tests.test_navigation_validation import arena,frame,world,ship
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import validate_navigation
from tools.shore_guard_versions import baseline
from wows_autopilot.shore_escape import ShoreEscape


class ShoreReleaseTests(unittest.TestCase):
    def test_director_requires_tip_clearance_and_counts_same_island_relapses(self):
        script="""
        const assert=require('node:assert/strict'),{ShoreRelease}=require('./wows_autopilot/shore_release.js');
        const s=new ShoreRelease(),islands=[{x:0,n:0,radiusKm:.8}];
        function frame(now,x,obstructed){return s.observe({now,own:{x,n:0,h:90,obstructed,speed:-4}},islands);}
        assert.ok(frame(0,0,true));assert.ok(frame(1,.8,false));
        assert.ok(frame(2,1.4,true));assert.equal(frame(3,1.4,false),null);
        for(let i=1;i<=3;i++){
          const r=frame(3*i+1,.8,true);
          assert.equal(r.escape_relapse,true);assert.equal(r.relapses[0],i);assert.equal(r.relapse_stop,i===3);
          assert.equal(frame(3*i+1.5,.8,true).escape_relapse,false);
          assert.equal(frame(3*i+2,1.4,false),null);
        }
        const fresh=frame(25,.8,true);assert.equal(fresh.relapses[0],0);assert.equal(fresh.relapse_stop,false);
        """
        subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],check=True)

    def setUp(self):
        self.model,_=load_shared_motion(Path(__file__).resolve().parents[1])
        self.map=arena()
        self.map['obstacles']=[dict(x=0,n=.5,radiusKm=.6)]
        self.w=world()
        self.motion=MotionState(18,18,0,0,0,0,0,obstructed=True,speed_source='five_point',n_points=5)

    def check(self,desired,state=None):
        return validate_navigation(self.w,frame(self.w),state or self.motion,desired,self.model.parameters,
                        self.map,[],self.w.game_clock,dynamics=self.model)

    def test_inside_proxy_reverse_increases_clearance_forward_loses_clearance(self):
        self.assertTrue(self.check(Controls(-1,0))['allowed'])
        inward=self.check(Controls(1,0))
        self.assertFalse(inward['allowed'])
        self.assertIn('shore_tip_clearance_decreases',{h['kind'] for h in inward['hazards']})

    def test_reversing_towards_another_obstacle_is_still_rejected(self):
        self.map['obstacles'].append(dict(x=0,n=-.85,radiusKm=.2))
        self.assertFalse(self.check(Controls(-1,0))['allowed'])

    def test_without_obstruction_delegates_to_original_validation(self):
        state=replace(self.motion,obstructed=False)
        for desired in (Controls(-1,0),Controls(0,0),Controls(4,2)):
            # Compare guard geometry under the same observed-frame cadence.
            with patch.dict(baseline.__globals__,RUDDER_INTERVAL=FORECAST_ACK_INTERVAL,THROTTLE_INTERVAL=FORECAST_ACK_INTERVAL):
                previous=baseline(self.w,frame(self.w),state,desired,self.model.parameters,self.map,[],100,dynamics=self.model)
            # WP14: the declared ship margin changed (hull-capsule gap); everything else is identical.
            strip=lambda r:{k:v for k,v in r.items() if k!='assumptions'}
            self.assertEqual(strip(self.check(desired,state)),strip(previous))

    def test_alternate_rudder_protects_both_tips_when_latched_rudder_fails(self):
        from math import pi
        self.w=replace(world(gear=-1,rudder=-2,speed=-.8),rudder_radians=-pi/6)
        self.map['obstacles']=[dict(x=.5,n=.255,radiusKm=.55)]
        self.motion=replace(self.motion,speed_knots=-.8,engine_previous_gear=-1,rudder_fraction=-1)
        # At this location every reverse program worsens passive coast by
        # more than one metre, even though two satisfy the old absolute check.
        self.assertFalse(any(self.check(Controls(-1,r))['allowed'] for r in (-2,0,2)))
        self.map['obstacles'][0]['n']=.30
        selected,audit=ShoreEscape().choose(100.,Controls(-1,-2),self.check)
        self.assertEqual(selected,Controls(-1,0))
        self.assertEqual([t['allowed'] for t in audit['trials']],[False,True,True])

    def test_immediate_downshift_only_waives_inherited_terrain(self):
        self.w=world(gear=1,rudder=0,speed=8)
        motion=replace(self.motion,speed_knots=4,contact_velocity=(6.,15.))
        proof=self.check(Controls(0,0),motion)
        self.assertTrue(proof['allowed'])
        self.assertEqual(proof['observed_motion']['speed_knots'],6)
        self.assertEqual(proof['observed_motion']['course_slip_deg'],15)
        self.assertTrue(all(b['lowering_ahead_thrust'] for b in proof['shore_relief']))
        control,why=ShoreEscape().choose(0.,Controls(1,0),lambda c:self.check(c,motion))
        self.assertEqual(control,Controls(0,0))
        self.assertEqual(why['reason'],'remove_ahead_thrust_on_contact')
        self.w=world(gear=1,speed=8,others=(ship(2,own=False),))
        occupied=self.check(Controls(0,0),motion)
        # WP14 (2026-12-09): a change of orders that is no worse for the ship path than holding the
        # current ones is not vetoed (the veto would only keep the worse hold); it stays recorded.
        self.assertTrue(occupied['allowed'])
        self.assertIn('visible_ship_path',{v['kind'] for v in occupied['waived_hazards']})
        self.assertFalse(self.check(Controls(1,0),motion)['allowed'])

    def test_escape_holds_submeter_ties_and_completes_safe_inflight_helm(self):
        selector=ShoreEscape()
        def select(t,helm,gains):
            def proof(c):
                return dict(allowed=c.rudder in gains,reachable_controls=dict(telegraph=c.telegraph,rudder=c.rudder),
                            hazards=[],shore_relief=[dict(mode='ack_paced_convergence',terminal_tip_gain_km=gains.get(c.rudder))])
            return selector.choose(t,Controls(-1,helm),proof)[0].rudder
        self.assertEqual(select(0,-1,{-1:.081334,0:.081359}),-1)
        self.assertEqual(select(.25,0,{0:.0155,1:.01725,2:.01726}),1)
        selector.reset()
        self.assertEqual(select(.5,0,{0:.080,-2:.085}),-2)
        self.assertEqual(select(1,-1,{-1:.085,0:.0852,-2:.0851}),-1)
        self.assertEqual(select(1.25,-1,{-1:.085,0:.0852,-2:.087}),-2)
        self.assertEqual(select(1.5,-1,{0:.084,1:.087,-2:.090}),1)
        selector.reset()
        self.assertEqual(select(2,-1,{-1:.085,0:.0852,-2:.090}),-1)

    def test_failed_reverse_requires_continuous_evidence_before_forward_or_alert(self):
        selector=ShoreEscape();current=Controls(1,-2)
        def proof(c,forward_ok=False):
            return dict(allowed=forward_ok and c.telegraph==1,reachable_controls={'telegraph':c.telegraph,'rudder':c.rudder},
                        hazards=[],shore_relief=[dict(mode='ack_paced_convergence',terminal_tip_gain_km=.01)])
        for t in (0.,1.,2.,2.9):
            c,audit=selector.choose(t,current,proof)
            self.assertEqual(c,Controls(0,-2));self.assertEqual(len(audit['trials']),3)
        c,audit=selector.choose(3.,current,proof)
        self.assertEqual(c,Controls(0,-2));self.assertEqual(audit['reason'],'escape_blocked')
        self.assertEqual(len(audit['trials']),6)
        c,audit=selector.choose(3.5,current,lambda c:proof(c,True))
        self.assertEqual(c,Controls(1,-2))
        self.assertEqual(selector.choose(7.,current,proof)[1]['reverse_denied_seconds'],0.)
