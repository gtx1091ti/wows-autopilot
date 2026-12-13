"""Describe causal entry features before considering any hidden-state rule."""
from pathlib import Path
import json
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.evaluate_motion_forecasts import load_history


def describe(folder,program,score_path):
    cfg=json.loads((folder/'source-snapshot/output/controlled-motion-candidate-v8.json').read_bytes())
    rows,_,states,_,_,_,times=load_history(folder/(program+'.jsonl'),cfg,True)
    report=json.loads(score_path.read_bytes());records=[]
    for score in report['stages']:
        if not(score['gear']==3 and score['rudder'] and score['passes']):continue
        i=next(i for i,r in enumerate(rows) if (r.get('heading_control') or {}).get('stage')==score['stage'])
        t=times[i];prior=[j for j in range(i+1) if t-times[j]<=5]
        vel=np.array([states[j].speed_knots for j in prior]);dt=times[prior]-t
        state=states[i]
        records.append(dict(capture=folder.name,stage=score['stage'],sequence=rows[i]['sequence'],
            features=dict(previous_gear=rows[i]['telegraph'],previous_rudder=rows[i]['rudder_command'],
                physical_fraction=state.rudder_fraction,estimated_speed_kn=state.speed_knots,
                preceding_speed_slope_kn_s=float(np.polyfit(dt,vel,1)[0]),yaw_rate_deg_s=state.yaw_rate_deg_s,
                model_engine_power=state.engine_power,model_downshift=state.engine_downshift,model_cruising=state.engine_cruising),
            outcome_only=dict(platform_kn=score['speed_kn'],duration_s=score['longest_stable_s'])))
    return records


if __name__=='__main__':
    trials=ROOT/'evidence/telemetry/trials'
    a=trials/'wp3-ocean-a-20261207T035333Z';a2=trials/'wp6-ocean-a2-20261207T043823Z'
    rows=describe(a,'turn_calibration',ROOT/'output/wp-reports/WP6-A-10s-plateaus.json')
    rows+=describe(a2,'turn_history_calibration',a2/'turn-history-plateaus.json')
    (ROOT/'output/wp-reports/WP6-turn-entry-features.json').write_text(json.dumps(rows,indent=2))
    for r in rows:
        f=r['features'];print(r['stage'],f['previous_gear'],round(f['physical_fraction'],3),
            round(f['preceding_speed_slope_kn_s'],3),f['model_downshift'],f['model_cruising'],round(r['outcome_only']['platform_kn'],2))
