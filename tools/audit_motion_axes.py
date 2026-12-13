"""Decompose measured game motion errors on matched, command-replayed paths."""
from collections import Counter
from dataclasses import replace
from math import atan2, hypot, radians, sin, cos
from pathlib import Path
import argparse
import json
import numpy as np

from tools.audit_sampled_navigation import from_compact, advance, intervals, load_shared_motion, ROOT
from wows_autopilot.sampled_speed import trace_rows, PowerResidual


def deployed(row):
    state = row.blended if row.blended is not None else row.raw
    adjustment=(row.spool_delta or 0.)+(row.residual_delta or 0.)
    return replace(state, engine_power=state.engine_power+adjustment) if adjustment else state


def adjustments(records, model):
    observer=PowerResidual()
    result={}
    for r in records:
        state=deployed(r)
        raw=replace(state,engine_power=state.engine_power-(r.residual_delta or 0.),
                    heading_deg=(state.heading_deg-(r.marker_step or 0.))%360)
        rows=trace_rows(r.packet) if not r.warning and not r.jammed_axes else ()
        result[r.sequence]=observer.observe(model,raw,r.controls,r.sequence,r.clock,r.raw.speed_knots,rows,r.unit)
    return result


def components(state, start, pos, actual, heading):
    x, n = actual[0]-pos[0], actual[1]-pos[1]
    direction = atan2(x,n) if hypot(x,n)>.001 else radians(start.heading_deg)
    dx = (state.x-start.x-x)*1000
    dn = (state.north-start.north-n)*1000
    return [hypot(dx,dn),dx*sin(direction)+dn*cos(direction),
            dx*cos(direction)-dn*sin(direction),(state.heading_deg-heading+180)%360-180]


def trajectories(rows, keys, model, horizon=5, compare=False):
    corrections=adjustments(rows,model) if compare else {}
    for i,row in enumerate(rows):
        t,seq,s,c,pos,packet,unit,hud,*_ = row
        if s.obstructed:continue
        start=deployed(row)
        states=[start]
        delta=corrections.get(seq,0.)
        if compare:
            base=replace(start,engine_power=start.engine_power-(row.residual_delta or 0.))
            states=[base,replace(base,engine_power=base.engine_power+delta)]
        axes=Counter()
        contact=row.warning==4
        for j in range(i+1,len(rows)):
            a,k,_,before,*_=rows[j-1]
            b,n,end,controls,xy,*_=rows[j]
            if n!=k+1 or end.obstructed or b-t>horizon+.23:break
            parts=intervals(a,b,before,controls,keys.get(k,()))
            if not parts:break
            contact=contact or rows[j].warning==4
            for _,key in keys.get(k,()):
                axes['rudder' if key in ('q','e') else 'gear']+=1
            for dt,order in parts:
                states=[advance(model,v,order,dt) for v in states]
            if abs(b-t-horizon)>.23:continue
            errors=[components(v,start,pos,xy,end.heading_deg) for v in states]
            yield dict(seq=seq,contact=contact,delta=delta,duration=b-t,rudder=axes['rudder'],gear=axes['gear'],
                       speed=start.speed_knots,helm=start.rudder_fraction,
                       yaw=start.yaw_rate_deg_s,slip=start.course_slip_deg,
                       speed_error=states[0].speed_knots-deployed(rows[j]).speed_knots,
                       end_rudder_error=states[0].rudder_fraction-end.rudder_fraction,
                       errors=errors)
            break


def summarize(rows):
    groups={'all':rows,'flagged':[v for v in rows if v['contact']],
            'clear':[v for v in rows if not v['contact']],
            'adjusted':[v for v in rows if v['delta']],
            'adjusted_multi':[v for v in rows if v['delta'] and v['gear']+v['rudder']>=2],
            'clear_multi':[v for v in rows if not v['contact'] and v['gear']+v['rudder']>=2],
            'no_change':[v for v in rows if not v['gear']+v['rudder']],
            'repeated_helm':[v for v in rows if v['rudder']>=2 and not v['gear']],
            'repeated_gear':[v for v in rows if v['gear']>=2 and not v['rudder']],
            'both':[v for v in rows if v['gear'] and v['rudder']],
            'multi':[v for v in rows if v['gear']+v['rudder']>=2]}
    out={}
    for k,values in groups.items():
        if not values:continue
        errors=np.array([v['errors'] for v in values])
        x=errors[:,0,1]**2
        total=np.sum(errors[:,0,0]**2)
        out[k]=dict(n=len(values),median=np.median(abs(errors),axis=0).round(4).tolist(),
                    p95=np.percentile(abs(errors),95,axis=0).round(4).tolist(),
                    along_pct=round(float(100*x.sum()/total),2) if total>0 else None)
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replays',nargs='+',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--seconds',type=int,default=5,choices=(1,3,5,10))
    parser.add_argument('--compare',action='store_true',help='compare before/after forecast-only power correction')
    args=parser.parse_args()
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    result={}
    for p in args.replays:
        v=list(trajectories(*from_compact(p,model),model,horizon=args.seconds,compare=args.compare))
        key=p.parent.name
        if key in result:raise ValueError('duplicate capture')
        result[key]=dict(summary=summarize(v),windows=v)
        print(key,result[key]['summary'].get('adjusted' if args.compare else 'multi'),flush=True)
    args.out.write_text(json.dumps(result,allow_nan=False,separators=(',',':')),encoding='utf8')
