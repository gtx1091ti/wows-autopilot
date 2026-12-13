"""Fit an empirical turning-drag extension to the retained propulsion formula."""
import argparse
import hashlib
import json
from math import exp
from pathlib import Path
import sys
import numpy as np
from scipy.optimize import least_squares

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState,advance
from wows_autopilot.navigation_receipts import receipt_programs


def load(path):
    records=[json.loads(l) for l in path.read_text(encoding='utf8').splitlines()];rows=[r for r in records if r['kind']=='sample']
    programs,_=receipt_programs(records);t=np.array([r['game_clock'] for r in rows]);xy=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows])*.03
    heading=np.radians([r['heading_degrees'] for r in rows]);vel=np.gradient(xy,t,axis=0)
    v=np.linalg.norm(vel,axis=1)/.0026854*np.where(vel[:,0]*np.sin(heading)+vel[:,1]*np.cos(heading)<0,-1.,1.)
    rudder=np.array([abs(r['rudder_radians']/(np.pi/6)) for r in rows]);ticks=[]
    for i,program in enumerate(programs):
        elapsed=0.;total=t[i+1]-t[i];interval=[]
        for controls,duration in program:
            count=int(np.ceil(duration/.1));dt=duration/count
            for j in range(count):
                u=(elapsed+(j+.5)*dt)/total;r=rudder[i]*(1-u)+rudder[i+1]*u
                interval.append((controls.telegraph,dt,float(r)))
            elapsed+=duration
        ticks.append(interval)
    return {'source':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'rows':rows,'v':v,'ticks':ticks}


def simulate(d,p,values,compensation=None):
    loss,power,tau=values;engine=PropulsionState();drag_state=0.;speeds=[0.]
    for interval in d['ticks']:
        for gear,dt,r in interval:
            # Filter drag response rather than the already-measured rudder.
            desired=r**power
            nxt=desired+(drag_state-desired)*exp(-dt/tau)
            retention=1-loss*(drag_state+nxt)*.5
            engine,_=advance(engine,gear,p,dt,1/retention**2,cruise_turn_compensation=compensation);drag_state=nxt
        speeds.append(engine.speed)
    return np.array(speeds)


def metrics(d,p,values,compensation=None):
    predicted=simulate(d,p,values,compensation);e=predicted-d['v']
    return {'speed_rmse_knots':float(np.sqrt(np.mean(e**2))),'speed_p95_knots':float(np.percentile(abs(e),95)),
            'phase_bias_knots':{phase:float(np.mean(e[[i for i,r in enumerate(d['rows']) if r['phase']==phase]])) for phase in dict.fromkeys(r['phase'] for r in d['rows'])}}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--train',type=Path,nargs='+',required=True)
    ap.add_argument('--check',type=Path,nargs='+',default=[]);ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--cruise-compensation',type=float);args=ap.parse_args()
    p=PropulsionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8'))['parameters']['propulsion'])
    train=[load(f) for f in args.train];checks=[load(f) for f in args.check]
    fit=least_squares(lambda x:np.concatenate([simulate(d,p,x,args.cruise_compensation)-d['v'] for d in train]),[.25,.3,.8],
                      bounds=([.18,.1,.05],[.35,1.5,5.]),diff_step=.01,max_nfev=40,loss='soft_l1',f_scale=.5)
    result={'model':'nonlinear_turn_drag_v1','parameters':dict(zip(('turn_drag_loss','turn_drag_exponent','turn_drag_tau_s'),map(float,fit.x))),
            'optimizer_success':bool(fit.success),'evaluations':fit.nfev,'runtime_deployed':False,
            'training':[{'source':d['source'],'sha256':d['sha256'],'baseline':metrics(d,p,[.25,1.,.05]),'candidate':metrics(d,p,fit.x,args.cruise_compensation)} for d in train],
            'checks':[{'source':d['source'],'sha256':d['sha256'],'baseline':metrics(d,p,[.25,1.,.05]),'candidate':metrics(d,p,fit.x,args.cruise_compensation)} for d in checks],
            'limitations':['Uses measured future physical rudder to isolate propulsion; does not validate actuator forecasts.',
                          'Empirical extension of the existing propulsion formula, not a verified game-source hydrodynamic equation.',
                          'Only the current Schlieffen loadout has been measured.']}
    result['parameters']['cruise_turn_compensation']=args.cruise_compensation
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8');print(json.dumps(result,indent=2))


if __name__=='__main__':main()
