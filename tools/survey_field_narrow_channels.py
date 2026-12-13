"""Locate narrow water between distinct connected islands on source-bound game maps."""
import json,math
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.ndimage import label,distance_transform_edt
ROOT=Path(__file__).resolve().parents[1]

def survey(map_name,key):
    reports=ROOT/'output/wp-reports';info=next(e for e in json.loads((reports/'C1-field-cache-bindings.json').read_bytes()) if e['map']==map_name)
    with np.load(ROOT/info['field']) as f:
        x0,n0=float(f['x0']),float(f['n0']);dx,dn=2*float(f['dx']),2*float(f['dn']);w,h=float(f['width']),float(f['height'])
    mask=np.asarray(Image.open(ROOT/'assets/maps/13699633'/key/'minimap.png').convert('RGBA'))[:,:,3]>0
    land,n=label(mask,structure=np.ones((3,3)))
    d,nearest=distance_transform_edt(~mask,sampling=(dn,dx),return_indices=True);bank=land[tuple(nearest)]
    candidates={}
    for di,dj in ((1,0),(0,1)):
        endr=mask.shape[0]-di;endc=mask.shape[1]-dj
        a=bank[:endr,:endc];b=bank[di:,dj:];yy,xx=np.nonzero((a!=b)&(d[:endr,:endc]>=.7)&(d[:endr,:endc]<=1.15))
        for y,x in zip(yy,xx):
            u=np.array([x0+(x+.5)*dx,n0-(y+.5)*dn])
            if min(w/2-abs(u[0]),h/2-abs(u[1]))<3:continue
            ax=nearest[:,y,x];bx=nearest[:,y+di,x+dj]
            aa=np.array([x0+(ax[1]+.5)*dx,n0-(ax[0]+.5)*dn]);bb=np.array([x0+(bx[1]+.5)*dx,n0-(bx[0]+.5)*dn])
            width=float(np.linalg.norm(aa-bb))
            if not 1.4<=width<=2.3 or width<1.85*d[y,x]:continue
            ids=tuple(sorted((int(a[y,x]),int(b[y,x]))))
            candidates.setdefault(ids,[]).append((width,u,aa,bb))
    qualified=[]
    for ids,rows in candidates.items():
        centers=np.array([r[1] for r in rows])
        if len(centers)<7:continue
        center=centers.mean(axis=0);_,_,v=np.linalg.svd(centers-center,full_matrices=False)
        along=(centers-center)@v[0];extent=along.max()-along.min()
        # Confirm a continuous bottleneck: gaps along the sampled ridge cannot
        # exceed the diagonal of two source pixels.
        if extent<1 or np.diff(np.sort(along)).max()>2*np.hypot(dx,dn):continue
        width,u,aa,bb=min(rows,key=lambda r:np.linalg.norm(r[1]-center))
        qualified.append(dict(map=map_name,bank_ids=ids,center=u.tolist(),banks=[aa.tolist(),bb.tolist()],
                         measured_width_km=width,ridge_extent_km=extent,ridge_samples=len(rows),
                         principal_axis_en=v[0].tolist(),source_pixel_km=[dx,dn]))
    return sorted(qualified,key=lambda r:(-r['ridge_extent_km'],r['measured_width_km']))
if __name__=='__main__':
    all_sites=[]
    for key in ('22_tierra_del_fuego','23_Shards','18_NE_ice_islands','28_naval_mission'):
        opts=survey('IDS_SPACES/'+key.upper(),key)
        print(key,len(opts),[(round(r['measured_width_km'],2),round(r['ridge_extent_km'],2)) for r in opts[:2]])
        all_sites.extend(opts)
    (ROOT/'output/wp-reports/C1-real-narrow-channels.json').write_text(json.dumps(all_sites,indent=2))
