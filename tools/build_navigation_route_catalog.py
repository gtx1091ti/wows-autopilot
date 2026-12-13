"""Draft varied training corridors from versioned minimap alpha, without game IO.

Routes are water-centerline drafts, not swept-hull or turn-feasible trajectories.
Actual training-frame crop/scale and maneuver feasibility must be bound before use.
"""
import hashlib
import argparse
import heapq
import json
from math import hypot
from pathlib import Path
import sys
import numpy as np
from PIL import Image
from scipy import ndimage
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[1]
CASES={
 '20_NE_two_brothers':('Two Brothers',[
  ('central_channel',[(.50,.33),(.50,.42),(.48,.50),(.50,.58),(.51,.68)]),
  ('west_weave',[(.22,.30),(.21,.43),(.22,.57),(.30,.65),(.42,.72)]),
  ('east_hook',[(.58,.30),(.68,.38),(.68,.55),(.62,.66),(.52,.69)])]),
 '08_NE_passage':('Strait',[
  ('west_slalom',[(.18,.28),(.20,.43),(.21,.53),(.23,.64),(.35,.71)]),
  ('central_zigzag',[(.40,.23),(.49,.38),(.49,.53),(.52,.66),(.48,.76)]),
  ('east_chicanes',[(.82,.28),(.77,.43),(.76,.58),(.72,.69),(.58,.74)])]),
 '23_Shards':('Shards',[
  ('middle_s_bends',[(.43,.24),(.57,.35),(.60,.46),(.48,.56),(.37,.61),(.42,.76)]),
  ('western_weave',[(.17,.43),(.32,.53),(.23,.65),(.38,.73),(.51,.79)]),
  ('eastern_descent',[(.82,.20),(.85,.38),(.78,.54),(.70,.69),(.62,.83)])])}


def astar(free,distance,start,goal,dx,dy):
    def estimate(p):return hypot((p[1]-goal[1])*dx,(p[0]-goal[0])*dy)
    queue=[(estimate(start),0.,start)];cost={start:0.};prior={};height,width=free.shape
    while queue:
        _,g,p=heapq.heappop(queue)
        if g!=cost.get(p):continue
        if p==goal:
            path=[p]
            while p in prior:p=prior[p];path.append(p)
            return path[::-1]
        for dr,dc in ((-1,0),(1,0),(0,-1),(0,1),(-1,-1),(-1,1),(1,-1),(1,1)):
            q=(p[0]+dr,p[1]+dc)
            if not(0<=q[0]<height and 0<=q[1]<width and free[q]):continue
            if dr and dc and (not free[p[0]+dr,p[1]] or not free[p[0],p[1]+dc]):continue
            candidate=g+hypot(dc*dx,dr*dy)*(1+.12/(float(distance[q])+.08))
            if candidate<cost.get(q,float('inf')):
                cost[q]=candidate;prior[q]=p;heapq.heappush(queue,(candidate+estimate(q),candidate,q))
    raise ValueError('requested gates are disconnected at the declared center clearance')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--center-clearance-km',type=float,default=.10)
    parser.add_argument('--output',type=Path,default=ROOT/'output/navigation-route-catalog')
    args=parser.parse_args()
    if not .1<=args.center_clearance_km<=1:raise ValueError('bounded center clearance required')
    table=json.loads((ROOT/'assets/maps/13699633/static-map-dimensions.json').read_text())['maps']
    output=args.output;output.mkdir(exist_ok=True)
    records=[];fig,axes=plt.subplots(1,3,figsize=(16,6))
    for ax,(name,(title,definitions)) in zip(axes,CASES.items()):
        folder=ROOT/'assets/maps/13699633'/name;path=folder/'minimap.png';im=Image.open(path).convert('RGBA')
        pixels=np.array(im);alpha=pixels[:,:,3]>0;grid=380
        # Any source land pixel blocks its coarsened grid cell.
        if alpha.shape!=(760,760):raise ValueError('reviewed 760px map source required')
        land=alpha.reshape(grid,2,grid,2).any(axis=(1,3));dims=table['spaces/'+name.lower()]
        width,height=dims['width_km'],dims['height_km'];dx,dy=width/grid,height/grid
        distance=ndimage.distance_transform_edt(np.pad(~land,1),sampling=(dy,dx))[1:-1,1:-1]
        half_diagonal=hypot(dx,dy)/2;minimum=args.center_clearance_km
        free=(~land)&(distance>minimum+half_diagonal)
        available=np.argwhere(free)
        def snap(point):
            wanted=np.array([point[1]*grid-.5,point[0]*grid-.5]);idx=np.argmin(((available-wanted)*[dy,dx])**2 @ np.ones(2))
            cell=tuple(map(int,available[idx]));offset=hypot((cell[1]+.5)/grid-point[0],(cell[0]+.5)/grid-point[1])
            if offset>.025:raise ValueError('gate falls too far into a blocked region')
            return cell
        rgba=pixels.astype(float)/255.;water=np.array([.06,.17,.23]);a=rgba[:,:,3,None]
        rgb=rgba[:,:,:3]*a+water*(1-a)
        ax.imshow(rgb,extent=(-width/2,width/2,-height/2,height/2),origin='upper')
        map_rows=[]
        for index,(route_id,gates) in enumerate(definitions):
            try:
                snapped=[snap(p) for p in gates];cells=[]
                for start,end in zip(snapped,snapped[1:]):
                    part=astar(free,distance,start,end,dx,dy);cells+=part if not cells else part[1:]
            except ValueError as error:
                map_rows.append({'id':route_id,'requested_image_gates':gates,'available':False,'reason':str(error),'execute':False})
                continue
            points=[{'x':(c+.5)*dx-width/2,'n':height/2-(r+.5)*dy} for r,c in cells]
            length=sum(hypot(b['x']-a['x'],b['n']-a['n']) for a,b in zip(points,points[1:]))
            clearance=min(float(distance[cell])-half_diagonal for cell in cells)
            assert all(free[cell] for cell in cells)
            item={'id':route_id,'available':True,'requested_image_gates':gates,'points_centered_km':points,'length_km':length,
                  'minimum_center_clearance_estimate_km':clearance,'heading_and_curvature_validated':False,
                  'swept_hull_clearance_validated':False,'live_crop_rebinding_required':True,'execute':False,
                  'variants':{'directions':['forward','reversed'],'entry_speeds_knots':[8.4,17,25.5],
                              'start_offsets_m':[-100,0,100],'variant_offsets_require_rechecking':True}}
            map_rows.append(item)
            ax.plot([p['x'] for p in points],[p['n'] for p in points],lw=1.6,label=route_id)
            ax.scatter(points[0]['x'],points[0]['n'],s=18)
        record={'map':name,'build':'13699633','width_km_nominal':width,'height_km_nominal':height,
                'source_image_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'grid':[grid,grid],
                'source':'client minimap alpha and versioned space.settings; nominal image coordinates before live crop',
                'center_clearance_requirement_km':minimum,'routes':map_rows}
        (output/(name+'.json')).write_text(json.dumps(record,indent=2))
        records.append({'map':name,'routes':[{'id':r['id'],'available':r['available'],'length_km':round(r.get('length_km',0),2),
                       'minimum_center_clearance_m':round(1000*r.get('minimum_center_clearance_estimate_km',0)),
                       'reason':r.get('reason')} for r in map_rows]})
        ax.set_title(f'{title} — {width:g} × {height:g} km (nominal)');ax.set_aspect('equal');ax.set_xlabel('East (km)');ax.set_ylabel('North (km)')
        ax.legend(loc='lower left',fontsize=7);ax.grid(alpha=.15)
    fig.suptitle('Training corridor drafts — centerlines only, not executable helm trajectories')
    fig.tight_layout();fig.savefig(output/'route-drafts.png',dpi=160)
    report={'maps':records,'base_routes':sum(len(r['routes']) for r in records),'available_routes':sum(r['available'] for m in records for r in m['routes']),'native_inputs':0,
            'physical_passability_proven':False,'next_gate':'bind current training crop, validate hull sweep and dynamics, then test low-speed passage'}
    (output/'index.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))


if __name__=='__main__':main()
