"""Score the fixed open-water schedule against two models using archived controls."""
import argparse
import json
import math
import sys
from collections import Counter,deque
from pathlib import Path
from statistics import median

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.evaluate_motion_forecasts import load_history
from wows_autopilot.motion_dynamics import ShipMotionModel


def review(folder):
    path=folder/'turn_calibration.jsonl'
    raw=[json.loads(l) for l in path.read_text(encoding='utf8').splitlines()]
    stages=[r for r in raw if r['kind']=='turn_stage_completed']
    cfg=json.loads((folder/'source-snapshot/output/controlled-motion-candidate-v8.json').read_bytes())
    rows,obs,states,_,programs,timings,t=load_history(path,cfg,True)
    profiles={'v8':cfg['parameters'],'gear_cap':dict(cfg['parameters'],turn_drag_gear_cap=True)}
    # Initial pose and engine state are shared. No subsequent measured pose or
    # speed is injected into either free run.
    forecast={}
    for name,k in profiles.items():
        model=ShipMotionModel(obs.parameters,k);trace=[states[0]]
        for segments in programs:
            current=trace[-1]
            for ctrl,seconds in segments:
                while seconds>1e-9:
                    dt=min(.05,seconds);current=model.advance(current,ctrl,dt);seconds-=dt
            trace.append(current)
        forecast[name]=trace
    for stage in stages:
        indices=[i for i,r in enumerate(rows) if (r.get('heading_control') or {}).get('stage')==stage['stage']]
        if not indices:continue
        history=deque();counts=Counter()
        for i in indices:
            history.append(i)
            while len(history)>2 and t[history[1]]<=t[i]-6:
                history.popleft()
            a=history[0]
            if (t[i]-t[a]<6 or states[i].n_points<5 or rows[i]['telegraph']!=stage['gear']
                    or rows[i]['rudder_command']!=stage['rudder'] or abs(states[i].rudder_fraction-stage['rudder']/2)>=.025):
                counts['window_or_control_warming']+=1
                continue
            b=min(history,key=lambda j:abs(t[j]-(t[i]-3)))
            def rate(j,k):
                return ((states[k].heading_deg-states[j].heading_deg+180)%360-180)/(t[k]-t[j])
            speed_ok=abs(states[i].speed_knots-states[a].speed_knots)/(t[i]-t[a])<.05
            yaw=rate(b,i)
            yaw_ok=abs(yaw-rate(a,b))/3<.05 and (yaw*stage['rudder']/2>.25 if stage['rudder'] else abs(yaw)<.12)
            counts['both_pass' if speed_ok and yaw_ok else 'speed_only_reject' if yaw_ok else 'yaw_only_reject' if speed_ok else 'both_reject']+=1
        stage['frozen_gate_frame_counts']=counts
        tail=[i for i in indices if t[i]>=t[indices[-1]]-10]
        def tail_curve(trace):
            ss=[trace[i] for i in tail]
            distance=sum(math.hypot(a.x-b.x,a.north-b.north) for a,b in zip(ss,ss[1:]))
            rotation=sum((b.heading_deg-a.heading_deg+180)%360-180 for a,b in zip(ss,ss[1:]))
            return dict(yaw_deg_s=rotation/(t[tail[-1]]-t[tail[0]]),
                        radius_km=distance/math.radians(abs(rotation)) if stage['rudder'] and rotation else None)
        stage['last_10s_descriptive']=dict(samples=len(tail),speed_kn=median(states[i].speed_knots for i in tail),
            hud_kn=median(rows[i]['speed_knots'] for i in tail),
            predicted_kn={name:median(trace[i].speed_knots for i in tail) for name,trace in forecast.items()},
            geometry={name:tail_curve(trace) for name,trace in {'observed':states,**forecast}.items()},
            scope='descriptive tail, separate from frozen plateau test')
        if 'first_clock' not in stage:continue
        a,b=stage['first_clock'],stage['last_clock']
        ids=[i for i,clock in enumerate(t) if a<=clock<=b]
        preds={}
        for name,trace in forecast.items():
            ss=[trace[i] for i in ids]
            arc=sum(math.hypot(s.x-r.x,s.north-r.north) for r,s in zip(ss,ss[1:]))
            angle=sum((s.heading_deg-r.heading_deg+180)%360-180 for r,s in zip(ss,ss[1:]))
            preds[name]=dict(median_speed_kn=median(s.speed_knots for s in ss),
                             angular_speed_deg_s=angle/(b-a),radius_km=arc/math.radians(abs(angle)) if stage['rudder'] and angle else None,
                             speed_error_kn=median(s.speed_knots for s in ss)-stage['median_speed_kn'])
        stage['forecasts']=preds
        if stage['qualified'] and not stage['rudder']:
            nominal=obs.parameters.propulsion.max_forward*stage['gear']/4
            stage['deviation_from_nominal_percent']=100*(stage['median_speed_kn']/nominal-1)
    result=dict(receipt_count=len(timings),stage_count=len(stages),stages=stages,
                classified_steady_full_turns=sum(bool(r['rudder'] and r['qualified']) for r in stages))
    (folder/'turn-model-comparison.json').write_text(json.dumps(result,indent=2))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,(ax,helm)=plt.subplots(2,1,figsize=(12,5.8),sharex=True,height_ratios=(3,1),layout='constrained')
    seconds=t-t[0]
    ax.plot(seconds,[s.speed_knots for s in states],label='Measured (five-point after warm-up)',color='#252525',lw=1.2)
    for name,color in [('v8','#ae581e'),('gear_cap','#17679f')]:
        ax.plot(seconds,[s.speed_knots for s in forecast[name]],label=name,color=color,lw=1.4,ls='--' if name=='gear_cap' else '-')
    ax.set_ylabel('Ship speed (kn)');ax.legend(loc='lower right')
    ax.set_title('Ocean training: Schlieffen with recorded helm and engine orders')
    helm.step(seconds,[r['telegraph'] for r in rows],where='post',color='#005c59',label='Engine order')
    helm.step(seconds,[r['rudder_command'] for r in rows],where='post',color='#734399',label='Rudder order')
    helm.set_xlabel('Time from first sample (s)');helm.set_ylabel('Order');helm.set_yticks([-2,0,2,4]);helm.legend(loc='lower right',ncol=2)
    for axis in (ax,helm):axis.grid(alpha=.2)
    fig.savefig(folder/'turn-model-comparison.png',dpi=150);plt.close(fig)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('folder',type=Path)
    print(json.dumps(review(parser.parse_args().folder),indent=2))
