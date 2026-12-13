"""Open-loop motion prediction against a separate straight-run recording.

No parameter fitting or state resets occur during this validation.
"""
import json,sys
from pathlib import Path
from math import hypot,sqrt
from datetime import datetime
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,step

fit=json.loads((ROOT/'output/motion-response-fit.json').read_text())
params=MotionParameters(**fit['parameters'])
samples=json.loads((ROOT/'evidence/telemetry/north-motion-samples.json').read_text())
first=samples[0];initial=first['position']
state=MotionState(initial['x']*.03,initial['z']*.03,180,first['speed_knots'],0,0)
rows=[]
for before,after in zip(samples,samples[1:]):
    duration=(datetime.fromisoformat(after['utc'])-datetime.fromisoformat(before['utc'])).total_seconds()
    if not 0<duration<3:raise RuntimeError('observation gap outside test scope')
    controls=Controls(before['telegraph'],0)
    while duration>1e-9:
        dt=min(.25,duration);state=step(state,controls,params,dt);duration-=dt
    actual=after['position']
    error=hypot(state.x-actual['x']*.03,state.north-actual['z']*.03)*1000
    rows.append({'sequence':after['sequence'],'position_error_m':error,
                 'speed_display_error_knots':state.speed_knots-after['speed_knots'],
                 'predicted_xz_km':[state.x,state.north],'actual_xz_km':[actual['x']*.03,actual['z']*.03]})
report={'source':'separate recorded straight quarter-speed run; not fitting input',
        'parameters_source':'output/motion-response-fit.json','sample_count':len(rows),
        'position_rmse_m':sqrt(sum(r['position_error_m']**2 for r in rows)/len(rows)),
        'max_position_error_m':max(r['position_error_m'] for r in rows),
        'endpoint_error_m':rows[-1]['position_error_m'],
        'speed_display_rmse_knots':sqrt(sum(r['speed_display_error_knots']**2 for r in rows)/len(rows)),
        'scope':'straight quarter-speed acceleration only; no steering/braking holdout',
        'full_control_verified':False,'rows':rows}
(ROOT/'output/motion-holdout-validation.json').write_text(json.dumps(report,indent=2))
print(json.dumps({k:v for k,v in report.items() if k!='rows'},indent=2))
