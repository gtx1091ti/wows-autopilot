"""Align native height, HUD speed, fitted speed, warning levels and independent shorelines."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.measure_shards_contact_layers import measure
from wows_autopilot.collision_state import collision_danger_snapshot,warning_level

def review(folder):
    summary=json.loads((folder/'shore_contact-summary.json').read_bytes())
    if summary['capture_id']!=folder.name:raise ValueError('wrong archive identity')
    raw=[]
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
        for f in map(json.loads,fp):
            if f['probe_sampling']['capture_limits']['id']!=folder.name:raise ValueError('wrong sample')
            y=(f.get('own_ship',{}).get('position') or {}).get('y')
            raw.append(dict(seq=f['sequence'],t=f['game_clock'],y=y,level=warning_level(collision_danger_snapshot(f))))
    with (folder/'shore_contact.jsonl').open(encoding='utf8') as fp:
        samples={v['sequence']:v for v in map(json.loads,fp) if v['kind']=='sample'}
    confirm=summary.get('contact')
    yfirst=next((v for v in raw if isinstance(v['y'],(float,int)) and abs(v['y'])>1e-4 and
                (confirm is None or confirm['game_clock']-10<=v['t']<=confirm['game_clock']+2)),None)
    times={k:next((v for v in raw if v['level']==k),None) for k in (1,2,3,4)}
    layers={}
    for name,seq in [('y_onset',yfirst['seq'] if yfirst else None),('state4',times[4]['seq'] if times[4] else None),
                     ('confirmed',confirm['sequence'] if confirm else None)]:
        if seq is not None:layers[name]=measure(folder,seq)
    detail=[]
    if confirm:
        for v in raw:
            relative=v['t']-confirm['game_clock']
            if -4<=relative<=10:
                s=samples.get(v['seq'],{})
                detail.append(dict(**v,relative_s=relative,hud=s.get('speed_knots'),estimated=s.get('estimated_speed_knots'),
                                   gear=s.get('telegraph'),rudder=s.get('rudder_command')))
    return dict(capture=folder.name,frames=len(raw),warning_counts=dict(Counter(v['level'] for v in raw)),
                warning_firsts=times,y_onset=yfirst,confirm_clock=confirm['game_clock'] if confirm else None,
                clearances=layers,trace=detail)
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('folder',type=Path);a=parser.parse_args()
    result=review(a.folder);(a.folder/'aligned-impact.json').write_text(json.dumps(result,indent=2))
    print('frames',result['frames'],'warning_counts',result['warning_counts'])
    for k,layer in result['clearances'].items():print(k,layer['sequence'],layer['tips'])
