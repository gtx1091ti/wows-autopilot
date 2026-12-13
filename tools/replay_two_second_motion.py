"""Causal, matched game replays: 2 s cold start vs the recorded full motion model.

The unit of comparison is the same ship, observation time, lead time and
longitudinal aim region. Future observations label error only. Never issue input.
"""
from bisect import bisect_left
from collections import Counter,defaultdict
from pathlib import Path
import argparse,json,sys,math
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.main_factory import load_main_models
from wows_autopilot.structured_target_motion import SPEED_SCALE,forecast_offset as displacement
from wows_autopilot.coarse_aim_points import region_anchors


def records(folder):
    identities={}
    with (folder/'director-frames.jsonl').open('rb') as fp:
        for line in fp:
            if not line.endswith(b'\n'):continue
            frame=json.loads(line)
            for r in frame.get('roster_parameters',()):
                pid=(r.get('binding') or {}).get('parameter_id')
                if pid:identities[r['ui_id']]=pid
            for r in frame.get('visible_ships',()):
                pid=(r.get('parameter_binding') or {}).get('parameter_id')
                if pid:identities[r['uiId']]=pid
            if len(identities)>=15:break
    groups=defaultdict(list);segment=0;previous=None
    with (folder/'director-training.jsonl').open('rb') as fp:
        for line in fp:
            if not line.endswith(b'\n'):continue
            if b'"kind": "shot_input"' in line:
                if json.loads(line).get('input_inserted'):previous=None
                continue
            if b'"kind": "aim"' not in line:continue
            e=json.loads(line);m=e['motion'];v=e['measurement'];lead=e['lead']
            t=v['observed_game_clock'];uid=v['target_ui_id']
            if uid!=m['target_id'] or uid!=lead['target_id']:raise ValueError('identity mismatch')
            identity=(*m['context'],uid)
            if previous!=identity:
                segment+=1;previous=identity
            key=(segment,*identity)
            rows=groups[key]
            if rows and t<=rows[-1]['game_clock']:continue
            x,_,n=v['position_native']
            yaw=m['heading_radians']
            if rows:yaw=rows[-1]['heading_radians']+(yaw-rows[-1]['heading_radians']+math.pi)%(2*math.pi)-math.pi
            rows.append(dict(position_km=(x*.03,n*.03),heading_radians=yaw,game_clock=t,sequence=len(rows)+1,
                model=m,h=lead['flight_time_s'],part=lead['aim_part'],pid=identities.get(uid),final=lead['final']))
    return groups


def pose(row):return np.array((*row['position_km'],row['heading_radians']))


def prediction(state,h,offset,final):
    h1=state['heading_radians']+state['turn_rate_rad_s']*h
    return np.array(displacement(state,h,final=final))+offset*np.array((math.sin(h1),math.cos(h1)))


def decompose(m,s,short,h,along,actual,centre,observed_heading_change):
    # Each swap changes one component at fixed observation, flight time and part.
    # These are diagnostics only; future observations never feed a prediction.
    v0=np.array(m['velocity_km_s']);v1=np.array(s['velocity_km_s'])
    a,b=np.linalg.norm(v0),np.linalg.norm(v1)
    h0,h1=m['turn_rate_rad_s'],s['turn_rate_rad_s']
    def fitted(v,omega):
        return prediction(dict(s,velocity_km_s=v,turn_rate_rad_s=omega),h,along,False)
    p0=fitted(v0,h0);p1=fitted(v1,h1)
    changes={'old_speed':v1*a/max(b,1.e-12),'old_course':v0*b/max(a,1.e-12)}
    t=np.array([q['game_clock']-short[-1]['game_clock'] for q in short])
    z=t-t.mean();pos=np.array([q['position_km'] for q in short])
    smooth=np.linalg.norm(z@pos/(z@z))
    changes['uncorrected_speed']=v1*smooth/max(b,1.e-12)
    swaps={k:float(np.linalg.norm(fitted(v,h1)-actual))*1000 for k,v in changes.items()}
    swaps['old_turn']=float(np.linalg.norm(fitted(v1,h0)-actual))*1000
    direction=centre/max(np.linalg.norm(centre),1.e-12)
    if np.linalg.norm(centre)<.001:
        direction=np.array((math.sin(s['heading_radians']),math.cos(s['heading_radians'])))
    lateral=np.array((direction[1],-direction[0]))
    for name,pred,state in (('old',p0,m),('new',p1,s)):
        delta=(pred-actual)*1000
        swaps[name+'_along']=float(delta@direction)
        swaps[name+'_cross']=float(delta@lateral)
        swaps[name+'_centre']=float(np.linalg.norm(np.array(displacement(state,h))-centre)*1000)
    speed_at_end=float(np.linalg.norm(centre)/h/SPEED_SCALE)
    swaps.update(v_old=float(a/SPEED_SCALE),v_new=float(b/SPEED_SCALE),
        v_mean_2s=float(smooth/SPEED_SCALE),future_chord_kn=speed_at_end,
        yaw_old=math.degrees(h0),yaw_new=math.degrees(h1),yaw_future=math.degrees(observed_heading_change)/h,
        measured_course_delta_deg=math.degrees(math.atan2(v1[0]*v0[1]-v1[1]*v0[0],v1@v0)),
        accel_correction_kn=s['acceleration_evidence']['endpoint_speed_correction_knots'],
        residual_m=s['fit_residual_game_m'])
    return swaps


def classify(rows):
    # Classification is shared by all estimators, uses past displacement only,
    # and never uses commanded throttle or hidden enemy information.
    t=np.array([p['game_clock'] for p in rows]);xy=np.array([p['position_km'] for p in rows])
    theta=np.array([p['heading_radians'] for p in rows])
    half=(t[-1]+t[0])/2
    def velocity(mask):
        tm=t[mask];dt=tm-tm.mean()
        return float(np.linalg.norm(dt@xy[mask]/(dt@dt))/SPEED_SCALE)
    earlier=velocity(t<=half);now=velocity(t>half)
    accel=(now-earlier)/(t[t>half].mean()-t[t<=half].mean())
    z=t-t.mean();turn=math.degrees(z@theta/(z@z))
    return dict(speed=now,acceleration=accel,turn=turn,
        speed_band='0-10' if now<10 else '10-20' if now<20 else '20-30' if now<30 else '30+',
        change='accelerating' if accel>=.3 else 'decelerating' if accel<=-.3 else 'steady',
        rotation='straight' if abs(turn)<.5 else 'turn' if abs(turn)<2 else 'hard_turn')


def run_case(folder,models,predictor):
    rows_out=[];skip=Counter();gaps=[];total=0;starts=[];misses=Counter()
    from wows_autopilot.structured_target_motion import short_motion_fit
    for key,track in records(folder).items():
        total+=len(track)
        # Replay cold acquisition independently of the counterfactual paired
        # windows. No reuse across target switches, shots or missing segments.
        start=0
        for stop in range(1,len(track)+1):
            if stop<len(track) and track[stop]['game_clock']-track[stop-1]['game_clock']<=1.:continue
            chunk=track[start:stop];start=stop
            if chunk[-1]['game_clock']-chunk[0]['game_clock']<2:continue
            begin=chunk[0]['game_clock'];eligible=None
            for idx,r in enumerate(chunk):
                if r['game_clock']-begin>2:break
                if short_motion_fit(chunk[:idx+1],r['model']['speed_cap_km_s']):
                    eligible=r['game_clock']-begin;break
            if eligible is None:
                early=[r for r in chunk if r['game_clock']-begin<=2.]
                if len(early)<10:reason='too_few_samples'
                elif early[-1]['game_clock']-begin<1.75:reason='insufficient_time_span'
                elif max(b['game_clock']-a['game_clock'] for a,b in zip(early,early[1:]))>.5:reason='gap'
                else:reason='fit_or_bounds'
                misses[reason]+=1
            starts.append(eligible)
        times=[r['game_clock'] for r in track]
        gaps.extend(b-a for a,b in zip(times,times[1:]) if 0<b-a<=1)
        last=-math.inf
        for i,row in enumerate(track):
            t=times[i];h=row['h'];m=row['model']
            if t-last<.25:continue
            if m.get('model_kind')!='full_quadratic_endpoint' or m['history_span_s']<4.5 or not .1<=h<=15:continue
            if row['pid'] not in models:skip['model']+=1;continue
            j=bisect_left(times,t+h)
            if j==len(track) or times[j]-times[j-1]>.35 or any(times[q]-times[q-1]>1 for q in range(i+1,j+1)):
                skip['future_unavailable']+=1;continue
            history=track[bisect_left(times,t-4.5):i+1]
            if len(history)<10 or t-history[0]['game_clock']<4 or any(b['game_clock']-a['game_clock']>1 for a,b in zip(history,history[1:])):
                skip['label_history']+=1;continue
            last=t
            short=track[bisect_left(times,t-2.):i+1]
            if len(short)<10 or t-short[0]['game_clock']<1.75 or max(b['game_clock']-a['game_clock'] for a,b in zip(short,short[1:]))>.5:
                skip['short_sampling']+=1;continue
            pred=predictor(short,m['speed_cap_km_s'],h)
            if not pred:skip['estimate_unavailable']+=1;continue
            f=(t+h-times[j-1])/(times[j]-times[j-1])
            future=pose(track[j-1])*(1-f)+pose(track[j])*f
            along=region_anchors(models[row['pid']].dimensions)[row['part']][2]*.03/15
            actual=future[:2]-pose(row)[:2]+along*np.array((math.sin(future[2]),math.cos(future[2])))
            errors={}
            for name,s in {'original':m,**pred}.items():
                # Compare ordinary preaim and acceleration-aware final estimates separately.
                for final in (False,True):
                    error=prediction(s,h,along,final)-actual
                    errors[name+('_final' if final else '')]=float(np.linalg.norm(error)*1000)
            if 'short' in pred:
                errors['diagnostic']=decompose(m,pred['short'],short,h,along,actual,future[:2]-pose(row)[:2],future[2]-pose(row)[2])
            rows_out.append(dict(capture=folder.name,target=key[-1],parameter_id=row['pid'],t=t,h=h,
                part=row['part'],samples=len(short),span=t-short[0]['game_clock'],
                **classify(history),**errors))
    return rows_out,dict(total=total,excluded=skip,paired=len(rows_out),
        hz=len(gaps)/sum(gaps) if gaps else None,cold_starts=starts,cold_misses=misses)


def pilot(rows,cap,h):
    tm=np.array([p['game_clock']-rows[-1]['game_clock'] for p in rows])
    z=tm-tm.mean();positions=np.array([p['position_km'] for p in rows])
    angles=np.array([p['heading_radians'] for p in rows])
    omega=float(z@angles/(z@z))
    v=z@positions/(z@z)
    if np.linalg.norm(v)>cap*1.1 or abs(omega)>.3:return None
    base=dict(velocity_km_s=v,turn_rate_rad_s=0.,heading_radians=angles[-1],
        speed_cap_km_s=cap,net_longitudinal_acceleration_km_s2=0.,acceleration_evidence={})
    a=-omega*tm.mean()
    v0=(v[0]*math.cos(a)+v[1]*math.sin(a),v[1]*math.cos(a)-v[0]*math.sin(a))
    return dict(linear=base,turnfit=dict(base,velocity_km_s=v0,turn_rate_rad_s=omega))


def summary(rows,methods):
    out={}
    for dimension,values in [('all',['all']),('speed_band',['0-10','10-20','20-30','30+']),
            ('change',['steady','accelerating','decelerating']),('rotation',['straight','turn','hard_turn']),
            ('compound',['turn_accelerating','turn_decelerating'])]:
        for label in values:
            if dimension=='compound':part=[r for r in rows if r['rotation']!='straight' and 'turn_'+r['change']==label]
            else:part=[r for r in rows if r.get(dimension,'all')==label]
            if not part:continue
            out[label]=dict(n=len(part),subjects=len({(r['capture'],r['target']) for r in part}),
                battles=len({r['capture'] for r in part}),
                **{name:[round(float(x),2) for x in np.percentile([r[name] for r in part],[50,95])] for name in methods})
    return out


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--folders',nargs='+',type=Path);ap.add_argument('--production',action='store_true')
    args=ap.parse_args()
    folders=args.folders or sorted(p.parent for p in (ROOT/'evidence/telemetry/trials').glob('asymmetric-battle-*/director-training.jsonl') if (p.parent/'director-frames.jsonl').is_file())
    methods=['original','linear','turnfit']
    predictor=pilot
    if args.production:
        from wows_autopilot.structured_target_motion import short_motion_fit
        def predictor(rows,cap,h):
            result=short_motion_fit(rows,cap)
            if result:return {'short':result}
        methods=['original','short']
    models=load_main_models(ROOT);cases={};windows=[]
    for folder in folders:
        rows,info=run_case(folder,models,predictor)
        cases[folder.name]=info;windows.extend(rows)
    metrics=methods+[k+'_final' for k in methods]
    groups={'all':summary(windows,metrics)}
    for label,filter_fn in [('older',lambda d:d<'20261210'),('host',lambda d:d=='20261210'),('vm',lambda d:d>'20261210')]:
        group=[r for r in windows if filter_fn(r['capture'].split('-')[-1][:8])]
        if group:groups[label]=summary(group,metrics)
    cold=[s for case in cases.values() for s in case['cold_starts']]
    complete=[s for s in cold if s is not None]
    reasons=Counter()
    for case in cases.values():reasons.update(case['cold_misses'])
    data=dict(cold=dict(spans=len(cold),within_two_seconds=len(complete),misses=reasons,
                  median_s=float(np.median(complete)) if complete else None,
                  p95_s=float(np.percentile(complete,95)) if complete else None),scope='Paired horizontal error in game metres, median and p95. Same point, time and horizon. Overlapping windows; observed manoeuvres, not hidden commands or hit outcomes.',
              groups=groups,captures=cases,windows=windows)
    args.output.write_text(json.dumps(data,indent=2,allow_nan=False),encoding='utf8')
    print(data['cold'])
    for label,r in groups['all'].items():
        print(label,r['n'],r['subjects'],*(r[k] for k in methods))

