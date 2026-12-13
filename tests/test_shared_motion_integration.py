import json,unittest,shutil
import subprocess
from dataclasses import replace,asdict
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from tests import test_navigation_validation as navigation
from tests import test_director_training_bridge as director

ROOT=Path(__file__).resolve().parents[1]


class SharedMotionIntegrationTests(unittest.TestCase):
    def setUp(self):self.model,self.bundle=load_shared_motion(ROOT)

    def test_balanced_snap_matches_js_and_keeps_straight_cruise(self):
        from copy import deepcopy
        from wows_autopilot.motion_dynamics import ShipMotionModel
        bundle=deepcopy(self.bundle);bundle['kinematics']['require_balanced_cruise_snap']=True
        model=ShipMotionModel(self.model.parameters,bundle['kinematics'])
        prop=model.parameters.propulsion
        initial=MotionState(0,0,0,prop.max_forward/2,0,0,prop.power_forward/4,2,engine_cruising=True)
        straight=model.advance(initial,Controls(2,0),.5)
        self.assertEqual(straight,self.model.advance(initial,Controls(2,0),.5))
        state=initial
        for _ in range(60):state=model.advance(state,Controls(2,2),.5)
        self.assertLess(state.speed_knots,initial.speed_knots-.5)
        script="""const r=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const m=require('./wows_autopilot/shared_motion').createDynamics(r.bundle);
        let s=r.state;for(let i=0;i<60;i++)s=m.advance(s,{telegraph:2,rudder:2},.5);
        console.log(JSON.stringify(s));"""
        js=json.loads(subprocess.check_output(['node','-e',script],cwd=ROOT,input=json.dumps(dict(bundle=bundle,state=asdict(initial))).encode()))
        for k in ('speed_knots','heading_deg','x','north'):self.assertAlmostEqual(getattr(state,k),js[k],places=9)

    def test_full_ahead_turn_drag_matches_validated_solver_in_both_languages(self):
        from wows_autopilot.motion_dynamics import ShipMotionModel
        actual,bundle=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
        scaled=ShipMotionModel(self.model.parameters,dict(self.model.kinematics,turn_drag_loss=.97*self.model.kinematics['turn_drag_loss']))
        initial=MotionState(0,0,70,29,.3,1.,self.model.parameters.propulsion.power_forward,4)
        controls=[Controls(gear,rudder) for gear,rudder in [(3,2),(4,2),(4,-1),(2,-1),(0,0),(-1,0)] for _ in range(12)]
        state=initial
        for control in controls:
            expected=(scaled if control.telegraph==4 else self.model).advance(state,control,.25)
            state=actual.advance(state,control,.25)
            self.assertEqual(state,expected)
        script="""const r=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const model=require('./wows_autopilot/shared_motion').createDynamics(r.bundle);
        let state=r.state;for(const c of r.controls)state=model.advance(state,c,.25);
        console.log(JSON.stringify(state));"""
        result=subprocess.run(['node','-e',script],cwd=ROOT,text=True,capture_output=True,check=True,
            input=json.dumps(dict(bundle=bundle,state=asdict(initial),controls=[asdict(c) for c in controls])))
        js=json.loads(result.stdout)
        for name in ('x','north','heading_deg','speed_knots','rudder_fraction','yaw_rate_deg_s','turn_drag_fraction'):
            self.assertAlmostEqual(js[name],getattr(state,name),places=9)

    def test_gear_cap_preserves_straight_stopping_with_identical_state_each_step(self):
        from wows_autopilot.motion_dynamics import ShipMotionModel
        candidate=ShipMotionModel(self.model.parameters,dict(self.model.kinematics,turn_drag_gear_cap=True))
        base=MotionState(0,0,110,32.66,0,0,self.model.parameters.propulsion.power_forward,4)
        test=base
        for i in range(240):
            controls=Controls(max(0,4-i//4),0)
            base=self.model.advance(base,controls,.25)
            test=candidate.advance(test,controls,.25)
            self.assertEqual(base,test)

    def test_runtime_bundle_and_combat_components_share_calibrated_parameters(self):
        profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
        controller=CombatLoop(profile,{'width_km':36.,'height_km':36.,'map':'x','scenario':'x','build':'13699633'},ROOT/'assets/parameters/13699633',NS(width=1920,height=1080),None,
                              verify_loadout=False,allowed_auxiliary_kinds=set(),motion_model=self.model)
        self.assertIs(controller.planner.dynamics,self.model);self.assertIs(controller.motion.dynamics,self.model)
        self.assertEqual(asdict(controller.params),self.bundle['parameters'])
        self.bundle['parameters']['propulsion']['power_forward']=99
        self.assertLess(self.model.parameters.propulsion.power_forward,99)

    def test_director_execution_requires_explicit_motion_model(self):
        with self.assertRaisesRegex(ValueError, "shared motion model required"):
            CombatLoop(None, None, None, None, None, require_motion_model=True)

    def test_observer_keeps_all_hidden_shared_model_states(self):
        p=self.model.parameters;observer=MotionObserver(p,36,36,allow_moving_start=True,dynamics=self.model)
        seed=MotionState(18,18,0,17,.5,1.2,.7,2,False,3.,.4,True);current=Controls(2,1)
        def world(t,s):
            own=NS(own=True,map_xy=(s.x/36,1-s.north/36),metric_xz_km=(s.x,s.north),heading_degrees=s.heading_deg)
            return NS(source_session='test',battle_serial=1,map_name='x',ships=[own],game_clock=t,telegraph=2,rudder_command=1,
                      speed_knots=s.speed_knots,rudder_radians=s.rudder_fraction*p.max_rudder_angle_deg*3.141592653589793/180)
        observer.update(world(0,seed));observer.previous=(0,seed,current)
        expected=self.model.advance(self.model.advance(seed,current,.25),current,.25)
        observed,_=observer.update(world(.5,expected))
        for name in ('engine_power','engine_previous_gear','engine_downshift','engine_cruising','course_slip_deg','turn_drag_fraction'):
            self.assertEqual(getattr(observed,name),getattr(expected,name),name)

    def test_execution_guard_uses_shared_model_for_age_and_both_rollouts(self):
        w=navigation.world(speed=17,gear=2);f=navigation.frame(w);state=MotionState(18,18,0,17,0,0,.7,2)
        with patch('wows_autopilot.navigation_validation.step',side_effect=AssertionError('legacy age propagation used')):
            result=validate_navigation(w,f,state,Controls(2,1),self.model.parameters,navigation.arena(),[],100.2,dynamics=self.model)
        self.assertTrue(result['allowed'],result);self.assertTrue(result['shared_motion_model'])
        self.assertEqual(len(result['trajectories']),2)
        self.assertEqual(result['motion_model_identity']['candidate_sha256'],self.bundle['identity']['candidate_sha256'])

    @unittest.skipUnless(shutil.which('node'),'Node required')
    def test_actual_director_worker_reports_shared_model_identity(self):
        bridge=DirectorTrainingBridge(ROOT,director.public_map(),motion_bundle=self.bundle)
        try:
            result=bridge.observe(*director.observation(enemies=(director.enemy(),)))
            proof=result['proposal']['diagnostics']['director']['motionModel']
            self.assertTrue(proof['shared']);self.assertEqual(proof['identity'],self.bundle['identity'])
        finally:bridge.close()


if __name__=='__main__':unittest.main()
 
