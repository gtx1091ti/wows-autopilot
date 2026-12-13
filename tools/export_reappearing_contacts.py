"""Retrospective navigation checks across contiguous recorded observation gaps."""
from collections import deque
from pathlib import Path
import math
import json

ROOT = Path(__file__).resolve().parents[1]
SCALE = .0026854


def extract(folder):
    arena = json.loads((folder/'director-public-map.json').read_bytes())
    width, height = arena['widthKm'], arena['heightKm']
    tracks, previous, context = {}, None, None
    with (folder/'director-frames.jsonl').open('rb') as source:
        for raw in source:
            if not raw.endswith(b'\n'):
                continue
            frame = json.loads(raw)
            if not frame.get('battle_started'):
                continue
            now = frame['game_clock']
            key = (frame['session'], frame.get('battle_serial'))
            if key != context or previous is None or not 0 < now-previous <= 1.25:
                tracks.clear()
            previous, context = now, key
            boat = frame.get('own_ship') or {}
            entities = frame.get('components', {}).get('visible_entities', {})

            def position(uid):
                data = entities.get(str(uid), {}).get('mapPosition') or {}
                pos = data.get('position') or {}
                if None in (data.get('yaw'), pos.get('x'), pos.get('y')):
                    return None
                return ((pos['x']-.5)*width, (.5-pos['y'])*height, math.degrees(data['yaw'])%360)

            own = position(boat.get('uiId'))
            if not own or not boat.get('alive') or boat.get('teamId') is None:
                tracks.clear()
                continue
            for raw_ship in frame.get('visible_ships', []):
                if raw_ship.get('teamId') == boat['teamId']:
                    continue
                uid = raw_ship['uiId']
                pid = (raw_ship.get('parameter_binding') or {}).get('parameter_id')
                pt = position(uid)
                if not raw_ship.get('alive') or not pid or not pt:
                    tracks.pop(uid, None)
                    continue
                history = tracks.setdefault(uid, deque())
                if history and (history[-1][2] != pid or now-history[-1][0] > 1.25):
                    elapsed = history[-1][0]-history[0][0]
                    start, end = history[0][1], history[-1][1]
                    age = now-history[-1][0]
                    if pid == history[-1][2] and elapsed >= 1.5 and age >= 2:
                        dx, dn = end[0]-start[0], end[1]-start[1]
                        h = math.radians(end[2])
                        speed = math.copysign(math.hypot(dx,dn)/elapsed/SCALE,
                                              dx*math.sin(h)+dn*math.cos(h))
                        yield dict(capture=folder.name, sequence=frame['sequence'], uid=uid, pid=pid,
                                   previous=end, actual=pt, own=own, speed=speed, age=age)
                    history.clear()
                history.append((now,pt,pid))
                while len(history)>2 and now-history[1][0]>3:
                    history.popleft()


if __name__ == '__main__':
    folders = sorted(f.parent for f in (ROOT/'evidence/telemetry/trials').glob(
        'asymmetric-battle-*/director-frames.jsonl') if (f.parent/'director-public-map.json').exists())
    events = [row for folder in folders for row in extract(folder)]
    out = ROOT/'output/wp-reports/reappearing-contacts.json'
    out.write_text(json.dumps(dict(scanned=len(folders), events=events), allow_nan=False), encoding='utf8')
    print(len(folders), len(events))

