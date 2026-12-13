"""Compare sourced formulas and discrete known upgrade configurations to recordings."""
import json,sys
from pathlib import Path
from math import hypot,sqrt
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState,advance
from wows_autopilot.gameparams import decode_parameters,plain

bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())['raw_ship']
params=decode_parameters((ROOT/'assets/parameters/13699633/GameParams.pickle').read_bytes())
upgrade=plain(params['PCM024_Engine_Mod_II'])['modifiers']
report={'source_commit':'538e63027a55f0d08212d985e62220043f44fe61','free_parameters_fitted':0,
        'configuration_identity_verified':False,'comparisons':[]}
for filename in ('north-full-response.json','north-full-right-holdout.json'):
    rows=json.loads((ROOT/'evidence/telemetry'/filename).read_text())['samples']
    acceleration=[r for r in rows if r['game_clock']-rows[0]['game_clock']<=20]
    # Initialize from the first confirmed STOP frame: prior forward power is
    # immediately cleared by the source formula's min(power, 0) rule.
    index=next(i for i,r in enumerate(rows) if r.get('phase')=='stop' and r['telegraph']==0)
    braking=rows[index:]
    for name,modifiers in [('base',{}),('PCM024_Engine_Mod_II',upgrade)]:
        p=PropulsionParameters.from_components(bundle['A_Hull'],bundle['A_Engine'],modifiers)
        for phase,segment in [('straight_acceleration',acceleration),('straight_stop',braking)]:
            state=PropulsionState(speed=segment[0]['speed'],previous_gear=segment[0]['telegraph'])
            errors=[];distance=0;predictions=[]
            for a,b in zip(segment,segment[1:]):
                state,travel=advance(state,a['telegraph'],p,b['game_clock']-a['game_clock']);distance+=travel
                errors.append(state.speed-b['speed'])
                predictions.append({'seconds':b['game_clock']-segment[0]['game_clock'],
                                    'predicted_knots':state.speed,'observed_knots':b['speed']})
            observed=sum(hypot(b['position']['x']-a['position']['x'],b['position']['z']-a['position']['z'])*.03 for a,b in zip(segment,segment[1:]))
            report['comparisons'].append({'recording':filename,'configuration_hypothesis':name,'phase':phase,
                'duration_seconds':segment[-1]['game_clock']-segment[0]['game_clock'],
                'speed_rmse_knots':sqrt(sum(e*e for e in errors)/len(errors)),
                'speed_max_error_knots':max(map(abs,errors)),
                'predicted_distance_m':distance*1000,'observed_distance_m':observed*1000,
                'distance_error_m':(distance-observed)*1000,'parameters':asdict(p),'predictions':predictions})
output=ROOT/'output/propulsion-formula-validation.json';output.write_text(json.dumps(report,indent=2))
print(json.dumps([{k:v for k,v in c.items() if k not in ('parameters','predictions')} for c in report['comparisons']],indent=2))
