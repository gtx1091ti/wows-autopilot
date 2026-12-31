"""Surface contact motion in arena km and game seconds.

Heading and course are clockwise from north. A positive body offset is forward.
The same rigid transform applies to an observed contact and a controlled hull.
A forecast contains no assertion about helm, visibility or weapon permission.
"""
from dataclasses import dataclass
from math import atan2, cos, exp, expm1, hypot, isfinite, pi, remainder, sin


KNOT = .0026854


def clamp(x, low, high):
    return max(low, min(high, x))


def gain(signal, noise):
    return signal * signal / (signal * signal + noise * noise + 1.e-24)


def axes(east, north, heading):
    """Resolve a velocity or displacement into forward and starboard components."""
    s, c = sin(heading), cos(heading)
    return east*s + north*c, east*c - north*s


def station_velocity(vx, vn, heading, yaw_rate, offset_km):
    """The two ends have equal opposite yaw terms, plus the centre's translation."""
    return vx + yaw_rate*offset_km*cos(heading), vn - yaw_rate*offset_km*sin(heading)


@dataclass(frozen=True, slots=True)
class HullPrior:
    """Nominal numbers constrain a fit. They do not identify installed modules."""
    length_m: float
    rated_knots: float
    radius_m: float
    rudder_time_s: float

    @classmethod
    def from_model(cls, model):
        known = getattr(model, 'hull_motion', None)
        if isinstance(known, cls):
            return known
        dims = getattr(model, 'dimensions', None)
        return cls(getattr(dims, 'length', 0.) or 0., 0., 0., 0.)

    @classmethod
    def from_facts(cls, length, speed, radius, rudder):
        return cls(*(float(x) if type(x) in (float, int) and isfinite(x) and x > 0 else 0.
                     for x in (length, speed, radius, rudder)))


@dataclass(frozen=True, slots=True)
class Movement:
    """Causal centre and body state. Error scales are estimates, not confidence bounds."""
    time: float
    x: float
    north: float
    heading: float
    course: float
    speed: float
    acceleration: float
    speed_tau: float
    yaw_rate: float
    sustained_rate: float
    yaw_tau: float
    drift_change: float
    drift_tau: float
    error_km: float
    velocity_error: float
    turn_error: float

    @property
    def velocity(self):
        return self.speed*sin(self.course), self.speed*cos(self.course)

    @property
    def slip(self):
        # Astern motion is not a 180 degree drift.
        return remainder(self.heading - self.course, pi)

    def error_at(self, after):
        if not isfinite(after) or after < 0:
            raise ValueError('non-negative age required')
        return (self.error_km + after*self.velocity_error +
                .5*after*after*(.0007 + self.speed*self.turn_error))

    def turn_at(self, after):
        return self.sustained_rate*after - (
            self.yaw_rate-self.sustained_rate)*self.yaw_tau*expm1(-after/self.yaw_tau)

    def course_at(self, after):
        return self.course + self.turn_at(after) + self.drift_change*expm1(-after/self.drift_tau)

    def speed_at(self, after):
        return self.speed - self.acceleration*self.speed_tau*expm1(-after/self.speed_tau)

    def displacement(self, seconds):
        return integrate(self.course, self.speed, self.acceleration, self.speed_tau,
                         self.yaw_rate, self.sustained_rate, self.yaw_tau,
                         self.drift_change, self.drift_tau, seconds)

    def forecast(self, seconds, offset_km=0.):
        x, n = self.displacement(seconds)
        h = self.heading + self.turn_at(seconds)
        return self.x+x+offset_km*sin(h), self.north+n+offset_km*cos(h), h

    def at_age(self, age):
        """Advance a coasting prior once, including the decayed rates."""
        x,n,h = self.forecast(age)
        return Movement(self.time+age, x, n, h, self.course_at(age), self.speed_at(age),
                        self.acceleration*exp(-age/self.speed_tau), self.speed_tau,
                        self.sustained_rate+(self.yaw_rate-self.sustained_rate)*exp(-age/self.yaw_tau),
                        self.sustained_rate, self.yaw_tau,
                        self.drift_change*exp(-age/self.drift_tau), self.drift_tau,
                        self.error_at(age), self.velocity_error, self.turn_error)

    def transport(self):
        """Only the active projection needs this small immutable transport law."""
        return (self.course, self.speed, self.acceleration, self.speed_tau,
                self.yaw_rate, self.sustained_rate, self.yaw_tau,
                self.drift_change, self.drift_tau)


# Order-eight Gauss-Legendre on [0, 1]. Split longer flights for fast transients.
_QUADRATURE = tuple((.5 + sign*x*.5, weight*.5) for sign in (-1, 1) for x, weight in (
    (.1834346424956498, .3626837833783620), (.5255324099163290, .3137066458778873),
    (.7966664774136267, .2223810344533745), (.9602898564975363, .1012285362903763)))


def integrate(course, speed, acceleration, speed_tau, yaw, sustained, yaw_tau,
              drift_change, drift_tau, seconds):
    if not isfinite(seconds) or not 0 <= seconds <= 20:
        raise ValueError('bounded prediction horizon required')
    if not seconds:
        return 0., 0.
    delta_speed = acceleration*speed_tau
    delta_heading = (yaw-sustained)*yaw_tau
    x = n = 0.
    segments = 1 if seconds <= 6 else (2 if seconds <= 12 else 4)
    dt = seconds/segments
    for seg in range(segments):
        for frac, weight in _QUADRATURE:
            t = dt*(seg+frac)
            velocity = speed-delta_speed*expm1(-t/speed_tau)
            angle = (course+sustained*t-delta_heading*expm1(-t/yaw_tau)
                     +drift_change*expm1(-t/drift_tau))
            x += sin(angle)*velocity*weight
            n += cos(angle)*velocity*weight
    return x*dt, n*dt
