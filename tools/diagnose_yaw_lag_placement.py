"""Compare lag on yaw rate, curvature, or rudder effect using observed kinematics."""
import argparse,json,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.evaluate_motion_forecasts import load_history
from wows_autopilot.heading_capture import signed


def run(path,candidate):
    rows,o,states,controls,programs,receipts,t=load_history(path,candidate,True);elapsed=t-t[0]
    xy=np.array([[s.x,s.north] for s in states]);h=np.degrees(np.unwrap(np.radians([s.heading_deg for s in states])))
    velocity=np.gradient(xy,t,axis=0);v=np.linalg.norm(velocity,axis=1)/o.parameters.km_per_second_per_knot
    v*=np.where(velocity[:,0]*np.sin(np.radians(h))+velocity[:,1]*np.cos(np.radians(h))<0,-1,1)
    r=np.array([s.rudder_fraction for s in states]);yaw=np.gradient(h,t);acc=np.gradient(v,t);k=candidate['parameters']
    def gain(speed):return min(1.,abs(speed)/k['yaw_gain_saturation_knots'])**k['low_speed_yaw_power']
    def unit_rate(speed):return np.degrees(speed*k['km_per_second_per_knot']/k['turning_radius_km'])
    tau=k['yaw_tau_s'];exponent=k['rudder_exponent_at_full_speed'];results=[]
    for anchor in (6,8,10,12,14,16,30,80,150,330):
        i=int(np.searchsorted(elapsed,anchor));end=int(np.searchsorted(t,t[i]+30))
        if end>=len(rows):continue
        for mode in ('yaw_rate','curvature','rudder_effect'):
            heading=h[i];omega=states[i].yaw_rate_deg_s
            denom=unit_rate(v[i])*(gain(v[i]) if mode=='rudder_effect' else 1)
            lagged=omega/denom if abs(denom)>1e-6 else 0.
            clock=t[i]
            while clock<t[end]-1e-8:
                dt=min(.05,t[end]-clock);v0=float(np.interp(clock,t,v));v1=float(np.interp(clock+dt,t,v));vm=(v0+v1)/2
                rm=float(np.interp(clock+dt/2,t,r));effect=np.sign(rm)*abs(rm)**exponent
                if mode=='yaw_rate':
                    target=unit_rate(vm)*gain(vm)*effect;nxt=target+(omega-target)*np.exp(-dt/tau)
                else:
                    target=effect*(gain(vm) if mode=='curvature' else 1)
                    lagged=target+(lagged-target)*np.exp(-dt/tau)
                    nxt=unit_rate(v1)*(gain(v1) if mode=='rudder_effect' else 1)*lagged
                heading+=(omega+nxt)*dt/2;omega=nxt;clock+=dt
            results.append({'start_s':float(elapsed[i]),'mode':mode,'heading_error_deg':float(heading-h[end])})
    sample=[]
    for target in (5,8,10,12,15,20,25,30,50):
        i=int(np.searchsorted(elapsed,target));s=states[i]
        drag=-v[i]*abs(v[i])/o.parameters.propulsion.max_forward**2*o.parameters.propulsion.power_forward
        retention=1-k['turn_drag_loss']*abs(r[i])**k['turn_drag_exponent']
        sample.append({'elapsed':float(elapsed[i]),'speed_central':float(v[i]),'speed_old':s.speed_knots,'acceleration':float(acc[i]),
            'rudder':float(r[i]),'yaw':float(yaw[i]),'model_yaw_equilibrium':float(unit_rate(v[i])*gain(v[i])*np.sign(r[i])*abs(r[i])**exponent),
            'carried_power':s.engine_power,'implied_power_if_turn_drag':float(acc[i]-drag/retention**2)})
    return {'source':str(path),'results':results,'motion_samples':sample}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('paths',type=Path,nargs='+');ap.add_argument('--candidate',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    c=json.loads(args.candidate.read_text());report={'diagnostic_only':True,'future_observations_used':True,'parameters_refitted':False,'native_inputs':0,'runs':[run(p,c) for p in args.paths]}
    args.output.write_text(json.dumps(report,indent=2));print(json.dumps([{'source':r['source'],'opening':[x for x in r['results'] if 8<=x['start_s']<9],'samples':r['motion_samples']} for r in report['runs']],indent=2))


if __name__=='__main__':main()
