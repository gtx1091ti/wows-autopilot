"""Paired v8 and WP6-T runs from the same frames, controls and scored windows."""
import json
from collections import defaultdict
from statistics import median

from audit_wp3_battle_speed import ROOT, comparison, load_shared_motion
from wows_autopilot.motion_dynamics import ShipMotionModel


def run():
    base,_=load_shared_motion(ROOT)
    candidate=ShipMotionModel(base.parameters,dict(base.kinematics,turn_drag_gear_cap=True))
    captures=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']
    movement=json.loads((ROOT/'output/wp-reports/WP6-low-speed-turn-windows.json').read_bytes())
    moving={r['sequence'] for r in movement['windows'] if r['hud_group']=='forward_above_7kn'}
    results={}
    for name,model in [('v8',base),('gear_cap',candidate)]:
        groups=defaultdict(list);turns=[]
        for capture in captures:
            comparison(capture,groups,turns,candidate_model=model)
        conditions={'high_gear3':[r for r in turns if r['tag'].startswith('over20') and r['gear']==3],
                    'high_gear4':[r for r in turns if r['tag'].startswith('over20') and r['gear']==4],
                    'low_moving':[r for r in turns if r['capture']==captures[-1] and r['sequence'] in moving]}
        results[name]=dict(turns={k:dict(n=len(rows),median_m=median(r['position_error_m'] for r in rows))
                                  for k,rows in conditions.items()},
                           strata={k:dict(n=len(pairs),median_m=median(r[1] for r in pairs)) for k,pairs in groups.items()},
                           total=sum(map(len,groups.values())))
    report=ROOT/'output/wp-reports/WP6-T-paired.json'
    report.write_text(json.dumps(results,indent=2))
    print([(k,v['turns'],v['total']) for k,v in results.items()])


if __name__=='__main__':
    run()
