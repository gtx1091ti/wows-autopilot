"""Synthetic moving-target query loop and genuine archived-data completeness check."""
import json,sys
from pathlib import Path
from math import hypot
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.aim_feedback import AimQuery,FeedbackConfig,AimFeedback,extract_query

def scenario(aim_latency):
    config=FeedbackConfig(10,2,1,aim_latency,0,12);loop=AimFeedback(config);hit=(0,10);rows=[]
    for i in range(10):
        now=i*.5;position=(now*.05,10)
        # Explicit synthetic query provider: 2 km/s, immediate static world aim.
        flight=hypot(*hit)/2
        query=AimQuery('synthetic',i,now,0,42,7,flight,(0,0),hit,True)
        prediction=lambda t,p=position:(p[0]+.05*t,p[1])
        result=loop.update(query,7,42,prediction,now);rows.append({'time':now,**result})
        hit=result.get('next_aim_position_km',hit)
        if 'next_aim_position_km' in result:loop.record_adjustment('synthetic',i,7,42)
        if result['state']=='geometric_candidate_converged':break
    return {'config':asdict(config),'rows':rows}

old=json.loads((ROOT/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
missing=extract_query(old,38489)
report={'game_inputs_sent':0,'live_verified':False,'synthetic_query_provider':True,
        'without_update_latency':scenario(0),'with_update_latency':scenario(.5),
        'archived_frame_completeness':missing,
        'limitations':['no live gunPos/hitPos/ammo binding yet','no pixel or gun-direction controller attached',
                       'geometric convergence does not validate armor hits, dispersion or weapon readiness']}
(ROOT/'output/aim-feedback-design.json').write_text(json.dumps(report,indent=2))
print(json.dumps({'without_latency_final':report['without_update_latency']['rows'][-1],
                  'with_latency_final':report['with_update_latency']['rows'][-1],'archived_completeness':missing},indent=2))
