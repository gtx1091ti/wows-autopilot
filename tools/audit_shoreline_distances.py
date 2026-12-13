"""Bind each historical map separately and compare the two Schlieffen tip distances."""
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.land_distance import LandDistance
from wows_autopilot.map_visualization import MapVisualizationAssets


def audit(capture,cache):
    folder=ROOT/'evidence/telemetry/trials'/capture
    land_trial=capture.startswith('wp6-shore')
    arena=json.loads(((folder/'actual-map.json') if land_trial else (folder/'director-public-map.json')).read_bytes())
    if land_trial:arena=arena['public_map']
    width,height=arena['widthKm'],arena['heightKm']
    log=folder/('probe-journal-full.jsonl' if land_trial else 'director-frames.jsonl')
    distances=[];at_contact=None;second_contact=[];slow_ahead=[];resolver=MapVisualizationAssets(ROOT)
    with log.open(encoding='utf8') as stream:
        field=None
        for line in stream:
            f=json.loads(line)
            if field is None:
                assets=resolver.resolve(arena['mapName'],frame=f)
                image=assets['asset']['minimap'];rect=assets['drawRect']
                if not rect['available']:raise ValueError('unbound map crop')
                raw=Path(image['path']).read_bytes()
                if hashlib.sha256(raw).hexdigest()!=image['sha256']:raise ValueError('minimap source mismatch')
                key=(image['sha256'],width,height,*[rect[k] for k in ('x','y','width','height')])
                if key not in cache:
                    with Image.open(image['path']) as png:alpha=np.asarray(png.getchannel('A'))
                    cache[key]=LandDistance(alpha>0,rect,width,height),LandDistance(alpha>127,rect,width,height)
                field,solid=cache[key]
            own=f['own_ship'];entity=f['components']['visible_entities'].get(str(own['uiId']),{})
            p=entity.get('mapPosition')
            if not p or not p.get('position'):continue
            heading=p['yaw'];x=(p['position']['x']-.5)*width;n=(.5-p['position']['y'])*height
            tips={}
            for name,offset in [('bow',.28205),('stern',-.28205)]:
                xx=x+offset*math.sin(heading);nn=n+offset*math.cos(heading)
                if not(-width/2<=xx<=width/2 and -height/2<=nn<=height/2):break
                proxy=min(math.hypot(xx-o['x'],nn-o['n'])-o['radiusKm'] for o in arena['obstacles'])
                tips[name]=dict(proxy=proxy,field=field.at(xx,nn),solid=solid.at(xx,nn),x=xx,n=nn)
            if len(tips)!=2:continue
            near=min(t['field'] for t in tips.values());proxy=min(t['proxy'] for t in tips.values())
            distances.append((near,proxy))
            if land_trial and f['sequence']==650:at_contact=tips
            if '123500' in capture and 518<=f['sequence']<=531:
                second_contact.append(dict(sequence=f['sequence'],clock=f['game_clock'],tips=tips))
            if '110517' in capture:
                cruise=next((v['data'] for v in f['components']['global'].get('cruise',[]) if v['data']['type']==0),{})
                if near<=.15 and cruise.get('state',0)>0 and abs(cruise.get('value',100))<1:
                    slow_ahead.append(f['sequence'])
    values=np.array(distances);diff=(values[:,0]-values[:,1])*1000
    def stats(v):
        return dict(n=len(v),percentile_m=dict(zip(('min','p10','median','p90','max'),np.percentile(v,[0,10,50,90,100])))) if len(v) else dict(n=0)
    return dict(capture=capture,map=arena['mapName'],dimensions_km=[width,height],pixel_km=field.native_spacing,
                grid_spacing_km=[field.dx,field.dn],field_shape=field.field.shape,source_hash=image['sha256'],
                draw_rect=dict(zip(('x','y','width','height'),key[-4:])),frame650=at_contact,
                second_contact=second_contact,near_shore_slow_ahead_sequences=slow_ahead,
                all=stats(diff),field_within_1km=stats(diff[values[:,0]<=1]),
                proxy_negative_but_field_positive_frames=int(np.sum((values[:,1]<0)&(values[:,0]>0))))


if __name__=='__main__':
    captures=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']
    cache={};rows=[audit(c,cache) for c in ['wp6-shore-20261207T050132Z',*captures]]
    dest=ROOT/'output/wp-reports/land-distance-fields';dest.mkdir(exist_ok=True)
    for key,(field,_) in cache.items():
        np.savez_compressed(dest/(key[0][:12]+'.npz'),signed_distance_km=field.field,
                            x0=field.x0,n0=field.n0,dx=field.dx,dn=field.dn,width=field.width,height=field.height,source_sha256=key[0])
    (ROOT/'output/wp-reports/C1-land-distance.json').write_text(json.dumps(rows,indent=2))
    for r in rows:print(r['capture'],r['grid_spacing_km'],r['frame650'],r['field_within_1km'])
