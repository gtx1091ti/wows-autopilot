"""Metric candidate navigation grid. Terrain collision validation is separate."""
from dataclasses import dataclass
from heapq import heappop,heappush
from math import hypot,isfinite


@dataclass
class GridArena:
    blocked: object
    width_km: float
    height_km: float

    def __post_init__(self):
        if not all(isfinite(v) and v>0 for v in (self.width_km,self.height_km)):
            raise ValueError('positive calibrated map dimensions required')
        if len(self.blocked.shape)!=2 or min(self.blocked.shape)<2:
            raise ValueError('2D navigation grid required')

    def cell(self,point):
        x,y=point
        if not 0<=x<1 or not 0<=y<1:raise ValueError('point outside map')
        h,w=self.blocked.shape
        return int(y*h),int(x*w)

    def center(self,cell):
        h,w=self.blocked.shape
        return (cell[1]+.5)/w,(cell[0]+.5)/h

    def route(self,start,goal):
        source,target=self.cell(start),self.cell(goal)
        if self.blocked[source] or self.blocked[target]:
            return {'reachable':False,'reason':'endpoint in obstacle/clearance region'}
        h,w=self.blocked.shape;dx=self.width_km/w;dy=self.height_km/h
        distance=lambda a,b:hypot((a[1]-b[1])*dx,(a[0]-b[0])*dy)
        queue=[(distance(source,target),0,source)];cost={source:0};previous={}
        while queue:
            _,travel,current=heappop(queue)
            if travel>cost[current]:continue
            if current==target:
                path=[current]
                while path[-1]!=source:path.append(previous[path[-1]])
                path.reverse()
                return {'reachable':True,'distance_km':travel,'cells':path,
                        'waypoints_normalized':[self.center(c) for c in path],
                        'turning_dynamics_verified':False,'navigation_verified':False}
            row,col=current
            for dr,dc in ((-1,0),(1,0),(0,-1),(0,1),(-1,-1),(-1,1),(1,-1),(1,1)):
                nr,nc=row+dr,col+dc
                if not 0<=nr<h or not 0<=nc<w or self.blocked[nr,nc]:continue
                if dr and dc and (self.blocked[row,nc] or self.blocked[nr,col]):continue
                candidate=(nr,nc);new=travel+distance(current,candidate)
                if new<cost.get(candidate,float('inf')):
                    cost[candidate]=new;previous[candidate]=current
                    heappush(queue,(new+distance(candidate,target),new,candidate))
        return {'reachable':False,'reason':'no connected path in candidate grid'}
