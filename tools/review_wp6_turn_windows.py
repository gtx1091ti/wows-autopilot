"""Separate observed movement from commanded movement in the 123500 replay."""
import bisect
import json
import math
from collections import defaultdict
from statistics import median

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt

from audit_wp3_battle_speed import ROOT, comparison


def run():
    capture = 'asymmetric-battle-20261206T123500505983Z'
    folder = ROOT/'evidence/telemetry/trials'/capture
    arena = json.loads((folder/'director-public-map.json').read_bytes())
    mask_file = ROOT/'assets/maps/13699633/18_NE_ice_islands/minimap.png'
    assert arena['mapName'] == 'IDS_SPACES/18_NE_ICE_ISLANDS'
    mask = np.asarray(Image.open(mask_file).convert('RGBA'))[:,:,3] > 127
    heights, widths = mask.shape
    distance = distance_transform_edt(~mask,sampling=(arena['heightKm']/heights,arena['widthKm']/widths))
    frames = []
    with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            frame = json.loads(line)
            cruise = [entry['data'] for entry in frame['components']['global']['cruise'] if entry['data']['type']==0]
            assert len(cruise)==1
            vehicle = frame['components']['visible_entities'][str(frame['own_ship']['uiId'])]
            xy = vehicle['mapPosition']['position']
            frames.append(dict(seq=frame['sequence'], t=frame['game_clock'], hud=cruise[0]['value'],
                               gear=cruise[0]['state'], jammed=cruise[0]['jammed'],
                               raster_center_distance_km=distance[int(xy['y']*heights),int(xy['x']*widths)]))
    windows = []
    comparison(capture,defaultdict(list),windows)
    windows=[r for r in windows if r['tag']=='under10/2/steady']
    times = [row['t'] for row in frames]
    groups = defaultdict(list)
    for row in windows:
        part = frames[bisect.bisect_left(times,row['clock']):bisect.bisect_right(times,row['clock']+30)]
        speeds = [v['hud'] for v in part]
        if row['gear']==0:
            tag = 'neutral'
        elif row['gear']<0:
            tag = 'reverse'
        elif min(speeds)>7:
            tag = 'forward_above_7kn'
        elif max(map(abs,speeds))<1:
            tag = 'forward_below_1kn'
        else:
            tag = 'forward_transition'
        row['hud_group'] = tag
        groups[tag].append(row)
    stats = {}
    for name,group in groups.items():
        stats[name] = dict(n=len(group),**{k:median(r[k] for r in group) for k in
                           ('position_error_m','observed_chord_m','forecast_chord_m',
                            'observed_turn_deg','forecast_turn_deg')})
        if name=='forward_above_7kn':
            for source in ('observed','forecast'):
                stats[name][source+'_equivalent_radius_m'] = median(
                    r[source+'_chord_m']/(2*math.sin(math.radians(abs(r[source+'_turn_deg']))/2)) for r in group)
    result = dict(groups=stats,near_coast_frames=[v for v in frames if 500<=v['seq']<=535],
                  radius_definition='Circular-arc equivalent from chord and heading difference; moving windows only.',
                  thresholds='HUD over whole window. Regular HUD updates also lag native movement.',
                  pixel_size_km=[arena['widthKm']/widths,arena['heightKm']/heights], windows=windows)
    (ROOT/'output/wp-reports/WP6-low-speed-turn-windows.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(stats,indent=2))


if __name__=='__main__':
    run()
