"""Measure solid shoreline width on cross sections one to three source pixels inland."""
from pathlib import Path
import json
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter,map_coordinates
ROOT=Path(__file__).resolve().parents[1]
def main():
    p=ROOT/'output/wp-reports'
    source=json.loads((p/'WP6-Shards-site-screen.json').read_bytes())
    mask=np.asarray(Image.open(ROOT/'assets/maps/13699633/23_Shards/minimap.png').convert('RGBA'))[:,:,3]>127
    bind=next(x for x in json.loads((p/'C1-field-cache-bindings.json').read_bytes()) if x['map'].endswith('23_SHARDS'))
    with np.load(ROOT/bind['field']) as f:
        px=float(f['dx'])*2;dn=float(f['dn'])*2;left=float(f['x0']);top=float(f['n0'])
    gradient=np.gradient(gaussian_filter(mask.astype(float),1.0))
    rows=[]
    for c in source:
        x,n=c['nominal_xy'];point=np.array([(top-n)/dn-.5,(x-left)/px-.5])
        normal=np.array([map_coordinates(v,point[:,None],order=1)[0] for v in gradient])
        if np.linalg.norm(normal)<1e-9:continue
        normal/=np.linalg.norm(normal);tangent=np.array([normal[1],-normal[0]])
        widths=[]
        for depth in (1,2,3):
            center=point+normal*depth;offsets=np.arange(-20,20.01,.05)
            samples=map_coordinates(mask.astype(np.uint8),center[:,None]+tangent[:,None]*offsets,order=0)>0
            middle=np.argmin(abs(offsets))
            a=b=middle
            if samples[middle]:
                while a>0 and samples[a-1]:a-=1
                while b+1<len(samples) and samples[b+1]:b+=1
            widths.append(round(float(offsets[b]-offsets[a]+.05),2) if samples[middle] else None)
        rows.append(dict(hold=c['hold_s'],rudder=c['rudder'],point=c['nominal_xy'],widths_pixels=widths,
                         width_qualified=all(v is not None and v<=3 for v in widths[:2])))
    (p/'WP6-Shards-narrow-feature-screen.json').write_text(json.dumps(rows,indent=2))
    print(sum(r['width_qualified'] for r in rows),'of',len(rows))
    print(sorted([(r['hold'],r['widths_pixels']) for r in rows if all(x is not None for x in r['widths_pixels'])],key=lambda v:max(v[1][:2]))[:3])
if __name__=='__main__':main()
