"""Measure game-space shoreline-normal and tangential motion during passive grounded drift."""
from pathlib import Path
import json,math
import numpy as np
from scipy.ndimage import gaussian_filter,map_coordinates
from PIL import Image
root=Path(__file__).resolve().parents[1]
folder=root/'evidence/telemetry/trials/wp6-s3-shards-20261207T070622Z'
actual=json.loads((folder/'actual-map.json').read_bytes());rect=actual['report']['drawRect'];map_w=actual['public_map']['widthKm']
with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as f:
    samples=[]
    for r in map(json.loads,f):
        t=r['game_clock'];o=r['own_ship'];pos=o['position'];mp=r['components']['visible_entities'][str(o['uiId'])]['mapPosition']
        helm={x['data']['type']:x['data'] for x in r['components']['global']['cruise']}
        samples.append((t,pos['x'],pos['z'],r['world_units']['native_unit_meters'],mp,helm[0]['state'],helm[1]['state'],helm[0]['value']))
rows=[s for s in samples if samples[-1][0]-s[0]<=30]
assert all(s[5:7]==(0,0) for s in rows)
a,b=rows[0],rows[-1];dt=b[0]-a[0];vec=np.subtract(b[1:3],a[1:3])*b[3];mask=np.asarray(Image.open(root/'assets/maps/13699633/23_Shards/minimap.png').convert('RGBA'))[:,:,3]>127
from scipy.ndimage import distance_transform_edt
# Signed distance gradient at the bow remains defined away from opaque pixel boundaries.
signed=distance_transform_edt(~mask)-distance_transform_edt(mask)
angles=[]
for sigma in (1,2,3):
    gy,gx=np.gradient(gaussian_filter(signed,sigma))
    normals=[]
    for _,_,_,_,mp,*_ in rows:
        x=(mp['position']['x']-.5)*map_w+.28205*math.sin(mp['yaw']);n=(.5-mp['position']['y'])*map_w+.28205*math.cos(mp['yaw'])
        pix=np.array([[(.5-n/map_w-rect['y'])*mask.shape[0]/rect['height']-.5],[(.5+x/map_w-rect['x'])*mask.shape[1]/rect['width']-.5]])
        v=np.array([map_coordinates(gx,pix,order=1)[0],-map_coordinates(gy,pix,order=1)[0]])
        normals.append(v/np.linalg.norm(v))
    normal=np.mean(normals,axis=0);normal/=np.linalg.norm(normal)
    away=np.dot(vec,normal);cross=np.dot(vec,np.array([-normal[1],normal[0]]))
    angles.append(dict(smoothing_pixels=sigma,away_from_land_m=away,tangent_m=cross,angle_from_outward_normal_deg=math.degrees(math.atan2(abs(cross),away))))
report=dict(frames=len(rows),elapsed_s=dt,east_north_m=vec.tolist(),distance_m=np.linalg.norm(vec),hud_kn=b[-1],
            metric_speed_m_s=np.linalg.norm(vec)/dt,game_kn=np.linalg.norm(vec)/dt/2.6854,
            course_deg=math.degrees(math.atan2(*vec))%360,estimates=angles)
(folder/'neutral-drift-direction.json').write_text(json.dumps(report,indent=2));print(report)
