"""Causal minimap velocities for low-rate contact navigation, in game km/s.

Retain all observation times, including repeated positions. A marker can
remain fixed while several independent HUD frames advance. Dividing the
next jump by only the last frame interval alternates false stops and surges.
"""
from collections import deque
from dataclasses import dataclass
from math import cos, hypot, isfinite, radians, sin


def _number(x):
    return type(x) in (int, float) and isfinite(x)


@dataclass(frozen=True)
class CourseFix:
    """Last independent velocity measurement. Never a visibility or firing fix."""
    time: float
    east: float
    north: float
    heading: float
    velocity: tuple[float, float]

    def corroborate(self, clock, east, north, heading):
        # Do not differentiate two minimap steps. A marker may repeat for
        # ~0.83 s. Require new progress, consistent bearing AND displacement.
        age=clock-self.time
        if not (0 < age <= 3. and _number(heading) and _number(self.heading)):
            return None
        turn=abs((heading-self.heading+180.)%360.-180.)
        vx,vn=self.velocity
        speed=hypot(vx,vn)
        if turn>6. or not .003<speed<=.22:
            return None
        dx,dn=east-self.east,north-self.north
        along=(dx*vx+dn*vn)/speed
        cross=abs(dx*vn-dn*vx)/speed
        error=hypot(dx-age*vx,dn-age*vn)
        if (along<=0. or cross>.01+along*sin(radians(6.)) or
                error>.01*age+speed*.85 or along<.5*speed*age):
            return None
        # Keep the mismatch as *additional* swept clearance. The old hull
        # position is never substituted for the new observed position.
        return self.velocity,error+.01*age


def collision_course(ship, width, height):
    """Current map velocity or corroborated recontact, east/north km/s."""
    v=ship.map_velocity_xy
    if v is not None and len(v)==2 and all(_number(a) for a in v):
        return (v[0]*width,-v[1]*height),0.
    fix=getattr(ship,'reacquired_course_km_s',None)
    if fix is not None and len(fix)==2 and all(_number(a) for a in fix) and hypot(*fix)<=.22:
        uncertainty=ship.reacquired_uncertainty_km
        if _number(uncertainty) and uncertainty>=0:
            return fix,uncertainty
    return None,0.


def _slope(rows):
    # Subtract a local origin so long-running sessions lose no precision.
    end, x, n, _ = rows[-1]
    times = [r[0] - end for r in rows]
    mean = sum(times) / len(rows)
    scale = sum((dt - mean) ** 2 for dt in times)
    vx = sum((dt - mean) * (p[1] - x) for dt, p in zip(times, rows)) / scale
    vn = sum((dt - mean) * (p[2] - n) for dt, p in zip(times, rows)) / scale
    return vx, vn


class SurfaceCourse:
    """One continuously visible identity, never shared with the firing sight."""

    def __init__(self):
        self.samples = deque(maxlen=64)

    def clear(self):
        self.samples.clear()

    def observe(self, clock, east, north, heading, *, max_gap=1.5):
        s = self.samples
        if not all(_number(q) for q in (clock, east, north)):
            s.clear()
            return None
        if s:
            dt = clock - s[-1][0]
            if dt <= 0 or dt > max_gap or hypot(east-s[-1][1], north-s[-1][2]) > .22*(dt+1.):
                s.clear()
        heading = heading if _number(heading) else None
        s.append((clock, east, north, heading))
        while s and clock - s[0][0] > 4.5:
            s.popleft()
        if len(s) < 4 or clock - s[0][0] < 1.5:
            return None
        # Back out of a long chord as a turn develops. Use the recent
        # fit near stops and reversals so old progress cannot mask a stop.
        turn = (heading is not None and s[0][3] is not None
                and abs((heading-s[0][3]+180.) % 360.-180.) > 6.)
        recent = [q for q in s if clock-q[0] <= (3. if turn else 2.5)]
        vx, vn = _slope(s)
        if len(recent) >= 4 and clock-recent[0][0] >= 1.5:
            rx, rn = _slope(recent)
            if (turn or hypot(rx, rn) < max(.009, .60*hypot(vx, vn))
                    or rx*vx + rn*vn < 0):
                vx, vn = rx, rn
            # One duplicate alone does not mean stationary.
            if (clock-s[-4][0] >= 1.25 and
                    all(hypot(x-east, n-north) < .00005 for _, x, n, _ in list(s)[-4:])):
                vx = vn = 0.
        speed = hypot(vx, vn)
        if speed > .22:
            s.clear()
            return None
        if heading is not None and speed > .0026854:
            sx, sn = sin(radians(heading)), cos(radians(heading))
            forward = sx*vx + sn*vn
            if abs(forward) > .94*speed:
                # Preserve reverse sign and substantial real sideslip.
                vx += .7*(forward*sx-vx)
                vn += .7*(forward*sn-vn)
        return vx, vn
