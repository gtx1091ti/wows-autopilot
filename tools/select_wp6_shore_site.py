"""Select a candidate game-training shore transect using public minimap and local height data."""
import hashlib,json,math,sys
from pathlib import Path
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.extract_arena_assets import Resources,GAME,BUILD,inflate,decode_terrain
def main():
    r=Resources(GAME,BUILD,'spaces_tierra_del_fuego');name=next(x for x in r.files if x.endswith('/terrain.bin'))
    raw=inflate(r.read(name));grid=decode_terrain(raw)
    height=np.flipud(np.asarray(grid.heights).reshape(grid.height,grid.width))
    image=ROOT/'assets/maps/13699633/22_tierra_del_fuego/minimap.png'
    mask=np.asarray(Image.open(image).convert('RGBA'))[:,:,3]>127
    f=ROOT/'evidence/telemetry/trials/island-host-smoke-20261207T003815Z'
    arena=json.loads((f/'actual-map.json').read_bytes())['public_map']
    start=json.loads((f/'spawn.json').read_bytes());spawn=[(start['map_xy'][0]-.5)*48,(.5-start['map_xy'][1])*48]
    def coords(p,n,frac):
        return np.clip(np.rint((np.array([p[0]/48,-p[1]/48])*frac+.5)*n-.5).astype(int),0,n-1)
    def value(layer,p,frac):
        x,y=coords(p,len(layer),frac);return layer[y,x]
    idx=coords
    def overlap(terrain,flip):
        b=np.flipud(terrain) if flip else terrain
        ix=np.rint((np.arange(len(mask))+.5-len(mask)/2)*len(b)/len(mask)*.8+(len(b)-1)/2).astype(int)
        sample=b[np.ix_(ix,ix)]>0;return np.sum(mask&sample)/np.sum(mask|sample)
    candidates=[]
    from scipy.ndimage import map_coordinates
    dist=np.arange(0,8.55,.015)
    for h in np.arange(125,236,.25):
        u=np.array([math.sin(math.radians(h)),math.cos(math.radians(h))])
        xy=np.array(spawn)[:,None]+u[:,None]*dist
        land=map_coordinates(mask.astype('uint8'),np.stack([(.5-xy[1]/48)*len(mask)-.5,(.5+xy[0]/48)*len(mask)-.5]),order=0)>0
        z=map_coordinates(height,np.stack([(.5-.8*xy[1]/48)*len(height)-.5,(.5+.8*xy[0]/48)*len(height)-.5]),order=1)
        if not np.any(land) or not np.any(z>0):continue
        i=np.argmax(land);j=np.argmax(z>0)
        if not (4<dist[i]<8.3 and abs(dist[i]-dist[j])<.12 and land[i:i+20].all() and (z[j:j+16]>0).all()):continue
        # Compare relative rise across 0.15 km each side; absolute terrain height units remain unverified.
        rise=float(z[j+10]-z[j-10])
        if rise<=0:continue
        candidates.append(dict(heading_deg=float(h),distance_km=float(dist[i]),land_xy=list(xy[:,i]),beyond_xy=list(xy[:,i+12]),terrain_land_disagreement_km=float(abs(dist[i]-dist[j])),relative_rise=rise))
    candidates.sort(key=lambda v:v['relative_rise'])
    (ROOT/'output/wp-reports/WP6-shore-transects.json').write_text(json.dumps(candidates,indent=2))
    report=dict(source=name,terrain_sha256=hashlib.sha256(raw).hexdigest(),minimap_sha256=hashlib.sha256(image.read_bytes()).hexdigest(),spawn=spawn,
        registration='flip vertical axis and use centered 0.80 grid crop; empirically matched to map image',land_iou=float(overlap(height,False)),
        reversed_iou=float(overlap(height,True)),n=len(candidates),selected=candidates[0] if candidates else None,
        median_relative_rise=float(np.median([c['relative_rise'] for c in candidates])) if candidates else None,verified_physical_slope=False)
    (ROOT/'output/wp-reports/WP6-shore-site.json').write_text(json.dumps(report,indent=2));print(report)
if __name__=='__main__':main()
