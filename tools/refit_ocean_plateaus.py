"""Offline secondary scoring of the recorded Ocean A schedule, no live inputs."""
import json
import math
import argparse
import sys
from pathlib import Path

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def slope(t,y):
    centered=t-t.mean()
    return float(centered@(y-y.mean())/(centered@centered))


def score(rows,stage,*,raw_rate=False):
    t=np.array([r['game_clock'] for r in rows])
    v=np.array([r['estimated_speed_knots'] for r in rows])
    hud=np.array([r['speed_knots'] for r in rows])
    head=np.rad2deg(np.unwrap(np.deg2rad([r['heading_degrees'] for r in rows])))
    if raw_rate:
        yaw=np.diff(head)/np.diff(t);mid=(t[1:]+t[:-1])/2
    else:
        # Retain A's observed three-second heading arc. Change only the trend
        # test; direct differences between adjacent frames are a sensitivity check.
        yaw=(head-np.interp(t-3,t,head))/3
        mid=t
    gear=stage['gear'];rudder=stage['rudder']
    valid=np.array([r['speed_source']=='five_point' and r['telegraph']==gear and r['rudder_command']==rudder
                    and abs(r['rudder_radians']/(math.pi/6)-rudder/2)<.025 for r in rows])
    xy=.03*np.array([(r['native_position']['x'],r['native_position']['z']) for r in rows])
    spans=[];begin=None
    for i,now in enumerate(t):
        lo=np.searchsorted(t,now-10)
        ok=False
        coverage=10 if raw_rate else 13
        start=max(0,np.searchsorted(t,now-coverage)-1)
        if now-t[0]>=coverage and i-lo>=2 and valid[start:i+1].all() and np.diff(t[start:i+1]).max()<=1.5:
            # Speed is a point sample; each angular rate belongs at its interval midpoint.
            pick=(mid>=now-10)&(mid<=now)
            ok=(abs(slope(t[lo:i+1],v[lo:i+1]))<.05 and abs(slope(mid[pick],yaw[pick]))<.02)
        if ok and begin is None:begin=i
        if not ok and begin is not None:spans.append((begin,i-1));begin=None
    if begin is not None:spans.append((begin,len(rows)-1))
    a,b=max(spans,key=lambda ab:t[ab[1]]-t[ab[0]],default=(0,0))
    stable=float(t[b]-t[a]);duration=t[-1]-t[0]
    tail=t>=t[-1]-10
    # Compare signed speeds, using exactly the same frames and the same time reference.
    diff=v[tail]-hud[tail]
    report=dict(stage=stage['stage'],gear=gear,rudder=rudder,stage_duration_s=duration,
        longest_stable_s=stable,passes=bool(stable>=(40 if rudder else 5)),number_of_runs=len(spans),
        hud_tail_kn=float(np.median(hud[tail])),position_tail_kn=float(np.median(v[tail])),
        median_paired_delta_kn=float(np.median(diff)),mean_paired_delta_kn=float(np.mean(diff)),
        tail_delta_range_kn=[float(min(diff)),float(max(diff))])
    if b>a:
        rotation=head[b]-head[a]
        arc=np.linalg.norm(np.diff(xy[a:b+1],axis=0),axis=1).sum()
        report.update(first_sequence=rows[a]['sequence'],last_sequence=rows[b]['sequence'],
                      speed_kn=float(np.median(v[a:b+1])),hud_kn=float(np.median(hud[a:b+1])),
                      angular_rate_deg_s=float(rotation/stable),
                      radius_km=float(arc/math.radians(abs(rotation))) if rudder and rotation else None)
    return report


def main(folder=None):
    later=folder is not None
    folder=folder or ROOT/'evidence/telemetry/trials/wp3-ocean-a-20261207T035333Z'
    path=folder/('turn_history_calibration.jsonl' if later else 'turn_calibration.jsonl')
    data=[json.loads(l) for l in path.open(encoding='utf8')]
    stages=[r for r in data if r['kind']=='turn_stage_completed']
    samples=[r for r in data if r['kind']=='sample']
    predictions={}
    if later:
        from tools.evaluate_motion_forecasts import load_history
        from wows_autopilot.motion_dynamics import ShipMotionModel
        cfg=json.loads((folder/'source-snapshot/output/controlled-motion-candidate-v8.json').read_bytes())
        _,observer,states,_,programs,_,_=load_history(path,cfg,True)
        model=ShipMotionModel(observer.parameters,cfg['parameters'])
        current=states[0]
        for i,row in enumerate(samples):
            predictions[row['sequence']]=current
            if i<len(programs):
                for ctrl,span in programs[i]:
                    while span>1e-9:
                        dt=min(.05,span);current=model.advance(current,ctrl,dt);span-=dt
    results=[]
    for stage in stages:
        rows=[r for r in samples if (r.get('heading_control') or {}).get('stage')==stage['stage']]
        result=score(rows,stage)
        result['adjacent_frame_yaw_sensitivity_s']=score(rows,stage,raw_rate=True)['longest_stable_s']
        if predictions and 'first_sequence' in result:
            trace=[predictions[r['sequence']] for r in rows if result['first_sequence']<=r['sequence']<=result['last_sequence']]
            rotation=sum((b.heading_deg-a.heading_deg+180)%360-180 for a,b in zip(trace,trace[1:]))
            distance=sum(math.hypot(b.x-a.x,b.north-a.north) for a,b in zip(trace,trace[1:]))
            result['v8']=dict(speed_kn=float(np.median([s.speed_knots for s in trace])),
                              angular_rate_deg_s=rotation/result['longest_stable_s'],
                              radius_km=distance/math.radians(abs(rotation)) if stage['rudder'] and rotation else None)
        results.append(result)
    report=dict(method='Trailing 10 game seconds; least-squares speed trend and observed yaw-rate trend using trailing 3 s unwrapped heading arcs. Adjacent-frame angular rates separately reported. No fit across stage boundaries, control mismatches or gaps. Duration starts at first qualifying endpoint. Six turns require 40 continuous seconds; straight segments require 5 s.',
                stages=results)
    destination=folder/'turn-history-plateaus.json' if later else ROOT/'output/wp-reports/WP6-A-10s-plateaus.json'
    destination.write_text(json.dumps(report,indent=2))
    for r in results:
        print(r['stage'],r['gear'],r['rudder'],round(r['longest_stable_s'],2),r['passes'],
              [round(r.get(k) or 0,3) for k in ('speed_kn','angular_rate_deg_s','radius_km','median_paired_delta_kn')])


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--a2-folder',type=Path)
    main(parser.parse_args().a2_folder)
