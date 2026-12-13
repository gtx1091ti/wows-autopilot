"""Compare observable Yamato contacts by training layout. Group repeated recordings by battle."""
from collections import defaultdict
import json
from math import hypot
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
trials = ROOT/'evidence/telemetry/trials'
sessions = defaultdict(dict)
for path in trials.glob('*/*frames.jsonl'):
    if path.name not in ('frames.jsonl','director-frames.jsonl') or path.parent.name.startswith('asymmetric'):
        continue
    with path.open('rb') as stream:
        for raw in stream:
            if not raw.endswith(b'\n'):
                continue
            f = json.loads(raw)
            own = f.get('own_ship') or {}
            if (own.get('parameter_binding') or {}).get('parameter_id') != 4074714928:
                continue
            components = f.get('components', {})
            infos = components.get('global', {}).get('battleInfo') or []
            if not infos or infos[0]['data'].get('battleType') != 'TrainingBattle':
                continue
            info = infos[0]['data']
            context = (info['mapName'], info['scenario'], f['session'], f['battle_serial'])
            t = f['game_clock']
            distances = []
            for ship in f.get('visible_ships', []):
                if (ship.get('parameter_binding') or {}).get('parameter_id') != 4276041424:
                    continue
                if ship['teamId'] == own['teamId'] or not ship.get('alive'):
                    continue
                data = components['visible_entities'].get(str(ship['uiId']), {})
                distance = (data.get('distance') or {}).get('distanceToShip')
                if type(distance) in (int,float) and distance > 0:
                    distances.append(distance)
            old = sessions[context].get(t)
            if old is None or distances and min(distances) < old[0]:
                sessions[context][t] = (min(distances) if distances else float('inf'),path.parent.name)
summary=[]
for (map_name,scenario,session,serial),frames in sessions.items():
    seen = [(t,d,source) for t,(d,source) in frames.items() if d<float('inf')]
    row = dict(map=map_name, scenario=scenario, session=session, serial=serial, observed_frames=len(frames),
               visible_frames=len(seen))
    if seen:
        t,d,source=min(seen,key=lambda v:v[1])
        row.update(first_seen_after_recording_s=min(v[0] for v in seen)-min(frames),
                   closest_km=d,closest_clock=t,closest_source=source,within_4km=any(v[1]<=4 for v in seen))
    summary.append(row)
dest=ROOT/'output/wp-reports/torpedo-training-map-review.json'
dest.write_text(json.dumps(summary,indent=2,allow_nan=False),encoding='utf8')
for layout in sorted({(r['map'],r['scenario']) for r in summary}):
    all_rows=[r for r in summary if (r['map'],r['scenario'])==layout]
    visible=[r for r in all_rows if r['visible_frames']]
    print(layout,'recorded contexts',len(all_rows),'visible',len(visible),'within 4km',sum(r['within_4km'] for r in visible),
          'nearest',min((r['closest_km'] for r in visible),default=None))
