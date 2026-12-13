"""Compare bow/stern clearance against native displacement on the same bound shoreline field."""
import argparse
import json
from pathlib import Path

import numpy as np
from wp14_live_track_monitor import load_field


def audit(path):
    records=list(map(json.loads,path.read_text(encoding='utf8').splitlines()))
    header=next(r for r in records if r.get('kind')=='started')
    field=load_field(header['context'][3]);width,height=header['map_dimensions']
    if field is None or (width,height)!=(field.width,field.height):raise ValueError('missing matching map field')
    samples=[r for r in records if r.get('kind')=='sample']
    if any(samples[0][k] for k in ('speed_knots','telegraph','rudder_command')):raise ValueError('stationary origin required')
    chart=np.array([[(r['map_xy'][0]-.5)*width,(.5-r['map_xy'][1])*height] for r in samples])
    native=.03*np.array([[r['native_position']['x'],r['native_position']['z']] for r in samples])
    native+=chart[0]-native[0]
    times=np.array([r['game_clock'] for r in samples])
    groups={}
    for i in range(2,len(samples)):
        if not np.all((np.diff(times[i-2:i+1])>0)&(np.diff(times[i-2:i+1])<=1)):continue
        velocity=(chart[i]-chart[i-2])/(times[i]-times[i-2])
        heading=samples[i]['heading_degrees']
        reference=field.tips(*native[i],heading)
        raw=field.tips(*chart[i],heading);corrected=field.tips(*(chart[i]+.12*velocity),heading)
        for band,threshold in [('all',float('inf')),('within_1km',1.),('within_500m',.5)]:
            for tip in ('bow','stern'):
                if reference[tip]<=threshold:
                    groups.setdefault((band,tip),[]).append([1000*(v[tip]-reference[tip]) for v in (raw,corrected)])
    summary={}
    for (band,tip),rows in groups.items():
        a=np.asarray(rows)
        summary[band+'/'+tip]=dict(n=len(rows),abs_p50_m=np.median(abs(a),axis=0).tolist(),
            abs_p95_m=np.percentile(abs(a),95,axis=0).tolist(),optimistic_p95_m=np.percentile(np.maximum(0,a),95,axis=0).tolist(),
            worst_overestimate_m=np.max(np.maximum(0,a),axis=0).tolist())
    return dict(source=str(path),map=header['context'][3],summary=summary)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('programs',nargs='+',type=Path)
    ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    cases=[audit(p) for p in args.programs]
    args.output.write_text(json.dumps(dict(cases=cases,columns=['minimap','extrapolated_0.12s'],
        scope='Same observed heading and shoreline field for every comparison. Native translation anchored at initial stationary map position. Does not validate absolute shoreline or collision.'),indent=2),encoding='utf8')
    for c in cases:print(c['source'],c['summary'].get('within_500m/bow'),c['summary'].get('within_500m/stern'))
