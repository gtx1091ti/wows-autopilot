"""Compress archived minimap contacts into a fixed split for navigation-only replay."""
import gzip
import json
from pathlib import Path
from math import degrees

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'output/wp-reports/navigation-map-frames.jsonl.gz'


def frames(folder):
    arena = json.loads((folder/'director-public-map.json').read_bytes())
    width,height = arena['widthKm'],arena['heightKm']
    with (folder/'director-frames.jsonl').open('rb') as source:
        for line in source:
            if not line.endswith(b'\n'):
                continue
            frame=json.loads(line)
            own=frame.get('own_ship') or {}
            if not frame.get('battle_started') or not own.get('alive') or own.get('teamId') is None:
                continue
            markers=frame.get('components',{}).get('visible_entities',{})
            ships=[]
            for s in frame.get('visible_ships',()):
                if not s.get('alive') or s.get('uiId')==own.get('uiId'):
                    continue
                marker=markers.get(str(s['uiId']),{}).get('mapPosition') or {}
                pos=marker.get('position') or {}
                pid=(s.get('parameter_binding') or {}).get('parameter_id')
                if None in (pid,pos.get('x'),pos.get('y'),marker.get('yaw')):
                    continue
                ships.append([s['uiId'],pid,s['teamId']==own['teamId'],
                              (pos['x']-.5)*width,(.5-pos['y'])*height,degrees(marker['yaw'])%360])
            yield [frame['sequence'],frame['game_clock'],ships]


def main():
    folders=sorted(f.parent for f in (ROOT/'evidence/telemetry/trials').glob('asymmetric-battle-*/director-frames.jsonl')
                   if (f.parent/'director-public-map.json').exists())
    with gzip.open(OUT,'wt',encoding='utf8') as fp:
        for folder in folders:
            data=dict(capture=folder.name,split='check' if folder.name>='asymmetric-battle-20261210' else 'study',
                      frames=list(frames(folder)))
            fp.write(json.dumps(data,separators=(',',':'),allow_nan=False)+'\n')
    print(len(folders),OUT.stat().st_size)


if __name__=='__main__':main()
