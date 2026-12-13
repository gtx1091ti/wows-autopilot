"""Check minimap extrapolation from a common stationary origin in controlled programs."""
import argparse
import json
from pathlib import Path
import numpy as np


def audit(path):
    records=list(map(json.loads,path.read_text(encoding='utf8').splitlines()))
    w,h=next(r['map_dimensions'] for r in records if r.get('kind')=='started')
    rows=[r for r in records if r.get('kind')=='sample']
    if any(rows[0][key] for key in ('speed_knots','rudder_command','telegraph')):
        raise ValueError('stationary origin required')
    t=np.asarray([r['game_clock'] for r in rows])
    if not np.all(np.diff(t)>0):raise ValueError('unordered samples')
    chart=np.asarray([[w*r['map_xy'][0],-h*r['map_xy'][1]] for r in rows])
    native=.03*np.asarray([[r['native_position']['x'],r['native_position']['z']] for r in rows])
    chart-=chart[0].copy();native-=native[0].copy()
    i=np.arange(2,len(t));i=i[(t[i]-t[i-1]<=1)&(t[i-1]-t[i-2]<=1)]
    velocity=(chart[i]-chart[i-2])/(t[i]-t[i-2])[:,None]
    heading=np.radians([rows[j]['heading_degrees'] for j in i])
    # Native backward-looking velocity is only used to label the evaluation groups.
    observed=(native[i]-native[i-2])/(t[i]-t[i-2])[:,None]
    longitudinal=(observed[:,0]*np.sin(heading)+observed[:,1]*np.cos(heading))/.0026854
    speed=np.linalg.norm(observed,axis=1)/.0026854
    groups={'near_stop':speed<=1,'astern':(longitudinal<0)&(speed>1),
            'slow_forward':(longitudinal>=0)&(speed>1)&(speed<=10),'forward_over_10':(longitudinal>=0)&(speed>10)}
    before=1000*np.linalg.norm(chart[i]-native[i],axis=1)
    after=1000*np.linalg.norm(chart[i]+.12*velocity-native[i],axis=1)
    return {k:np.column_stack([before[mask],after[mask]]) for k,mask in groups.items() if mask.any()}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('programs',nargs='+',type=Path)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    cases={str(p):audit(p) for p in args.programs}
    def stats(v):
        return dict(n=len(v),p50_m=np.median(v,axis=0).tolist(),p95_m=np.percentile(v,95,axis=0).tolist())
    summary={k:stats(np.concatenate([c[k] for c in cases.values() if k in c])) for k in sorted(set().union(*cases.values()))}
    args.output.write_text(json.dumps(dict(columns=['raw','causal_0.12s'],summary=summary,
        programs={p:{k:stats(v) for k,v in c.items()} for p,c in cases.items()}),indent=2),encoding='utf8')
    print(summary)
