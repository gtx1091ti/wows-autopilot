"""Per-round geometry in WoWS 13699633. All input comes from a spawn packet.

Two vertical coordinates are deliberately exposed. The projectile model uses
the ammunition's unscaled height. Observed endpoint positions are in scene
height. A shot's dispersed reference point may be underwater or far above
the surface. It is neither a water impact nor a ship hit.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import math

from .artillery_packets import Round, UNKNOWN_BARREL

# The same atmospheric model and game clock as tools/fit_shell_arcs.py.
GRAVITY = 9.8
TIME_SCALE = 2.75
# Rounded scene fit from the Estuary temporary stream. See the offline
# validation report. Horizontal positions and the water plane are unchanged.
HEIGHT_GAIN = .98
HEIGHT_SCALE_M = 740.
MAX_DISTANCE = 55_000.


def scene_height(h):
    h *= HEIGHT_GAIN
    return h / (1 + max(h, 0.)/HEIGHT_SCALE_M)


def scene_gradient(h):
    return HEIGHT_GAIN / (1 + max(h, 0.)*HEIGHT_GAIN/HEIGHT_SCALE_M)**2


@dataclass(frozen=True, slots=True)
class PathPoint:
    distance_m: float
    time_s: float
    height_m: float
    physical_height_m: float
    tangent_deg: float
    physical_tangent_deg: float
    horizontal_mps: float


def _step(state, dx, drag):
    # Independent variable is horizontal distance. With p=vy/vx the
    # drag terms cancel from dp/dx, leaving -g/vx². This remains regular
    # through the apex and permits small backward steps for late replicas.
    def deriv(y, p, v):
        if not 10 < v < 4000 or not abs(p) < 6 or not abs(y) < 30000:
            raise ValueError('outside validated shell regime')
        rho = 1.225 * (1.-.0065/288.15*max(0.,y))**4.25588
        return p, -GRAVITY/(v*v), -drag*rho*v*math.sqrt(1+p*p), 1./v
    y,p,v,t = state
    half = .5*dx
    a,b,c,d = deriv(y,p,v)
    e,f,g,h = deriv(y+half*a,p+half*b,v+half*c)
    i,j,k,l = deriv(y+half*e,p+half*f,v+half*g)
    m,n,o,q = deriv(y+dx*i,p+dx*j,v+dx*k)
    sixth = dx/6
    return (y+sixth*(a+2*(e+i)+m), p+sixth*(b+2*(f+j)+n),
            v+sixth*(c+2*(g+k)+o), t+sixth*(d+2*(h+l)+q))


class ShellPath:
    """A shape-preserving interpolant through RK4 knots, anchored per shell.

    x and z are native map metres. Times are seconds since the first observed
    projectile state, not since the earlier firing animation. Extrapolating
    a late replica back to a particular muzzle is intentionally unsupported.
    """
    __slots__ = ('shot','ammo_type','ux','uz','bearing','reference_distance','_xs','_knots',
                 'angle_offset','sea','apex','start','reference_time_s','arc_end')

    def __init__(self, shot: Round, ammo):
        x,y,z = shot.start
        tx,ty,tz = shot.target
        d = shot.distance
        if (not .5 <= d <= MAX_DISTANCE or not 0 <= y <= 12000 or
                not abs(ty) <= 10000 or not .04 < ammo['caliber'] < 1. or
                not 0 < ammo['drag'] <= 2. or not 0 < ammo['mass'] < 10000 or
                not 20 < shot.speed < 2000 or abs(shot.pitch) > 1.4):
            raise ValueError('unusable artillery trajectory')
        # A late state past tarPos has hitDistance==0. Using tarPos as a
        # forward waypoint in that case reverses the horizontal ray by 180°.
        behind = shot.barrel == UNKNOWN_BARREL and shot.hit_distance == 0
        self.reference_distance = ref = -d if behind else d
        self.shot = shot
        self.ammo_type = ammo.get('type')
        self.ux, self.uz = (tx-x)/ref, (tz-z)/ref
        self.bearing = math.degrees(math.atan2(self.ux,self.uz)) % 360
        self._xs = [0.]
        self._knots = []
        drag = .5*math.pi*(ammo['caliber']*.5)**2*ammo['drag']/ammo['mass']
        initial = (y, math.tan(shot.pitch), shot.speed*math.cos(shot.pitch), 0.)
        self._knots.append(initial)
        state = initial
        step = min(425., .09/(1.225*drag))
        n = max(4, math.ceil(d/step))
        if n > 180:
            raise ValueError('trajectory exceeds integration budget')
        dx = ref/n
        for i in range(1,n+1):
            state = _step(state,dx,drag)
            if not behind:
                self._knots.append(state)
                self._xs.append(ref if i==n else i*dx)
        # Replicas from one salvo often have identical pitch and different
        # tarPos.y. Distribute the endpoint residual over horizontal travel.
        self.angle_offset = (ty-state[0])/ref
        self.reference_time_s = state[3]/TIME_SCALE if not behind else None
        if not abs(self.angle_offset) < 2:
            raise ValueError('inconsistent reference point')
        if behind:
            state = initial
        # Extend positive offsets past the aim plane, stopping at the first
        # descending sea crossing. The bounded extension also handles a
        # replica first observed after it had passed the reference point.
        for _ in range(180):
            last = self._xs[-1]
            if state[0]+last*self.angle_offset <= 1e-7 and state[1]+self.angle_offset < 0:
                break
            advance = min(step, MAX_DISTANCE-last)
            if advance <= 0:
                raise ValueError('no forward sea intersection')
            state = _step(state,advance,drag)
            self._xs.append(last+advance)
            self._knots.append(state)
        else:
            raise ValueError('no bounded sea intersection')
        self.arc_end = self._xs[-1]
        self.start = self.at(0.)
        hi = len(self._xs)-1
        while hi > 1 and self._knots[hi-1][0]+self._xs[hi-1]*self.angle_offset <= 0:
            hi -= 1
        self.sea = self._root(self._xs[hi-1],self._xs[hi],False)
        self.apex = (self._root(0.,self.sea.distance_m,True)
                     if self.start.tangent_deg > 0 else self.start)

    def _state(self, s):
        if not 0 <= s <= self.arc_end:
            raise ValueError('point outside the reconstructed arc')
        i = min(bisect_right(self._xs,s)-1,len(self._xs)-2)
        left = self._xs[i]
        d = self._xs[i+1]-left
        u = (s-left)/d
        v = 1.-u
        a,b,c,t = self._knots[i]
        e,f,g,h = self._knots[i+1]
        # Cubic Hermite for height and elapsed time, including tangents.
        w = u*u*(3-2*u)
        y = a+(e-a)*w+d*u*v*(v*b-u*f) + s*self.angle_offset
        p = 6*u*v*(e-a)/d+v*(1-3*u)*b+u*(3*u-2)*f + self.angle_offset
        clock = t+(h-t)*w+d*u*v*(v/c-u/g)
        speed = c+u*(g-c)
        return y, p, clock/TIME_SCALE, speed

    def _root(self, low, high, use_slope):
        # Both the slope and the descending height cross zero once.
        for _ in range(22):
            s = (low+high)*.5
            if self._state(s)[int(use_slope)] > 0:
                low = s
            else:
                high = s
        return self.at((low+high)*.5)

    def at(self, distance_m):
        h,p,t,v = self._state(distance_m)
        return PathPoint(distance_m,t,scene_height(h),h,
                         math.degrees(math.atan(p*scene_gradient(h))),
                         math.degrees(math.atan(p)),v)

    def at_time(self, elapsed):
        if not 0 <= elapsed <= self.sea.time_s:
            raise ValueError('time outside flight')
        lo,hi = 0.,self.sea.distance_m
        for _ in range(23):
            middle = .5*(lo+hi)
            if self._state(middle)[2] < elapsed:
                lo = middle
            else:
                hi = middle
        return self.at((lo+hi)*.5)

    def point(self, sample):
        return (self.shot.start[0]+self.ux*sample.distance_m, sample.height_m,
                self.shot.start[2]+self.uz*sample.distance_m)

    def project(self, x, z):
        dx,dz = x-self.shot.start[0], z-self.shot.start[2]
        return dx*self.ux+dz*self.uz, dx*self.uz-dz*self.ux

    def knots(self, end=None):
        """Compact public [time, horizontal distance, scene height] samples."""
        end = self.sea if end is None else end
        out = [[0.,0.,round(self.start.height_m,3)]]
        for i,s in enumerate(self._xs[1:],1):
            if s >= end.distance_m-1e-4:
                break
            y,_,_,t = self._knots[i]
            out.append([round(t/TIME_SCALE,5), round(s,3), round(scene_height(y+s*self.angle_offset),3)])
        out.append([round(end.time_s,5), round(end.distance_m,3), round(end.height_m,3)])
        return out
