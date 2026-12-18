"""Check opening countdown semantics from the same UI gun across consecutive training frames."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import statistics
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.fleet_weapons import battery,own_id,BUILD


def audit(path):
    initial={};edges={};residuals=[];binding=None;first=None;last_seq=None
    checksum=hashlib.sha256()
    with path.open('rb') as stream:
        for line in stream:
            f=json.loads(line);checksum.update(line)
            frame_id=(f.get('probe_sampling') or {}).get('capture_limits',{}).get('id')
            identity=(f['session'],f['battle_serial'],own_id(f),frame_id)
            if binding is None:
                binding=identity;first=f['game_clock']
                mounts=battery(own_id(f))['main']
            if binding!=identity or f['game_version'].split(',')[-1]!=BUILD or not f['battle_started']:
                raise ValueError('training context changed')
            if last_seq is not None and f['sequence']!=last_seq+1:raise ValueError('frame gap')
            last_seq=f['sequence']
            guns=[r for r in f['components']['global']['gun']if r['data']['type']==0]
            if sorted(g['data']['index'] for g in guns)!=list(range(len(mounts))):
                raise ValueError('incomplete gun bank')
            for row in guns:
                data=row['data'];idx=data['index'];stamp=f['game_clock']
                if idx in edges:continue
                if (data['id']!=idx<<8 or [data['x'],data['y']]!=mounts[idx]['position']):
                    raise ValueError('mismatched turret identity')
                raw=data['reload_progress']
                if (raw['entity_id']!=row['entity_id'] or raw['gun_id']!=data['id']
                        or raw['binding']!='same_main_gun_ui_entity'):raise ValueError('foreign progress')
                p=raw['progress']
                if p['min']!=0 or not 0<=p['value']<=p['max'] or p['max']<=0:raise ValueError('invalid interval')
                if data['state']==3:
                    predicted=stamp+p['max']-p['value']
                    if idx not in initial:initial[idx]=(row['entity_id'],predicted,p['max'])
                    entity,t0,maximum=initial[idx]
                    if entity!=row['entity_id'] or abs(p['max']-maximum)>1e-5:raise ValueError('gun or duration changed')
                    residuals.append(abs(predicted-t0))
                elif data['state']==1 and idx in initial and row['entity_id']==initial[idx][0]:
                    edges[idx]=stamp-initial[idx][1]
                else:raise ValueError('unsupported reload observation')
            if len(edges)==len(mounts):break
    if len(edges)!=len(mounts) or max(map(abs,edges.values()))>.75 or max(residuals)>.55:
        raise ValueError('countdown not corroborated '+str((edges,max(residuals,default=None))))
    return dict(build=BUILD,own_parameter_id=binding[2],semantics='same_main_gun_progress_max_minus_value',
        seconds_per_unit=1.,live_verified=True,evidence_path='assets/fleet/reload.json#'+str(binding[2]),
        capture_id=binding[-1],source_prefix_sha256=checksum.hexdigest(),last_frame=last_seq,
        maximum_countdown_drift_s=round(max(residuals),6),ready_edge_error_s=[round(edges[i],6) for i in sorted(edges)],
        duration_s=initial[0][2],verified_ready_edges=len(edges),
        scope='Training opening countdown only. Requires current READY and alignment for release.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('sources',nargs='+',type=Path);ap.add_argument('--out',type=Path)
    args=ap.parse_args();result={}
    for p in args.sources:
        row=audit(p)
        print(row['own_parameter_id'],row['duration_s'],row['ready_edge_error_s'],row['maximum_countdown_drift_s'])
        result[str(row['own_parameter_id'])]=row
    if args.out:args.out.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n',encoding='utf8')
