"""Join A2 plateau measurements to observed conditions at each requested transition."""
import json
import math
from pathlib import Path
from statistics import median
import sys


def review(folder):
    path=folder/'turn_history_calibration.jsonl'
    records=[json.loads(l) for l in path.open(encoding='utf8')]
    samples=[r for r in records if r['kind']=='sample']
    scores=json.loads((folder/'turn-history-plateaus.json').read_bytes())['stages']
    plan=json.loads((folder/'plan.json').read_bytes())
    rows=[]
    for entry in plan['acceptance']['entries']:
        stage=entry['stage'];score=scores[stage]
        section=[r for r in samples if (r.get('heading_control') or {}).get('stage')==stage]
        if not section:continue
        start=section[0]
        before=[r for r in samples if start['game_clock']-10<=r['game_clock']<start['game_clock']]
        eng=next((r for r in records if r['kind']=='input' and r['sequence']>=start['sequence']
                  and r['sequence']<=section[-1]['sequence']),None)
        first=next((r for r in section if r['telegraph']==score['gear'] and r['rudder_command']==score['rudder']),None)
        physical=next((r for r in section if r['telegraph']==score['gear'] and abs(r['rudder_radians']/(math.pi/6)-score['rudder']/2)<.025),None)
        rows.append(dict(stage=stage,entry=entry['purpose'],first_frame=start['sequence'],
            entry_gear=start['telegraph'],entry_hud_kn=start['speed_knots'],entry_position_kn=start['estimated_speed_knots'],
            entry_rudder_order=start['rudder_command'],entry_rudder_deg=math.degrees(start['rudder_radians']),
            preceding_tail_hud_kn=median(r['speed_knots'] for r in before),
            preceding_tail_position_kn=median(r['estimated_speed_knots'] for r in before),
            first_command=eng,gear_and_helm_ack_frame=first['sequence'] if first else None,
            physical_full_helm_elapsed_s=physical['game_clock']-start['game_clock'] if physical else None,
            plateau=score))
    (folder/'turn-history-entries.json').write_text(json.dumps(rows,indent=2))
    return rows


if __name__=='__main__':
    for r in review(Path(sys.argv[1])):
        s=r['plateau']
        print(r['stage'],r['entry_hud_kn'],r['entry_rudder_deg'],
              s['passes'],s['longest_stable_s'],s.get('speed_kn'),s.get('v8'))
