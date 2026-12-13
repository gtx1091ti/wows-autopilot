"""Offline route geometry only: independent bound centerline for the original Shards endpoint."""
import heapq,json,math
from pathlib import Path
import numpy as np
from scipy.ndimage import map_coordinates

ROOT=Path(__file__).resolve().parents[1]

def run(margin=.65,grid=.20,step=.025):
    reports=ROOT/'output/wp-reports';bind=next(x for x in json.loads((reports/'C1-field-cache-bindings.json').read_bytes()) if x['map'].endswith('23_SHARDS'))
    route=json.loads((ROOT/'evidence/telemetry/trials/director-training-20261206T200802Z/shards-threequarter-v8-native-route.json').read_bytes())['binding']
    poly=np.asarray(route['route_centered_km']);start=poly[0];goal=poly[-1]
    with np.load(ROOT/bind['field']) as f:
        field=f['field'];x0,n0=float(f['x0']),float(f['n0']);dx,dn=float(f['dx']),float(f['dn'])
        w,h=float(f['width']),float(f['height'])
    uncertainty=.5*math.hypot(dx,dn)
    def clearance(p):
        coords=np.asarray(p).reshape(-1,2)
        g=map_coordinates(field,[(n0-coords[:,1])/dn,(coords[:,0]-x0)/dx],order=1)
        return np.minimum(g,np.minimum(w/2-np.abs(coords[:,0]),h/2-np.abs(coords[:,1])))
    def line_min(a,b):
        d=np.linalg.norm(b-a);steps=max(1,math.ceil(d/step))
        return float(min(clearance(np.linspace(a,b,steps+1))))-d/steps/2-uncertainty
    xs=np.arange(-w/2,w/2+grid/2,grid);ns=np.arange(-h/2,h/2+grid/2,grid)
    xx,nn=np.meshgrid(xs,ns,indexing='ij');g=clearance(np.stack([xx,nn],axis=-1)).reshape(xx.shape)
    water=g>=margin+math.sqrt(2)*grid/2+uncertainty
    def point(i):return np.array([xs[i[0]],ns[i[1]]])
    def nearest(p):
        ix,iy=np.unravel_index(np.argmin(np.where(water,(xx-p[0])**2+(nn-p[1])**2,np.inf)),xx.shape)
        if line_min(p,point((ix,iy)))<margin:raise ValueError('endpoint cannot be joined to grid')
        return ix,iy
    s,t=nearest(start),nearest(goal);cost={s:0.};parent={};queue=[(0.,0.,s)]
    while queue:
        _,dist,p=heapq.heappop(queue)
        if p==t:break
        if dist!=cost.get(p):continue
        for di,dj in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(1,-1),(-1,1),(-1,-1)):
            q=(p[0]+di,p[1]+dj)
            if not (0<=q[0]<len(xs) and 0<=q[1]<len(ns) and water[q]):continue
            d=dist+grid*math.hypot(di,dj)
            if d<cost.get(q,math.inf):
                cost[q]=d;parent[q]=p;heapq.heappush(queue,(d+grid*math.dist(q,t),d,q))
    if t not in cost:raise ValueError('no route at requested margin')
    path=[goal];p=t
    while p!=s:path.append(point(p));p=parent[p]
    path.extend([point(s),start]);path=path[::-1]
    i=0;out=[start]
    while i<len(path)-1:
        j=len(path)-1
        while j>i and line_min(path[i],path[j])<margin:j-=1
        if j==i:raise ValueError('unverified grid edge')
        out.append(path[j]);i=j
    result=dict(map=bind['map'],field_sha256=bind['sha256'],margin_km=margin,original_length_km=float(np.linalg.norm(np.diff(poly,axis=0),axis=1).sum()),
                length_km=sum(float(np.linalg.norm(b-a)) for a,b in zip(out,out[1:])),route_km=[a.tolist() for a in out],
                minimum_segment_lower_bound_km=min(line_min(a,b) for a,b in zip(out,out[1:])),end_clearance_km=float(clearance(goal)[0]),
                endpoint_offset_m=float(1000*np.linalg.norm(out[-1]-goal)),scope='geometry only, no live route or dynamics changed')
    (reports/'C1-field-original-Shards-route.json').write_text(json.dumps(result,indent=2))
    print(result['length_km'],result['minimum_segment_lower_bound_km'],result['endpoint_offset_m'])
if __name__=='__main__':run()
