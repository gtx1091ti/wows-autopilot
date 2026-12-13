"""Offline only. Ablate errors using matched game observations. Future data are labels, not features."""
from pathlib import Path
import json,sys,math,argparse
from collections import defaultdict
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.replay_two_second_motion import records,pose,prediction,region_anchors,load_main_models
from wows_autopilot.structured_target_motion import short_motion_fit,SPEED_SCALE


def collect(reference):
    by_folder=defaultdict(dict)
    for row in reference['windows']:
        key=(row['target'],row['t'])
        assert key not in by_folder[row['capture']]
        by_folder[row['capture']][key]=row
    models=load_main_models(ROOT)
    for capture,window in by_folder.items():
        folder=ROOT/'evidence/telemetry/trials'/capture
        for key,track in records(folder).items():
            from bisect import bisect_left
            times=[v['game_clock'] for v in track]
            for i,t in enumerate(times):
                row=window.pop((key[-1],t),None)
                if row is None:continue
                h=row['h'];short=track[bisect_left(times,t-2):i+1]
                assert len(short)==row['samples'] and 0<=t-short[0]['game_clock']<=2
                cap=track[i]['model']['speed_cap_km_s']
                state=short_motion_fit(short,cap)
                state.pop('projection_origin_offset_km',None)  # before the correction under study
                j=bisect_left(times,t+h)
                f=(t+h-times[j-1])/(times[j]-times[j-1])
                future=pose(track[j-1])*(1-f)+pose(track[j])*f
                along=region_anchors(models[row['parameter_id']].dimensions)[row['part']][2]*.03/15
                centre=future[:2]-pose(track[i])[:2]
                actual=centre+along*np.array([math.sin(future[2]),math.cos(future[2])])
                yield row,short,state,along,actual,centre,future[2]
        if window:raise ValueError('missing historical samples')


def stats(array):
    return [round(float(x),3) for x in np.percentile(array,[50,95])]


def describe(rows):
    new=np.array([r['short'] for r in rows])
    along=np.array([r['diagnostic']['new_along'] for r in rows]);cross=np.array([r['diagnostic']['new_cross'] for r in rows])
    return dict(n=len(rows),battles=len({r['capture'] for r in rows}),baseline=stats(new),
        abs_along_m=stats(abs(along)),abs_cross_m=stats(abs(cross)),
        along_squared_fraction=float(along@along/(along@along+cross@cross)),
        **{k:stats([r['variants'][k] for r in rows]) for k in rows[0]['variants']})


def test_case(row,points,state,offset,actual,centre,future_heading):
    h=row['h'];res=prediction(state,h,offset,False)-actual
    if abs(np.linalg.norm(res)*1000-row['short'])>.001:raise ValueError('reference reproduction failed')
    tm=np.array([p['game_clock']-points[-1]['game_clock'] for p in points])
    xy=np.array([p['position_km'] for p in points])
    design=np.column_stack([np.ones(len(tm)),tm,.5*tm*tm]);c=np.linalg.lstsq(design,xy,rcond=None)[0]
    residual=c[0]-xy[-1]
    # All corrections here depend only on the last 2 s, the ship bound and the duration.
    vel=np.array(state['velocity_km_s']);v=np.linalg.norm(vel);direction=vel/max(v,1.e-9)
    omega=state['turn_rate_rad_s']
    delta=state['acceleration_evidence']['endpoint_speed_correction_knots']*SPEED_SCALE/(-tm.mean())
    def correction(tau):
        a=np.clip(delta,-v/tau,(state['speed_cap_km_s']-v)/tau)
        # A fading rate of change, integrated for the stated horizon.
        return direction*a*tau*(h-tau*(1-math.exp(-h/tau)))
    variants={}
    for name,q in [('anchor',residual),('anchor_half',residual*.5),
                   ('decay05',correction(.5)),('decay1',correction(1.)),('decay2',correction(2.)),
                   ('combined',residual*.5+correction(1.))]:
        variants[name]=float(np.linalg.norm(res+q)*1000)
    # Test continuing the observed longitudinal change only when it is larger
    # than the fit uncertainty and consistent across the two halves.
    acc=float(c[2]@direction)
    rms=float(np.std((xy-design@c)@direction))
    se=math.sqrt(np.linalg.inv(design.T@design)[2,2])*max(rms,.0003)
    def slope(mask):
        t=tm[mask];t=t-t.mean()
        return float((t@xy[mask])@direction/(t@t))
    u=tm<=tm.mean()
    consistent=(min(u.sum(),(~u).sum())>=3 and
                (slope(~u)-slope(u))*acc>0 and acc*delta>0)
    for limit in (1,2,3):
        robust=consistent and abs(acc)>=limit*se and abs(delta)>=.2*SPEED_SCALE
        adjustment=correction(1.) if robust else np.zeros(2)
        variants['significant'+str(limit)]=float(np.linalg.norm(res+adjustment+residual)*1000)
    row['consistent']=consistent;row['confidence_ratio']=abs(acc)/se
    # These two are diagnostics with post-event information, never candidate predictors.
    dc=state['heading_radians']+omega*h-future_heading
    row['anchor_rotation_error_m']=abs(2*offset*math.sin(dc*.5))*1000
    row['course_change_deg_s']=abs(row['diagnostic']['yaw_new']-row['diagnostic']['yaw_future'])
    row['speed_chord_gap_kn']=abs(row['diagnostic']['v_new']-row['diagnostic']['future_chord_kn'])
    row['variants']=variants


def groups(rows):
    return {
        'all':rows,
        'below3':[r for r in rows if r['h']<3],
        '3to5':[r for r in rows if 3<=r['h']<5],
        '5to7':[r for r in rows if 5<=r['h']<7],
        '7plus':[r for r in rows if r['h']>=7],
        'turn_change':[r for r in rows if r['course_change_deg_s']>=1],
        'turn_stable':[r for r in rows if r['course_change_deg_s']<1],
        'accelerating':[r for r in rows if r['change']=='accelerating'],
        'decelerating':[r for r in rows if r['change']=='decelerating'],
        'steady':[r for r in rows if r['change']=='steady'],
        'hard_turn':[r for r in rows if r['rotation']=='hard_turn'],
        'low':[r for r in rows if r['speed_band']=='0-10'],
        'fast':[r for r in rows if r['speed_band']=='30+'],
        'older':[r for r in rows if r['capture'].split('-')[-1][:8]<'20261210'],
        'host':[r for r in rows if '20261210T' in r['capture']],
        'vm':[r for r in rows if '20261212T' in r['capture']]}


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--reference',type=Path,default=ROOT/'output/wp-reports/two-second-result.json')
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    archive=json.loads(args.reference.read_bytes())
    for sample in collect(archive):test_case(*sample)
    cases=archive['windows']
    results={k:describe(v) for k,v in groups(cases).items() if v}
    for k,v in results.items():
        print(k,v['n'],*(v[name] for name in ('baseline','anchor','significant1','significant2','significant3')))
    tail=sorted(cases,key=lambda r:-r['short'])[:math.ceil(.05*len(cases))]
    diagnostic=dict(n=len(tail),abs_speed_vs_future_chord_over_3kn=sum(r['speed_chord_gap_kn']>3 for r in tail),
        yaw_rate_change_over_1_deg_s=sum(r['course_change_deg_s']>1 for r in tail),
        anchor_rotation_alone_m=stats([r['anchor_rotation_error_m'] for r in cases]))
    print(diagnostic)
    args.output.write_text(json.dumps(dict(groups=results,tail=diagnostic),indent=2),encoding='utf8')

