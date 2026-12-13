"""Diagnose timing between HUD speed and position-derived motion, offline only."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import numpy as np
from scipy.optimize import least_squares


def load(path):
    rows=[r for r in (json.loads(s) for s in path.read_text(encoding='utf8').splitlines()) if r['kind']=='sample']
    t=np.array([r['game_clock'] for r in rows]);t-=t[0]
    xy=np.array([[r['x_km'],r['north_km']] for r in rows]);v=np.array([r['speed_knots'] for r in rows])
    h=np.unwrap(np.radians([r['heading_degrees'] for r in rows]));middle=(h[1:]+h[:-1])*.5
    delta=np.diff(xy,axis=0);dt=np.diff(t);tm=(t[1:]+t[:-1])*.5
    signed=np.sign(delta[:,0]*np.sin(middle)+delta[:,1]*np.cos(middle))
    rate=np.linalg.norm(delta,axis=1)/dt*signed
    mask=(tm>3)&(tm<t[-1]-3)&(abs((v[1:]+v[:-1])*.5)>.5)
    native=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows])*.03
    mismatch=(xy-xy[0])-(native-native[0]);error=np.linalg.norm(mismatch,axis=1)*1000
    utc=np.array([datetime.fromisoformat(r['utc']).replace(tzinfo=timezone.utc).timestamp() for r in rows])
    return {'t':t,'v':v,'tm':tm[mask],'rate':rate[mask],
        'coordinate_crosscheck_max_m':float(error.max()),'utc_to_game_clock_ratio':float((utc[-1]-utc[0])/t[-1])}


def prediction(values,data):
    scale,offset,bias=values
    sampled=np.interp(data['tm']+offset,data['t'],data['v'])
    return (sampled+np.sign(sampled)*bias)*scale


def metrics(values,data):
    error=(prediction(values,data)-data['rate'])/.0026854
    return {'speed_equivalent_rmse_knots':float(np.sqrt(np.mean(error**2))),
            'speed_equivalent_p95_knots':float(np.percentile(abs(error),95)),
            'position_channel_crosscheck_max_m':data['coordinate_crosscheck_max_m'],
            'utc_to_game_clock_ratio':data['utc_to_game_clock_ratio']}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('training',type=Path);parser.add_argument('holdout',type=Path);args=parser.parse_args()
    train,test=load(args.training),load(args.holdout)
    fit=least_squares(lambda p:(prediction(p,train)-train['rate'])/.0026854,[.0026854,0,.05],
                      bounds=([.0024,-2,-.3],[.0031,2,.3]),loss='soft_l1',f_scale=.3)
    result={'training':str(args.training),'holdout':str(args.holdout),
        'parameters':dict(zip(('km_per_second_per_knot','hud_sample_time_offset_s','signed_speed_bias_knots'),map(float,fit.x))),
        'training_baseline':metrics([.0026854,0,0],train),'training_aligned':metrics(fit.x,train),
        'holdout_baseline':metrics([.0026854,0,0],test),'holdout_aligned':metrics(fit.x,test),
        'holdout_refitted':False,'runtime_deployed':False,
        'interpretation':'Positive offset means later HUD values best match the earlier position displacement in this diagnostic.',
        'limitations':['Uses future recorded HUD values to diagnose lag. It is not a causal live velocity estimator.',
                      'UI update timing, interpolation and quantization are not independently separated.']}
    Path('output/motion-observation-alignment.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))


if __name__=='__main__':main()
