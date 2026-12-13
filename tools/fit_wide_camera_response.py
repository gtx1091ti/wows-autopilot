"""Fit wide-view response from completed isolated strokes on stationary targets."""
import json,hashlib,statistics,math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def main():
    samples=[];sources=[]
    for capture,run in [('static-aim-20261203T192937282093Z','continuous-camera'),
                        ('static-aim-20261203T195617471524Z','projection-check')]:
        folder=ROOT/'evidence/telemetry/trials'/capture
        payload=(folder/(run+'.jsonl')).read_bytes();frames_payload=(folder/'frames.jsonl').read_bytes()
        frames={r['sequence']:r for r in (json.loads(l) for l in frames_payload.splitlines())}
        rows=[json.loads(l) for l in payload.splitlines()]
        sources.append({'capture_id':capture,'run':run,'run_sha256':hashlib.sha256(payload).hexdigest(),
                        'frames_sha256':hashlib.sha256(frames_payload).hexdigest()})
        for a,b in zip(rows,rows[1:]):
            plan=a.get('trajectory') or {}
            if a.get('view_route')!='track_wide' or plan.get('state')!='trajectory_started' or plan['duration_seconds']>.4:continue
            if not a.get('projection') or not b.get('projection') or a['target_id']!=b['target_id']:continue
            if a['projection']['world_position_native']!=b['projection']['world_position_native']:continue
            fa=frames[a['sequence']];fb=frames[b['sequence']];elapsed=fb['game_clock']-fa['game_clock']
            if not plan['duration_seconds']+.05<=elapsed<=.65:continue
            ca=fa['components']['global']['camera'][0]['data'];cb=fb['components']['global']['camera'][0]['data']
            if ca['isBinocular'] or cb['isBinocular'] or ca.get('isAnimating') or cb.get('isAnimating'):continue
            if abs(ca['frustumAngle']-cb['frustumAngle'])>1e-8:continue
            stage=fa['components']['global']['stage'][0]['data'];f=stage['width']/2/math.tan(ca['frustumAngle']/2)
            pa=a['projection']['screen']['position'];pb=b['projection']['screen']['position']
            for i,axis in enumerate(('x','y')):
                counts=round(plan['base_displacement_counts'][i])
                if abs(counts)<10:continue
                center=stage['width' if axis=='x' else 'height']/2
                response=(math.atan((pa[axis]-center)/f)-math.atan((pb[axis]-center)/f))/counts
                if response<=0:continue
                samples.append({'capture_id':capture,'run':run,'before_frame':a['sequence'],'after_frame':b['sequence'],
                    'axis':axis,'counts':counts,'frustum_angle':ca['frustumAngle'],'radians_per_count':response,
                    'pixels_per_count':(pa[axis]-pb[axis])/counts})
    axes={}
    for axis in ('x','y'):
        selected=[s['radians_per_count'] for s in samples if s['axis']==axis]
        if len(selected)<2:raise ValueError('insufficient wide-response evidence')
        median=statistics.median(selected)
        axes[axis]={'radians_per_count':median,'samples':len(selected),
                    'median_absolute_deviation':statistics.median(abs(v-median) for v in selected)}
    report={'mode':'wide','build':'13699633','axes':axes,'samples':samples,'sources':sources,
        'source_strokes_live_recorded':True,'new_one_pass_acquisition_live_verified':False,
        'limitations':['Only observed wide FOV and settings; large-turn extrapolation still requires live verification.',
                       'Screen angles use a pinhole projection assumption; vertical view response has only two independent strokes.']}
    (ROOT/'output/wide-camera-response-calibration.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'axes':axes,'samples':samples},indent=2))

if __name__=='__main__':main()
