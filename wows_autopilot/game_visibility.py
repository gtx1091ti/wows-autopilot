"""Read the same WoWS map columns and sampled display curve as the JS review.

For the final projected game point there is just one line. Walk its crossed
cells directly. No HUD flags, subprocess, or terrain data from a previous map.
"""
from .client_data import profile as client_profile
import base64
import hashlib
import json
import math
import zlib
from bisect import bisect_left
from pathlib import Path

import numpy as np

from .shell_path import scene_height


_COLUMN_OFFSET_M = 14.7


def _terrain_height(h):
    # Match ballistic_line.js. Median grid height minus the actual scene
    # collision height at 442 terrain impacts in build 13699633. Limit the
    # correction to the measured compression, preserving the near display.
    return min(h, scene_height(h) + _COLUMN_OFFSET_M)


class TerrainColumns:
    """The map binding is independent of the vessel and its ammunition."""
    def __init__(self, root, build):
        assets = client_profile.data_root(root)/'assets'
        self.build = str(build)
        self.maps = assets/'maps'/self.build
        self.spaces = {p.name.lower():p for p in self.maps.iterdir() if p.is_dir()}
        self.coasts = assets/'ballistics'/self.build/'coasts'
        self.key = self.grid = None
        self._validated_columns = None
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
        if not folder:
            self._validated_columns = None
            return
        path = folder/'terrain-columns.json'
        coast = self.coasts/(folder.name+'.json')

        def signature(file):
            st = file.stat()
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

        if not path.is_file():
            self._validated_columns = None
            return
        identity = (folder, signature(path), signature(coast) if coast.is_file() else None)
        # Re-solving a scale is not a new map. Never re-use an old validity
        # result: validate *this* frame's dimensions against the source.
        if self._validated_columns and self._validated_columns[0] == identity:
            _, dims, grid, lower, cell = self._validated_columns
            if any(not d or not math.isfinite(d) or abs(d-size)>.1
                   for d,size in zip(key[1:],dims)):
                self.reason = 'unverified_dimensions'
                return
            self.grid, self.lower, self.cell = grid, lower, cell
            self.reason = None
            return
        self._validated_columns = None
        m = json.loads(path.read_bytes())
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
        grid = np.frombuffer(raw,dtype='<u2').reshape(size,size)
        if coast.is_file():
            patch = json.loads(coast.read_bytes())
            if (patch['schema'] != 1 or patch['build'] != self.build or patch['space'] != m['space']
                    or patch['source'] != m['digest'] or not 0 < patch['count'] <= size*size):
                raise ValueError('incompatible shell shelf')
            payload = zlib.decompress(base64.b64decode(patch['heights'],validate=True))
            if hashlib.sha256(payload).hexdigest() != patch['digest']:
                raise ValueError('corrupt shell shelf')
            fitted = np.frombuffer(payload,dtype='<u2')
            mask = grid == 400
            if (len(fitted) != patch['count'] or len(fitted) != np.count_nonzero(mask)
                    or not fitted.min() or fitted.max() > 400):
                raise ValueError('invalid shell shelf')
            grid = grid.copy()
            grid[mask] = fitted
        self.grid = grid
        self.lower, self.cell = m['lowerKm'],m['cellKm']
        self._validated_columns = (identity, (m['widthKm'],m['heightKm']), grid, self.lower, self.cell)
        self.reason = None


class GameVisibility(TerrainColumns):
    def __init__(self, root, build, ammo_id=4171219760, *, own_parameter=None, development_round=None):
        from .fleet_weapons import arc_file, shell_type
        super().__init__(root, build)
        curve=ammo_id
        if development_round is not None and development_round.arc_id is not None:
            from .fixed_ammo import fixed_round
            base=fixed_round(own_parameter,ammo_id,root)
            curve=development_round.arc_id
            origin=fixed_round(own_parameter,curve,root)
            if not base or not origin or base!=development_round or origin.physics!=base.physics:
                raise ValueError('invalid alternate shell arc binding')
            filename=f'{curve}.json'
        else:
            if own_parameter is not None and not shell_type(own_parameter,ammo_id):
                raise ValueError('projectile does not belong to this ship')
            filename=arc_file(ammo_id)
        table = json.loads((Path(root)/'assets/ballistics'/client_profile.SCHEMA_BUILD/filename).read_bytes())
        table = table.get('by_ship',{}).get(str(own_parameter),table)
        if development_round is not None:
            physical=tuple(table['shell'][k] for k in ('speed_m_s','mass_kg','caliber_m','air_drag'))
            if not all(math.isclose(a,b,rel_tol=1e-6)for a,b in zip(physical,development_round.physics)):
                raise ValueError('different physical trajectory for fixed round')
        if not client_profile.calibrated(self.build,table['build']) or table['ammo_id'] != curve or not table.get('near_display'):
            raise ValueError('incompatible game curve profile')
        self.ranges = table['rangesKm']
        self.flight_seconds=table.get('flightSeconds',())
        self.physical_heights = table['heightsM']
        self.ammo_id = ammo_id
        self.mounts = {}
        file = Path(root)/'assets/fleet/muzzle-geometry.json'
        if file.is_file():
            data = json.loads(file.read_bytes())
            if data.get('schema') == 1 and client_profile.calibrated(self.build,data.get('build')):
                self.mounts = {k:v[str(ammo_id)] for k,v in data['ships'].items() if str(ammo_id) in v}
        self.heights = [[_terrain_height(h) for h in row] for row in table['heightsM']]

    def review_solution(self, world, origin, endpoint, hoop, aim_native):
        """The fired ray has a measured start and a hull endpoint above water.

        A projection onto the reticle alone cannot distinguish a closer piece
        of terrain on the same pixel. Check an observed short contact only if
        it lands on mapped land, in front of the target by more than a hull.
        """
        unit = world.native_unit_km
        eye = (hoop.get('gunPos') or {}).get('y')
        start_m = eye*unit*1000 if type(eye) in (int,float) and math.isfinite(eye) and eye>0 else None
        end_m = max(0., aim_native[1]*unit*1000)
        result = self.review(world,origin,endpoint,start_m=start_m,end_m=end_m)
        if self.grid is None or result.get('clear') is not True:
            return result
        hit = hoop.get('hitPos') or {}
        if not all(type(hit.get(k)) in (float,int) and math.isfinite(hit[k]) for k in ('x','y','z')):
            return result
        x,n = hit['x']*unit,hit['z']*unit
        dx,dn = x-origin[0],n-origin[1]
        distance = math.hypot(dx,dn)
        length = result['range_km']
        if distance < .01 or distance+.4 >= length or hit['y'] <= .02:
            return result
        ux,un = (endpoint[0]-origin[0])/length,(endpoint[1]-origin[1])/length
        if dx*ux+dn*un <= 0 or abs(dx*un-dn*ux) > self.cell:
            return result
        i,j = math.floor((x-self.lower)/self.cell),math.floor((n-self.lower)/self.cell)
        if 0<=i<self.grid.shape[1] and 0<=j<self.grid.shape[0] and self.grid[j,i]:
            ground_m = float(self.grid[j,i])*.3
            if hit['y']*unit*1000 <= ground_m:
                result.update(clear=False, short_land_contact_km=distance,contact_height_m=ground_m)
        return result

    def review_mounts(self, world, origin, endpoint, ready, parameter, ammo, result):
        """Check an imminent shot from the aligned guns, never grant a release.

        The client aiming reference may clear a crest that masks a stern gun.
        Take the most favourable tested line for each ready group. Only a
        complete, calibrated set may veto the current sight line.
        """
        spec = self.mounts.get(str(parameter))
        if (not spec or ammo != self.ammo_id or not ready or result.get('clear') is not True
                or result.get('clearance_m') is None or result.get('below_table')
                or result.get('start_m') is None):
            return result
        own = next((s for s in world.ships if s.own and s.alive), None)
        if own is None or own.parameter_id != parameter:
            return result
        if any(type(k) is not int or str(k) not in spec['origins'] for k in ready):
            return result
        h, speed = own.heading_degrees, world.speed_knots
        if not all(type(v) in (int,float) and math.isfinite(v) for v in (h,speed)):
            return result
        length = result['range_km']
        h = math.radians(h)
        forward = math.sin(h), math.cos(h)
        x,n = endpoint
        u,v = (x-origin[0])/length,(n-origin[1])/length
        # This is an optimistic crest check. Use the measured lateral
        # uncertainty and vertical dispersion as well as centreline shots.
        a,b = spec['horizontal_m']
        span = a+b*length
        a,b = spec['vertical_m']
        vertical = a+b*length
        advance = speed*spec['travel_m_per_kn']
        starboard = spec['starboard_m']
        checked = []
        for k in ready:
            shift, height = spec['origins'][str(k)]
            along = advance+shift
            bore = (origin[0]+.001*(forward[0]*along+forward[1]*starboard+u*spec['barrel_m']),
                    origin[1]+.001*(forward[1]*along-forward[0]*starboard+v*spec['barrel_m']))
            best = -math.inf
            # Sample the upper half of the dispersion ellipse. The
            # launch-position error applies in addition to the spread.
            for fraction in (0.,-.70710678,.70710678,-1.,1.):
                offset = (.001*math.copysign(span*abs(fraction)+spec['position_p90_m'],fraction)
                          if fraction else 0.)
                high = result['end_m']+vertical*math.sqrt(1.-fraction*fraction)
                ray = self.review(world,bore,(x+v*offset,n-u*offset),
                                  start_m=height+spec['height_p95_m'],end_m=high,physical=True)
                if ray.get('clear') is not False or ray.get('below_table') or ray.get('clearance_m') is None:
                    return result
                best = max(best,ray['clearance_m'])
            checked.append((k,best))
        if not checked:
            return result
        return dict(result,clear=False,reason='aligned_mounts_masked',
                    reference_clearance_m=result['clearance_m'],clearance_m=max(g for k,g in checked),
                    mount_upper_clearance_m=checked)

    def review(self, world, origin, endpoint, *, start_m=None, end_m=0., physical=False):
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
        table = self.physical_heights if physical else self.heights
        low,high = table[i-1],table[i]
        # Shift the tabulated curve by the difference of its endpoint chord.
        # Preserve its curvature, including the independently calibrated near range.
        rise = 0. if start_m is None else start_m-((1-w)*low[0]+w*high[0])
        def height(t):
            k = t*(len(low)-1)
            j = min(int(k),len(low)-2)
            v = k-j
            value = ((low[j]+(low[j+1]-low[j])*v)*(1-w)
                     +(high[j]+(high[j+1]-high[j])*v)*w + (1-t)*rise + t*end_m)
            return _terrain_height(value) if physical else value
        x0,y0,x1,y1 = ((v-self.lower)/self.cell for v in (a,b,x,y))
        size = self.grid.shape[0]
        if min(x0,y0,x1,y1)<0 or max(x0,y0,x1,y1)>=size:
            return dict(clear=None, reason='outside_grid')
        # The raw map stores samples, not solid columns. Match the JS
        # bilinear surface and split at profile knots as well as cell edges.
        smooth=min(x0,y0,x1,y1)>=.5 and max(x0,y0,x1,y1)<size-.5
        if smooth:
            x0,y0,x1,y1=(s-.5 for s in (x0,y0,x1,y1))
        cuts = [0.,1.]
        if smooth:cuts.extend(k/(len(low)-1) for k in range(1,len(low)-1))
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
            i,j=int(x0+t*dx),int(y0+t*dy)
            p=int(self.grid[j,i])
            if not smooth:
                if p:gap=min(gap,min(height(left),height(right))-p*.3)
                continue
            q=int(self.grid[j,i+1]);r=int(self.grid[j+1,i]);s=int(self.grid[j+1,i+1])
            if not (p or q or r or s):continue
            def ground(at):
                u,v=x0+at*dx-i,y0+at*dy-j
                return ((1-v)*((1-u)*p+u*q)+v*((1-u)*r+u*s))*.3
            # A coastal patch can have positive height between two
            # zero-height crossings. Include the limits at both crossings,
            # except for all-water edges and the shot's own water endpoints.
            if (not dx or not dy) and ground(t) <= 0:
                continue
            zl,zr=ground(left),ground(right)
            fl,fr=height(left)-zl,height(right)-zr
            if zl>0 or left>0:gap=min(gap,fl)
            if zr>0 or right<1:gap=min(gap,fr)
            # Check also the interior minimum of the quadratic difference.
            curve=-(p-q-r+s)*.3*dx*dy*(right-left)**2
            slope=fr-fl-curve
            if curve>0 and -2*curve<slope<0:
                at=left-(right-left)*slope/(2*curve)
                if ground(at)>0:gap=min(gap,fl-slope*slope/(4*curve))
        return dict(source='shell_arc_terrain_boxes',space=self.key[0],range_km=d,
                    clearance_m=gap if math.isfinite(gap) else None,clear=gap>0,
                    below_table=d<self.ranges[0],start_m=start_m,end_m=end_m)
