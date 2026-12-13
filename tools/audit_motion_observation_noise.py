"""Retrospective screen-coordinate and centre-track diagnostics. No run-time inputs."""
import json, math, sys
from pathlib import Path
from collections import defaultdict
from bisect import bisect_left
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.replay_two_second_motion import records, pose
from wows_autopilot.structured_target_motion import short_motion_fit, SPEED_SCALE, forecast_offset

DEST=ROOT/'output/wp-reports'


def measurement_map(folder):
    result={}
    with (folder/'director-training.jsonl').open('rb') as f:
        for line in f:
            if b'"kind": "aim"' not in line or not line.endswith(b'\n'):
                continue
            m=json.loads(line)['measurement']
            result[(m['target_ui_id'],m['observed_game_clock'])]=m
    return result


def summary(rows):
    out=dict(n=len(rows),battles=len({r['capture'] for r in rows}),
             targets=len({(r['capture'],r['uid']) for r in rows}))
    if not rows:return out
    for k in ('samples','gap','error','h','residual','radial','tangent','fit_along','fit_cross',
              'jitter_kn','yaw_repeats','view_calib','endpoint_delta','speed_kn','lateral_fraction','radial_fraction',
              'v1_gap','mean1_gap','full_gap','yaw_gap','centre1','centre3','centre5','yaw3','slip','yaw_rate',
              'delta1','accel_trend','accel_noise','yaw_fit_err','along_centre','across_centre','radial_share'):
        vals=[r[k] for r in rows if k in r]
        if vals:out[k]=[len(vals),*[round(float(a),4) for a in np.percentile(vals,[50,95])]]
    for k in ('accel_used','clamped','verified','reset','noisy_rates'):
        out[k]=sum(r[k] for r in rows)
    out['radial_energy']=round(sum(r['radial']**2 for r in rows)/sum(r['residual']**2 for r in rows),4)
    out['along_energy']=round(sum(r['fit_along']**2 for r in rows)/sum(r['residual']**2 for r in rows),4)
    return out


def compute(track, i, times, meta, uid, window):
    t=times[i]
    first=bisect_left(times,t-2)
    history=track[first:i+1]
    m=short_motion_fit(history,track[i]['model']['speed_cap_km_s'])
    if m is None or len(history)!=window.get('samples',len(history)):
        raise ValueError('cannot reproduce selected window')
    z=np.array(times[first:i+1])-t
    xy=np.array([p['position_km'] for p in history])
    a=np.array([p['heading_radians'] for p in history])
    measurements=[meta[uid,u] for u in times[first:i+1]]
    camera=np.array([[p['camera_center_native'][k]*.03 for k in (0,2)] for p in measurements])
    radial=xy-camera
    radial/=np.linalg.norm(radial,axis=1)[:,None]
    basis=np.column_stack([np.ones(len(z)),z,.5*z*z])
    coeff=np.linalg.lstsq(basis,xy,rcond=None)[0]
    r=(xy-basis@coeff)*1000
    along=np.array(m['velocity_km_s'])
    speed=np.linalg.norm(along)
    along/=max(1e-9,speed)
    def rms(x):return float(np.sqrt(np.mean(x*x)))
    step=np.diff(xy,axis=0)/np.diff(z)[:,None]
    vel=step@along/SPEED_SCALE
    omega=m['turn_rate_rad_s']
    mean_v=((z-z.mean())@xy)/sum((z-z.mean())**2)
    normmean=np.linalg.norm(mean_v)
    yaw_fit=a-a.mean()-(z-z.mean())*omega
    noise=float(np.sqrt(np.linalg.inv(basis.T@basis)[2,2]))*max(.0003,float(np.std(r@along))/1000)/SPEED_SCALE
    row=dict(capture=window['capture'],uid=uid,t=t,h=window['h'],error=window['error'],
        cold=window['cold'],band=window.get('speed_band'),samples=len(z),span=-z[0],gap=max(np.diff(z)),
        residual=m['fit_residual_game_m'],radial=rms((r*radial).sum(axis=1)),
        tangent=rms((r*radial[:,::-1]*[1,-1]).sum(axis=1)),fit_along=rms(r@along),fit_cross=rms(r@(along[::-1]*[1,-1])),
        jitter_kn=float(np.std(vel)),yaw_repeats=float(np.mean(np.diff(a)==0)),
        view_calib=max(x['calibration_error_ui_pixels'] for x in measurements),
        verified=all(x['source_update_times_verified'] for x in measurements),
        speed_kn=speed/SPEED_SCALE,yaw_rate=abs(math.degrees(omega)),
        yaw_fit_err=math.degrees(rms(yaw_fit)),accel_noise=noise,
        clamped=bool(abs(speed-m['speed_cap_km_s'])<1e-8),
        reset=bool(first==0 or (times[first]-times[first-1]>1)),
        slip=abs(math.degrees(math.remainder(math.atan2(*along)-a[-1],math.tau))) if speed>SPEED_SCALE else 0.,
        endpoint_delta=abs(speed-normmean)/SPEED_SCALE,
        accel_used=m['acceleration_evidence']['acceleration_supported'],
        accel_trend=abs(float(coeff[2]@along))/SPEED_SCALE,
        noisy_rates=bool(np.any(np.abs(vel-speed/SPEED_SCALE)>10)),
        radial_share=abs(float(along@radial[-1])))
    for horizon in (1,3,5,window['h']):
        j=bisect_left(times,t+horizon)
        if j>=len(track) or any(times[u]-times[u-1]>.35 for u in range(i+1,j+1)):continue
        f=(t+horizon-times[j-1])/(times[j]-times[j-1])
        actual=pose(track[j-1])*(1-f)+pose(track[j])*f
        d=actual[:2]-xy[-1]
        chord=np.linalg.norm(d)/horizon
        yaw_gap=abs(math.degrees((actual[2]-a[-1])/horizon-omega))
        diff=(np.array(forecast_offset(m,horizon))-d)*1000
        if horizon in (1,3,5):
            row['centre'+str(int(horizon))]=float(np.linalg.norm(diff))
        if horizon==1:
            row['v1_gap']=abs(speed-chord)/SPEED_SCALE
            row['mean1_gap']=abs(normmean-chord)/SPEED_SCALE
            row['delta1']=row['v1_gap']-row['mean1_gap']
        if horizon==3:row['yaw3']=yaw_gap*3
        if horizon==window['h']:
            row['full_gap']=abs(speed-chord)/SPEED_SCALE
            row['yaw_gap']=yaw_gap
            unit=d/max(np.linalg.norm(d),1.e-10)
            row['along_centre']=abs(float(diff@unit))
            row['across_centre']=abs(float(diff@(unit[::-1]*[1,-1])))
    return row


def main():
    allrows=defaultdict(dict)
    for name,cold in [('two-second-bounded',False),('trajectory-cold-bounded',True)]:
        for r in json.loads((DEST/(name+'.json')).read_bytes())['windows']:
            if cold and r['age']>2:continue
            uid=r['id' if cold else 'target']
            slot=allrows[r['capture']]
            assert (uid,r['t']) not in slot
            slot[uid,r['t']]=dict(r,cold=cold,error=r['corrected' if cold else 'short'])
    rows=[]
    for capture,windows in allrows.items():
        folder=ROOT/'evidence/telemetry/trials'/capture
        meta=measurement_map(folder)
        for key,track in records(folder).items():
            times=[v['game_clock'] for v in track]
            for i,t in enumerate(times):
                w=windows.pop((key[-1],t),None)
                if w:rows.append(compute(track,i,times,meta,key[-1],w))
        assert not windows
    assert max(r['span'] for r in rows)<=2 and len(rows)==2141
    primary=[r for r in rows if not r['cold']]
    groups={'all':primary,'cold':[r for r in rows if r['cold']],
            'slow':[r for r in primary if r['band']=='10-20'],
            'fast':[r for r in primary if r['band']=='30+'],
            'very_fast_turn':[r for r in primary if r['band']=='30+' and r['yaw_rate']>=2],
            'fast_straight':[r for r in primary if r['band']=='30+' and r['yaw_rate']<.5],
            'side':[r for r in primary if r['radial_share']<.25],
            'radial':[r for r in primary if r['radial_share']>.9]}
    output={name:summary(g) for name,g in groups.items()}
    print({name:g['n'] for name,g in output.items()})
    (DEST/'motion-noise-audit.json').write_text(json.dumps(dict(summary=output,rows=rows),allow_nan=False),encoding='utf8')


if __name__=='__main__':
    main()
