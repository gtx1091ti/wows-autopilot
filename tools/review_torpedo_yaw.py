"""Check Schlieffen HUD yaw against the measured centre of five in-game launches."""
import json
from math import atan2, cos, degrees, hypot, remainder, sin
from statistics import median
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIALS = ROOT / 'evidence/telemetry/trials'


def measure(capture, first_shot, launcher, reference):
    folder = TRIALS / ('torpedo-training-' + capture)
    path = folder / ('probe-full.jsonl' if capture == 'starboard-E' else 'observations.jsonl')
    with path.open('rb') as stream:
        frames = [json.loads(line) for line in stream]
    frame = json.loads((folder/reference).read_bytes()) if reference else frames[0]
    own = frame['own_ship']
    owner = own['status']['vehicle_id']
    heading = degrees(frame['components']['visible_entities'][str(own['uiId'])]['mapPosition']['yaw'])
    gun, = [r['data'] for r in frame['components']['global']['gun']
            if r['data']['type'] == 2 and r['data']['index'] == launcher]
    tracks = {}
    for f in frames:
        assert f['session'] == frame['session'] and f['battle_serial'] == frame['battle_serial']
        for torpedo in f['visible_torpedoes']:
            shot = torpedo['shotId']
            if torpedo['ownerId'] == owner and torpedo['ownerTeamId'] == own['teamId'] and first_shot <= shot < first_shot+4:
                tracks.setdefault((shot, torpedo['uiId']), []).append((f['game_clock'], torpedo['position']))
    assert len(tracks) == 4 and len({k[0] for k in tracks}) == 4
    directions = []
    trajectory_speeds = []
    # The 42 km Shards coordinate frame is independently bound in the water-path replay.
    conversions = frame['minimap_length_conversion']['samples']
    units = [v['minimap_length']*42/v['world_length_native'] for v in conversions]
    assert frame['components']['global']['battleInfo'][0]['data']['mapName'] == 'IDS_SPACES/23_SHARDS'
    assert units and all(abs(unit-.03)<1e-8 for unit in units)
    for (shot_id, _), points in sorted(tracks.items()):
        first, last = points[0][1], points[-1][1]
        dx = last['x'] - first['x']
        dn = last['z'] - first['z']
        assert dx*dx+dn*dn > 1
        directions.append(atan2(dx,dn))
        speeds = []
        for (ta, a), (tb, b) in zip(points, points[1:]):
            assert 0 < tb-ta <= 1
            speeds.append(hypot(b['x']-a['x'],b['z']-a['z'])*units[0]/(tb-ta))
        trajectory_speeds.append(dict(shot_id=shot_id, intervals=len(speeds),
            span_s=points[-1][0]-points[0][0], first_km_s=speeds[0], last_km_s=speeds[-1],
            median_km_s=median(speeds), min_km_s=min(speeds), max_km_s=max(speeds)))
    centre = degrees(atan2(sum(map(sin,directions)),sum(map(cos,directions)))) % 360
    yaw = degrees(gun['yaw']) % 360
    return dict(capture=capture, launcher=launcher, first_shot=first_shot,
                speed_observations=trajectory_speeds, reference_sequence=frame['sequence'], reference_before_click=bool(reference),
                own_heading_deg=heading, hud_yaw_deg=yaw, observed_centre_deg=centre,
                direct_error_deg=remainder(yaw-centre,360),
                hull_relative_error_deg=remainder(yaw+heading-centre,360))


if __name__ == '__main__':
    launches = [('starboard-B',1,1,None), ('port-C',5,0,'before-frame.json'),
                ('port-D',9,2,'second-before.json'), ('starboard-E',13,1,'right-before.json'),
                ('starboard-E',17,3,'second-before.json')]
    result = [measure(*case) for case in launches]
    print(json.dumps(result, indent=2))
