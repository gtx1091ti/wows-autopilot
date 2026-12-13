"""Build candidate map routes from static terrain plus actual structured objectives."""
import json,sys,time,hashlib
from pathlib import Path
from math import ceil
from datetime import datetime,timezone
import numpy as np
import cv2
from PIL import Image,ImageDraw
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.arena_grid import GridArena

folder=ROOT/'assets/maps/13699633/15_NE_north'
meta=json.loads((folder/'manifest.json').read_text())['decoded_grid']
layout=json.loads((ROOT/'output/terrain-layout-15_NE_north.json').read_text())['top_candidates'][0]
scale=json.loads((ROOT/'output/north-stopped-scale.json').read_text())
if layout['layout']!='row_major_128_start1':raise RuntimeError('unreviewed layout')
n,t=meta['header_low16'],meta['header_high16']
grid=np.fromfile(folder/'heights.f32',dtype='<f4').reshape(n,t,n,t)[:,1:129,:,1:129].reshape(n*128,n*128)
grid=np.rot90(grid,layout['rotation_quarter_turns_ccw'])
if layout['flip_horizontal']:grid=np.fliplr(grid)
offset,size=layout['crop_offset'],layout['crop_size']
grid=grid[offset:offset+size,offset:offset+size]
art=np.asarray(Image.open(folder/'minimap.png'))
shore=art[:,:,3]>128
shore=cv2.resize(shore.astype('uint8'),(size,size),interpolation=cv2.INTER_NEAREST)>0
land=(grid>0)|shore
resolution=192
# AREA>0: a partially occupied cell is blocked, not averaged into traversable sea.
coarse=cv2.resize(land.astype('float32'),(resolution,resolution),interpolation=cv2.INTER_AREA)>0
clearance_km=.35  # conservative hull/shore uncertainty margin, not turning radius
radius=ceil(clearance_km/min(scale['width_km']/resolution,scale['height_km']/resolution))
kernel=np.ones((2*radius+1,2*radius+1),dtype='uint8')
blocked=cv2.dilate(coarse.astype('uint8'),kernel)>0
blocked[:radius,:]=True;blocked[-radius:,:]=True;blocked[:,:radius]=True;blocked[:,-radius:]=True
source=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
for attempt in range(5):
    try:frame=json.loads(source.read_text());break
    except json.JSONDecodeError:time.sleep(.05)
age=(datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
if not 0<=age<2 or not frame['battle_started']:raise RuntimeError('fresh active battle telemetry required')
if frame['game_version'].split(',')[-1]!='13699633':raise RuntimeError('static/runtime build mismatch')
info=frame['components']['global']['battleInfo'][0]['data']
if info['mapName']!='IDS_SPACES/15_NE_NORTH':raise RuntimeError('runtime map does not match grid')
own=frame['own_ship'];position=frame['components']['visible_entities'][str(own['uiId'])]['mapPosition']['position']
start=(position['x'],position['y'])
arena=GridArena(blocked,scale['width_km'],scale['height_km'])
routes=[]
for row in frame['components']['global']['capturePoint']:
    data=row['data'];point=data.get('map_position',{}).get('position')
    if not isinstance(point,dict) or 'x' not in point:continue
    goal=(point['x'],point['y'])
    routes.append({'label':data['label'],'goal':goal,'route':arena.route(start,goal)})
out=ROOT/'output/north-arena';out.mkdir(parents=True,exist_ok=True)
np.save(out/'blocked.npy',blocked)
np.save(out/'height-raw.npy',grid)
report={'build':'13699633','map':info['mapName'],'scenario':info['scenario'],
        'width_km':scale['width_km'],'height_km':scale['height_km'],'resolution':resolution,
        'clearance_km_requested':clearance_km,'clearance_cells':radius,
        'start':start,'routes':routes,'runtime_sequence':frame['sequence'],'runtime_utc':frame['utc'],
        'terrain_height_units_verified':False,'ship_draft_verified':False,'navigation_verified':False,
        'obstacle_sources':['decoded terrain raw height>0','minimap island alpha>128'],
        'not_covered':['non-terrain collision meshes','ballistic obstruction','turning dynamics','enemy threats']}
(out/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
canvas=Image.new('RGB',(760,760),'#122735');draw=ImageDraw.Draw(canvas)
mask=Image.fromarray(blocked.astype('uint8')*255).resize((760,760),Image.Resampling.NEAREST)
canvas.paste('#53616b',(0,0),mask);draw=ImageDraw.Draw(canvas)
colors=['#efbb5b','#75e4c5','#dd89d6']
for i,item in enumerate(routes):
    route=item['route']
    if route.get('reachable'):
        points=[(x*760,y*760) for x,y in route['waypoints_normalized']]
        if len(points)>1:draw.line(points,fill=colors[i%3],width=3)
    gx,gy=item['goal'];draw.text((gx*760+6,gy*760),item['label'],fill='white')
x,y=start;draw.ellipse((x*760-5,y*760-5,x*760+5,y*760+5),fill='white')
canvas.save(out/'routes.png')
print(json.dumps({'start':start,'routes':[{'label':r['label'],'reachable':r['route']['reachable'],
      'distance_km':r['route'].get('distance_km')} for r in routes],'navigation_verified':False},indent=2))
