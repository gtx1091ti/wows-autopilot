"""Compare sustained half-ahead turns in archived stationary-start control programs."""
import argparse
import json
from pathlib import Path
import numpy as np
from check_turn_drag_programs import ROOT,advance_interval,load_shared_motion,MotionState,ShipMotionModel,receipt_programs


def assess(path,base,modified):
    records=list(map(json.loads,path.open(encoding='utf8')))
    rows=[r for r in records if r.get('kind')=='sample']
    first=rows[0]
    if any(first[k] for k in ('telegraph','rudder_command','speed_knots')):raise ValueError('stationary start required')
    t=np.array([r['game_clock'] for r in rows])
    xy=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows])*.03
    programs,_=receipt_programs(records)
    predictions=[]
    for model in (base,modified):
        state=MotionState(*xy[0],first['heading_degrees'],0,0,0,0)
        speeds=[state.speed_knots]
        for interval in programs:
            state=advance_interval(model,state,interval)
            speeds.append(state.speed_knots)
        predictions.append(np.array(speeds))
    runs=[];i=0
    while i<len(rows):
        start=i;rudder=rows[i]['rudder_command'];i+=1
        if rows[start]['telegraph']!=2 or abs(rudder)!=2:continue
        while (i<len(rows) and rows[i]['telegraph']==2 and rows[i]['rudder_command']==rudder
               and 0<t[i]-t[i-1]<=1):i+=1
        end=i-1
        if t[end]-t[start]<10 or any(r.get('obstructed') for r in rows[start:i]):continue
        # Compare mean speeds over the same final five seconds; use actual chord lengths
        # to avoid introducing HUD rounding or measuring across the subsequent rudder release.
        j=int(np.searchsorted(t,t[end]-5))
        dt=np.diff(t[j:end+1]);span=t[end]-t[j]
        actual=float(np.linalg.norm(np.diff(xy[j:end+1],axis=0),axis=1).sum()/span/base.kinematics['km_per_second_per_knot'])
        bias=[float(np.sum(.5*(v[j:end]+v[j+1:end+1])*dt)/span-actual) for v in predictions]
        runs.append(dict(start_sequence=rows[start]['sequence'],duration_s=t[end]-t[start],rudder=rudder,
                         measured_kn=actual,current_bias_kn=bias[0],candidate_bias_kn=bias[1]))
    return dict(source=str(path.relative_to(ROOT)),runs=runs)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('programs',nargs='+',type=Path)
    parser.add_argument('--full-deflection-only',action='store_true',
                        help='test thrust/drag balance only after the physical rudder reaches its full commanded notch')
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    base,bundle=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    policy={'require_balanced_cruise_snap':True} if args.full_deflection_only else {'allow_turn_cruise_snap':False}
    candidate=ShipMotionModel(base.parameters,dict(base.kinematics,**policy))
    class AtHalf:
        def advance(self,s,c,dt):
            reached=abs(c.rudder)==2 and abs(s.rudder_fraction-c.rudder/2)<=1e-8
            use_candidate=c.telegraph==2 and (not args.full_deflection_only or reached)
            return (candidate if use_candidate else base).advance(s,c,dt)
    programs=[assess(p.resolve(),base,AtHalf()) for p in args.programs]
    args.output.write_text(json.dumps(dict(model=bundle['identity'],policy=policy,full_deflection_only=args.full_deflection_only,
                                          programs=programs),indent=2),encoding='utf8')
    for p in programs:
        for r in p['runs']:print(Path(p['source']).name,r['start_sequence'],round(r['measured_kn'],2),round(r['current_bias_kn'],2),round(r['candidate_bias_kn'],2))
