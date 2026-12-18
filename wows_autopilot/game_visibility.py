"""Read the same WoWS map columns and sampled display curve as the JS review.

For the final projected game point there is just one line. Walk its crossed
cells directly. No HUD flags, subprocess, or terrain data from a previous map.
"""
import base64
import hashlib
import json
import math
import zlib
from bisect import bisect_left
from pathlib import Path

import numpy as np


class GameVisibility:
    def __init__(self, root, build, ammo_id=4171219760):
        from .fleet_weapons import arc_file
        assets = Path(root)/'assets'
        self.build = str(build)
        self.maps = assets/'maps'/self.build
        self.spaces = {p.name.lower():p for p in self.maps.iterdir() if p.is_dir()}
        table = json.loads((assets/'ballistics'/self.build/arc_file(ammo_id)).read_bytes())
        if table['build'] != self.build or table['ammo_id'] != ammo_id or not table.get('near_display'):
            raise ValueError('incompatible game curve profile')
        self.ranges = table['rangesKm']
        self.heights = table['heightsM']
        self.key = self.grid = None
        self.reason = 'unbound_map'

    def bind(self, world):
        key = (str(world.map_name or '').split('/')[-1].lower(),
               world.map_width_km, world.map_height_km)
        if key == self.key:
            return
        self.grid = None
        self.key = key
        self.reason = 'unknown_map'
        folder = self.spaces.get(key[0])
        if not folder or not (folder/'terrain-columns.json').is_file():
            return
        m = json.loads((folder/'terrain-columns.json').read_bytes())
        if (m['schema'] != 2 or m['space'] != folder.name or m['build'] != self.build or
                m['frame'] != 'centered_east_north_km' or m['rawPerUnit'] != .01):
            raise ValueError('incompatible game map')
        if any(not dim or not math.isfinite(dim) or abs(dim-m[k])>.1
               for dim,k in zip(key[1:],('widthKm','heightKm'))):
            self.reason = 'unverified_dimensions'
            return
        size = m['size']
        if not 0 < size <= 4096 or not 0 < m['cellKm'] < 1:
            raise ValueError('invalid map bounds')
        raw = zlib.decompress(base64.b64decode(m['data'], validate=True))
        if len(raw)!=size*size*2 or hashlib.sha256(raw).hexdigest()!=m['digest']:
            raise ValueError('game column checksum mismatch')
        self.grid = np.frombuffer(raw,dtype='<u2').reshape(size,size)
        self.lower, self.cell = m['lowerKm'],m['cellKm']
        self.reason = None

    def review(self, world, origin, endpoint):
        self.bind(world)
        if self.grid is None:
            return dict(clear=None, reason=self.reason)
        a,b = origin
        x,y = endpoint
        d = math.hypot(x-a,y-b)
        if not math.isfinite(d) or not 0 < d <= self.ranges[-1]:
            return dict(clear=None, reason='outside_curve')
        i = max(1,bisect_left(self.ranges,d))
        w = max(0.,(d-self.ranges[i-1])/(self.ranges[i]-self.ranges[i-1]))
        low,high = self.heights[i-1],self.heights[i]
        def height(t):
            k = t*(len(low)-1)
            j = min(int(k),len(low)-2)
            v = k-j
            return ((low[j]+(low[j+1]-low[j])*v)*(1-w)
                    +(high[j]+(high[j+1]-high[j])*v)*w)
        x0,y0,x1,y1 = ((v-self.lower)/self.cell for v in (a,b,x,y))
        size = self.grid.shape[0]
        if min(x0,y0,x1,y1)<0 or max(x0,y0,x1,y1)>=size:
            return dict(clear=None, reason='outside_grid')
        # A cell interval is bounded by consecutive vertical or horizontal
        # grid crossings. Its midpoint identifies the half-open cell.
        cuts = [0.,1.]
        for start,stop in ((x0,x1),(y0,y1)):
            lo,hi = sorted((start,stop))
            cuts.extend((k-start)/(stop-start) for k in range(int(lo)+1,math.ceil(hi)))
        cuts.sort()
        gap = math.inf
        dx,dy = x1-x0,y1-y0
        for left,right in zip(cuts,cuts[1:]):
            if right<=left:
                continue
            t = (left+right)*.5
            cell = self.grid[int(y0+t*dy),int(x0+t*dx)]
            if cell:
                gap = min(gap,min(height(left),height(right))-int(cell)*.01*30)
        return dict(source='shell_arc_terrain_boxes',space=self.key[0],range_km=d,
                    clearance_m=gap if math.isfinite(gap) else None,clear=gap>0,
                    below_table=d<self.ranges[0])
