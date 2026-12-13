"""Compare Schlieffen tip clearances at the recorded impact with two independent map layers."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.extract_arena_assets import Resources,GAME,BUILD,inflate,decode_terrain
from wows_autopilot.land_distance import field_cache_path,read_cached_field
from wows_autopilot.map_visualization import MapVisualizationAssets


def terrain_distance(mask,spacing,x,n):
    rows,cols=mask.shape
    px=x/spacing+cols/2
    py=rows/2-n/spacing
    distances=[]
    # Pixel boundaries are finite line segments. Horizontal/vertical endpoints
    # share the same corner indexing as the center-aligned registration.
    for iy,ix,horizontal in [(*np.nonzero(mask[1:]!=mask[:-1]),True),
                             (*np.nonzero(mask[:,1:]!=mask[:,:-1]),False)]:
        if horizontal:
            dx=np.maximum(np.maximum(ix-px,px-ix-1),0.);dy=iy+1-py
        else:
            dx=ix+1-px;dy=np.maximum(np.maximum(iy-py,py-iy-1),0.)
        if len(dx):distances.append(float(np.hypot(dx,dy).min())*spacing)
    return (-1 if mask[math.floor(py),math.floor(px)] else 1)*min(distances)


def measure(folder,sequence):
    actual=json.loads((folder/'actual-map.json').read_bytes())
    arena=actual['public_map']
    if arena['mapName']!='IDS_SPACES/23_SHARDS':raise ValueError('terrain registration is Shards-specific')
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
        frame=next(f for f in map(json.loads,fp) if f['sequence']==sequence)
    visual=MapVisualizationAssets(ROOT).resolve(arena['mapName'],frame=frame)
    w,h=arena['widthKm'],arena['heightKm']
    field=read_cached_field(field_cache_path(ROOT,visual,w,h))
    reg=json.loads((ROOT/'output/wp-reports/WP6-Shards-oblique-terrain.json').read_bytes())
    res=Resources(GAME,BUILD,'spaces_shards')
    path=next(n for n in res.files if n.endswith('/terrain.bin'))
    raw=inflate(res.read(path))
    if hashlib.sha256(raw).hexdigest()!=reg['terrain_sha256']:raise ValueError('terrain resource changed')
    grid=decode_terrain(raw);land=np.asarray(grid.heights).reshape(grid.height,grid.width)>0
    if reg['flip']:land=np.flipud(land)
    if w!=h or grid.height!=grid.width:raise ValueError('square registration required')
    spacing=w/(reg['scale']*grid.width)
    obs=frame['components']['visible_entities'][str(frame['own_ship']['uiId'])]['mapPosition']
    yaw=obs['yaw'];cx=(obs['position']['x']-.5)*w;cn=(.5-obs['position']['y'])*h
    tips={}
    for label,offset in [('bow',.28205),('stern',-.28205)]:
        x=cx+offset*math.sin(yaw);n=cn+offset*math.cos(yaw)
        tips[label]=dict(x=x,n=n,minimap_km=field.at(x,n),zero_height_km=terrain_distance(land,spacing,x,n),
                         proxy_km=min(math.hypot(x-c['x'],n-c['n'])-c['radiusKm'] for c in arena['obstacles']))
    return dict(sequence=sequence,game_clock=frame['game_clock'],map_identity=actual['receipt']['frozen_map_identity'],
                terrain_resource=path,terrain_sha256=reg['terrain_sha256'],registration_iou=reg['iou'],
                grid_spacing_km=spacing,tips=tips)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path);parser.add_argument('sequence',type=int);a=parser.parse_args()
    result=measure(a.folder,a.sequence)
    (a.folder/'contact-clearances-two-layers.json').write_text(json.dumps(result,indent=2))
    print(result)
