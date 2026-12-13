"""Frozen WP2 cross-language tests; no game IO and no future observations."""
import argparse,json,sys,subprocess,math,hashlib
from dataclasses import asdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,MotionParameters,Controls
from wows_autopilot.motion_dynamics import ShipMotionModel


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--plan',type=Path,default=ROOT/'output/wp-plans/WP2/plan.json')
    ap.add_argument('--output',type=Path,default=ROOT/'output/wp-reports/WP2-parity.json');args=ap.parse_args()
    plan=json.loads(args.plan.read_text(encoding='utf8'));bundle=plan['motion_bundle'];p=MotionParameters(**bundle['parameters']);model=ShipMotionModel(p,bundle['kinematics']);cases=[]
    for row in plan['controls_cases']:
        gear=row['initial_gear'];speed=row['initial_speed_knots'];power=p.propulsion.power_forward*(speed/p.propulsion.max_forward)**2 if speed>=0 else -p.propulsion.power_reverse*(speed/p.propulsion.max_reverse)**2
        initial=MotionState(1.25,-2.5,350.,speed,0.,0.,power,gear,False,engine_cruising=gear!=0)
        for dt in plan['step_sizes_seconds']:
            ticks=[]
            for g,r,duration in row['program']:ticks.extend([[g,r,dt]]*round(duration/dt))
            physical_state=asdict(initial)
            for metadata in ('speed_source','n_points'):
                physical_state.pop(metadata)
            cases.append({'id':row['id']+'/dt='+str(dt),'initial':physical_state,'ticks':ticks})
    proc=subprocess.run(['node',str(ROOT/'tools/check_shared_motion.cjs')],input=json.dumps({'bundle':bundle,'cases':cases}),text=True,capture_output=True,cwd=ROOT,check=True)
    actual=json.loads(proc.stdout);results=[];passed=True
    if len(actual)!=len(cases):raise ValueError('incomplete JS case set')
    limits=plan['cross_language_acceptance'];steps=0
    for case,js in zip(cases,actual):
        if js['id']!=case['id']:raise ValueError('JS case identity mismatch')
        state=MotionState(**case['initial']);now=0.;maxima={'position_m':0.,'heading_deg':0.,'speed_knots':0.};hidden=0.;flags=True;at30=None;adapter_max=0.
        if len(js['board_trace'])!=len(case['ticks']):raise ValueError('incomplete board adapter trace')
        for tick,other,adapted in zip(case['ticks'],js['trace'],js['board_trace']):
            g,r,dt=tick;state=model.advance(state,Controls(g,r),dt);now+=dt;steps+=1
            errors={'position_m':math.hypot(state.x-other['x'],state.north-other['north'])*1000,
                    'heading_deg':abs((state.heading_deg-other['heading_deg']+180)%360-180),'speed_knots':abs(state.speed_knots-other['speed_knots'])}
            if any(not math.isfinite(v) for v in other.values() if type(v) in (int,float)):raise ValueError('non-finite JS state')
            for key,value in errors.items():maxima[key]=max(maxima[key],value)
            hidden=max(hidden,*[abs(getattr(state,k)-other[k]) for k in ('engine_power','rudder_fraction','yaw_rate_deg_s','course_slip_deg','turn_drag_fraction')])
            flags &= all(getattr(state,k)==other[k] for k in ('engine_previous_gear','engine_downshift','engine_cruising'))
            adapter_max=max(adapter_max,*[abs(other[k]-adapted[k]) for k in other if type(other[k]) in (int,float)])
            flags &= all(other[k]==adapted[k] for k in ('engine_previous_gear','engine_downshift','engine_cruising'))
            if now<=30+1e-8:passed &= errors['position_m']<=limits['position_difference_m_max'] and errors['heading_deg']<=limits['heading_difference_deg_max'] and errors['speed_knots']<=limits['speed_difference_knots_max']
            if abs(now-30)<1e-8:at30=errors
        passed &= flags and at30 is not None and len(case['ticks'])==len(js['trace']) and adapter_max<1e-9
        results.append({'id':case['id'],'at_30s':at30,'all_60s_maxima':maxima,'hidden_state_max_absolute_difference':hidden,'hidden_flags_equal':flags,'board_adapter_max_difference':adapter_max})
    report={'passed':bool(passed),'plan_sha256':hashlib.sha256(args.plan.read_bytes()).hexdigest(),'cases':len(results),'integration_steps':steps,
            'thresholds':limits,'results':results,'native_inputs':0,'future_observations_used':False,'scope':'Numerical parity only; does not validate v8 against the game.'}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='results'},indent=2))
    if not passed:raise SystemExit(1)


if __name__=='__main__':main()
