"""WoWS observation-only: terrain, water and a candidate moving ship envelope.

The caller can supply any predicted helm path through pose_at(seconds).
No firing, navigation or dodge decision is made by this module.
"""
from __future__ import annotations
import base64
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import zlib

import numpy as np

from .game_visibility import TerrainColumns
from .artillery_packets import BUILD
from .shell_path import ShellPath, PathPoint, TIME_SCALE, scene_height

# The longest observed post-entry advance of eight Estuary AP samples
# was 31.7 map metres. This is a review band, not a server range limit.
WATERLINE_REVIEW_M = 32


@dataclass(frozen=True, slots=True)
class Surface:
    kind: str
    point: PathPoint
    resolution_m: float | None = None


def first_surface(arc: ShellPath, field: TerrainColumns | None) -> Surface:
    """Intersect a fixed scene on the native map, before considering ships.

    Treat the bilinear height grid as evidence, not exact collision geometry.
    No dimensions, incomplete grid or out-of-map paths preserve the original
    open-water projection but do not certify a clear line.
    """
    if field is None or field.grid is None:
        return Surface('unverified',arc.sea)
    cell = field.cell*1000
    x0,z0 = ((arc.shot.start[i]-field.lower*1000)/cell-.5 for i in (0,2))
    length = arc.sea.distance_m
    dx,dz = arc.ux/cell, arc.uz/cell
    nx,nz = field.grid.shape[1]-1,field.grid.shape[0]-1
    if not (0 <= x0 < nx and 0 <= z0 < nz):
        return Surface('unverified',arc.sea)
    stop = length
    cuts = []
    for a,delta,n in ((x0,dx,nx),(z0,dz,nz)):
        if abs(delta) > 1e-14:
            stop = min(stop,((n if delta>0 else 0)-a)/delta)
    if stop <= 1e-4:
        return Surface('unverified',arc.sea)
    for a,delta in ((x0,dx),(z0,dz)):
        lo,hi = sorted((a,a+stop*delta))
        if math.floor(lo)+1 < math.ceil(hi):
            cuts.append((np.arange(math.floor(lo)+1,math.ceil(hi))-a)/delta)
    # In one grid cell the ground is quadratic along the horizontal ray.
    # Eliminate four-water cells in a vector pass, then test crest interiors.
    edges = np.unique(np.concatenate(([0.,stop], *cuts)))
    mid = .5*(edges[:-1]+edges[1:])
    ii = np.clip((x0+dx*mid).astype(np.int32),0,nx-1)
    jj = np.clip((z0+dz*mid).astype(np.int32),0,nz-1)
    grid = field.grid
    h00,h10,h01,h11 = grid[jj,ii],grid[jj,ii+1],grid[jj+1,ii],grid[jj+1,ii+1]
    wet = np.maximum.reduce((h00,h01,h10,h11))
    occupied = np.flatnonzero(wet)
    if len(occupied):
        # The shot is concave above sea level. Its minimum height in a
        # cell is at one end. Piecewise linear chords give lower bounds.
        profile = [scene_height(y+arc.angle_offset*s) for s,(y,_,_,_) in zip(arc._xs,arc._knots)]
        ends = np.interp(edges,arc._xs,profile)
        occupied = occupied[np.minimum(ends[occupied],ends[occupied+1]) <= .3*wet[occupied]+.05]
    for k in occupied:
        left,right = float(edges[k]),float(edges[k+1])
        if right-left < 1e-7:
            continue
        i,j = int(ii[k]),int(jj[k])
        a,b,c,d = (float(t[k])*.3 for t in (h00,h10,h01,h11))

        def gap(s):
            u,v = x0+dx*s-i,z0+dz*s-j
            ground = ((1-v)*((1-u)*a+u*b)+v*((1-u)*c+u*d))
            return scene_height(arc._state(s)[0]) - ground if ground>0 else math.inf

        gl,gr = gap(left),gap(right)
        if gl <= 0:
            return Surface('terrain',arc.at(left),cell)
        if gr > 0:
            if not (math.isfinite(gl) and math.isfinite(gr)):
                left += 1e-7
                right -= 1e-7
                gl,gr = gap(left),gap(right)
            gm = gap((left+right)*.5)
            if not all(map(math.isfinite,(gl,gm,gr))):
                continue
            aa = 2*(gl+gr-2*gm)
            bb = gr-gl-aa
            if aa <= 0 or not -2*aa < bb < 0:
                continue
            right = left-(right-left)*bb/(2*aa)
            if gap(right)>0:
                continue
        for _ in range(14):
            middle = .5*(left+right)
            if gap(middle) > 0:
                left = middle
            else:
                right = middle
        return Surface('terrain',arc.at(right),cell)
    return Surface('water' if stop >= length-1e-5 else 'unverified',arc.sea,cell)


@dataclass(frozen=True, slots=True)
class Pose:
    x: float
    z: float
    heading: float


@dataclass(frozen=True, slots=True)
class Motion:
    """Local constant-turn extrapolation in map m/s. Angles are in degrees."""
    pose: Pose
    vx: float
    vz: float
    yaw_rate: float = 0.

    def __call__(self, seconds):
        a = math.radians(self.yaw_rate)*seconds
        if abs(a) < 1e-5:
            px,pz = self.vx*seconds, self.vz*seconds
        else:
            k,l = math.sin(a)*seconds/a, (1-math.cos(a))*seconds/a
            px,pz = k*self.vx+l*self.vz, k*self.vz-l*self.vx
        return Pose(self.pose.x+px,self.pose.z+pz,(self.pose.heading+self.yaw_rate*seconds)%360)


@dataclass(frozen=True, slots=True)
class Sections:
    centre: int
    levels: int
    widths: tuple

    def contains(self, along, across, height):
        i,j = math.floor(along/3+.5)+self.centre,math.floor(height+.5)
        if i<0 or i>2*self.centre or not 0<=j<self.levels:
            return False
        width = self.widths[i*self.levels+j]
        return width>0 and abs(across)*10<=width


@lru_cache(maxsize=1)
def _sections():
    data=json.loads((Path(__file__).resolve().parents[1]/'assets/fleet/fire-sections.json').read_bytes())
    if (data.get('build')!=BUILD or data.get('schema')!=1 or
            data.get('station_m')!=3 or data.get('level_m')!=1):
        raise ValueError('incompatible collision measurements')
    return data


@lru_cache(maxsize=48)
def _read_section(digest):
    data=_sections()['sections'][digest]
    cols,rows=data['cols'],data['rows']
    if not (0<cols<=256 and 0<rows<=513 and rows%2):
        raise ValueError('bad collision grid dimensions')
    payload=base64.b64decode(data['data'],validate=True)
    dec=zlib.decompressobj()
    raw=dec.decompress(payload,2*cols*rows+1)
    if (len(raw)!=2*cols*rows or not dec.eof or dec.unused_data
            or hashlib.sha256(raw).hexdigest()!=data['sha256']):
        raise ValueError('collision grid checksum mismatch')
    return Sections(rows//2,cols,tuple(np.frombuffer(raw,dtype='<u2').tolist()))


def measured_hull(pid, profile):
    data=profile['ships'].get(str(pid))
    if not data or not data.get('hull_m'):
        return None
    sections=None
    try:
        props=_sections()
        digest=props['ships'].get(str(pid))
        if digest and props.get('source_sha256')==profile.get('source_sha256'):
            sections=_read_section(digest)
    except (ValueError,TypeError,KeyError,OSError,zlib.error):
        # Keep the separately labelled broad envelope if a finer profile
        # cannot be verified. No geometry is borrowed from a different ship.
        pass
    return Hull(*data['hull_m'],sections)


@dataclass(frozen=True, slots=True)
class Hull:
    half_length: float
    half_beam: float
    deck_height: float
    sections: Sections | None = None

    def __post_init__(self):
        if not (0 < self.half_beam < self.half_length <= 600 and 0 < self.deck_height <= 100):
            raise ValueError('invalid projected hull')

    def gap(self, along, across, height):
        # A tapered waterline and smaller upper works. A candidate volume
        # is not a server hitbox. Positive gap means outside this envelope.
        u = abs(along)/self.half_length
        beam = self.half_beam
        deck = self.deck_height
        hull = max(abs(along)-self.half_length,
                   abs(across)-beam*max(.1,1.-.89*u**4),
                   height-deck*(.9+.23*u), -height)
        upper = max(abs(along)-.46*self.half_length,abs(across)-beam*.68,height-deck*1.8)
        centre = max(abs(along)-.25*self.half_length,abs(across)-beam*.45,height-deck*3.0)
        return min(hull,upper,centre)


@dataclass(frozen=True, slots=True)
class Approach:
    distance_m: float
    time_s: float
    nearest: PathPoint
    intercept: PathPoint | None
    model: str | None
    waterline_m: float | None = None


def waterline_review(arc, pose, hull):
    """Flag a possible short wet path into the hull. No underwater damage model."""
    if arc.ammo_type!='AP' or hull is None:
        return None
    x,_,z=arc.point(arc.sea)
    a=math.radians(pose.heading)
    sn,cs=math.sin(a),math.cos(a)
    u=(x-pose.x)*sn+(z-pose.z)*cs
    v=(x-pose.x)*cs-(z-pose.z)*sn
    if abs(u)>hull.half_length+WATERLINE_REVIEW_M or abs(v)>hull.half_beam+WATERLINE_REVIEW_M:
        return None
    forward=arc.ux*sn+arc.uz*cs
    across=arc.ux*cs-arc.uz*sn
    for distance in range(WATERLINE_REVIEW_M+1):
        if hull.gap(u+distance*forward,v+distance*across,0.)<=0:
            return distance
    return None


def approach(arc: ShellPath, surface: Surface, pose_at, *, age_s=0., hull=None) -> Approach | None:
    """Compare a flight with a projected motion, with the SAME time origin.

    The caller supplies the age of the shot at the first trajectory sample.
    A stream received late cannot grant negative-time options. A flight can
    pass overhead quite close in plan view without intersecting the hull.
    """
    end = surface.point
    if not math.isfinite(age_s) or age_s < 0 or age_s >= end.time_s:
        return None
    start = arc.at_time(age_s).distance_m if age_s else 0.

    def relative(s):
        k = arc.at(s)
        boat = pose_at(max(0.,k.time_s-age_s))
        dx = arc.shot.start[0]+arc.ux*s-boat.x
        dz = arc.shot.start[2]+arc.uz*s-boat.z
        return k,boat,dx,dz

    # Iteratively estimate closest approach against a moving centre. Ship
    # speed in map units is small compared to shell speed, even on a turn.
    guess = end.distance_m
    for _ in range(5):
        k,boat,x,z = relative(guess)
        dt = .05
        future = pose_at(min(end.time_s-age_s, max(0.,k.time_s-age_s+dt)))
        past = pose_at(max(0., k.time_s-age_s-dt))
        span = min(dt,k.time_s-age_s)+min(dt,end.time_s-k.time_s)
        vx,vz = (future.x-past.x)/max(.00001,span),(future.z-past.z)/max(.00001,span)
        per_m = 1/(k.horizontal_mps*TIME_SCALE)
        rx,rz = arc.ux-vx*per_m,arc.uz-vz*per_m
        update = (x*rx+z*rz)/max(.1,rx*rx+rz*rz)
        next_s = max(start,min(end.distance_m,guess-update))
        if abs(next_s-guess) < .1:
            guess = next_s
            break
        guess = next_s
    closest,_,x,z = relative(guess)
    gap = math.hypot(x,z)
    contact = model = None
    if hull and gap <= hull.half_length+hull.half_beam:
        # Search the entire chord, not just an endpoint or an instantaneous
        # broadside box. Refine the first transition to inside the volume.
        pad = 1.5*hull.half_length
        lo = max(start,guess-pad)
        hi = min(end.distance_m,guess+pad)

        def local(s):
            p,b,x,z = relative(s)
            a = math.radians(b.heading)
            sine,cosine=math.sin(a),math.cos(a)
            return x*sine+z*cosine,x*cosine-z*sine,p.height_m

        count = min(160, max(4,math.ceil((hi-lo)/max(2.,.27*hull.half_beam))))
        broad = fine = None
        for i in range(count+1):
            s = lo+(hi-lo)*i/count
            pt=local(s)
            if broad is None and hull.gap(*pt)<=0:
                broad=s
                if hull.sections is None:
                    break
            if hull.sections is not None and hull.sections.contains(*pt):
                fine=s
                break
        # Plating does not describe every external module. Keep the two
        # sources distinguishable instead of certifying a gap as a miss.
        high=fine if fine is not None else broad
        if high is not None:
            model='sections' if fine is not None else 'envelope'
            low=max(lo,high-(hi-lo)/count)
            for _ in range(11):
                m=(low+high)*.5
                point=local(m)
                inside=hull.sections.contains(*point) if fine is not None else hull.gap(*point)<=0
                if inside:
                    high=m
                else:
                    low=m
            contact=arc.at(high)
    waterline=None
    if contact is None and hull and end is arc.sea and arc.ammo_type=='AP':
        waterline=waterline_review(arc,pose_at(end.time_s-age_s),hull)
    return Approach(gap,closest.time_s-age_s,closest,contact,model,waterline)
