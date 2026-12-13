"""Retrospective gate check; threshold tuning must not be called a blind test."""
import json,sys,hashlib,statistics
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.enemy_motion_history import EnemyMotionHistory
from wows_autopilot.longitudinal_evidence import assess_longitudinal_change


def main():
    source=ROOT/'evidence/telemetry/trials/moving-aim-20261204T061652224503Z/frames.jsonl'
    payload=source.read_bytes();baseline=json.loads((ROOT/'output/nominal-enemy-forecast-review.json').read_text())
    selected={r['frame']:r for r in baseline['windows']};builder=WorldBuilder();history=EnemyMotionHistory(window_seconds=6.)
    results=[]
    for line in payload.splitlines():
        f=json.loads(line);world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        target=next((s for s in world.ships if not s.own and s.alive),None)
        if target is None:continue
        history.update(world,target.entity_id)
        if world.sequence not in selected:continue
        observations=history.observations(world,target.entity_id)
        evidence=assess_longitudinal_change(observations)
        family='transition_penalty_025' if evidence['acceleration_supported'] else 'constant_turn'
        row=dict(frame=world.sequence,evidence=evidence,selected_family=family,
            errors_m={h:scores[family] for h,scores in selected[world.sequence]['errors_m'].items()})
        results.append(row);print(json.dumps(row),flush=True)
    aggregate={h:{'samples':len(results),'median_error_m':statistics.median(r['errors_m'][h] for r in results),
                  'maximum_error_m':max(r['errors_m'][h] for r in results)} for h in ('3','6')}
    report={'source_sha256':hashlib.sha256(payload).hexdigest(),'windows':results,'aggregate':aggregate,
        'retrospective_exploratory_evaluation':True,'fresh_live_validation_required':True,
        'future_positions_used_by_gate':False,'input_sent':False,'live_final_shots_verified':False}
    (ROOT/'output/acceleration-selection-review.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':main()
