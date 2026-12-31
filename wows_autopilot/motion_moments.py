"""Constant-space, causal quadratic fits on the clock of each sensor.

A position is a complex pair (east, north). Fit in elapsed seconds about the
latest actual measurement, keeping only decayed sufficient statistics. The
weight of a held HUD value must never increase merely because it is polled.
"""
from math import exp, sqrt
from typing import NamedTuple


class Trend(NamedTuple):
    position: complex
    velocity: complex       # slope at the weighted tangent, before acceleration
    acceleration: complex
    age: float             # seconds from that tangent to the last measurement
    residual: float
    slope_scale: float
    curvature_scale: float


class Moments:
    __slots__ = ('tau', 'start', 'time', 'origin', 'count', 'w', 'm1', 'm2', 'm3',
                 'm4', 'b0', 'b1', 'b2', 'square', 'information')

    def __init__(self, tau):
        self.tau = tau
        self.start = self.time = self.origin = None
        self.count = 0
        self.w = self.m1 = self.m2 = self.m3 = self.m4 = 0.
        self.b0 = self.b1 = self.b2 = self.square = self.information = 0.

    def add(self, clock, value, weight=1.):
        if self.time is None:
            self.start = clock
            self.origin = value
            dt = .15
        else:
            dt = clock - self.time
            if dt <= 0:
                return False
        self.time = clock
        self.count += 1
        # Translate the polynomial basis before decay. No subtraction of
        # large absolute timestamps and no step when an old sample expires.
        d = -dt
        w, m1, m2, m3 = self.w, self.m1, self.m2, self.m3
        rho = exp(d/self.tau)
        self.m4 = rho*(self.m4 + d*(4*m3 + d*(6*m2 + d*(4*m1+d*w))))
        self.m3 = rho*(m3 + d*(3*m2 + d*(3*m1+d*w)))
        self.m2 = rho*(m2 + d*(2*m1+d*w))
        self.m1 = rho*(m1 + d*w)
        weight *= min(.5, dt)
        self.w = rho*w + weight
        # Observations sharing a ~0.2 s publication interval are correlated.
        self.information = rho*rho*self.information + weight*weight*max(1., .20/dt)
        y = value - self.origin
        self.b2 = rho*(self.b2 + d*(2*self.b1+d*self.b0))
        self.b1 = rho*(self.b1 + d*self.b0)
        self.b0 = rho*self.b0 + weight*y
        self.square = rho*self.square + weight*(y.real*y.real + y.imag*y.imag)
        return True

    def fit(self):
        w = self.w
        if self.count < 2 or w < 1.e-10:
            return None
        mean = self.m1/w
        d1 = self.m2 - self.m1*mean
        if d1 < 1.e-10:
            return None
        slope = (self.b1 - mean*self.b0)/d1
        anchor = self.b0/w - mean*slope
        lag = (self.m3 - mean*self.m2)*.5/d1
        q0 = self.m2*.5/w - mean*lag
        d2 = .5*(.5*self.m4 - q0*self.m2 - lag*self.m3)
        info = self.information/w
        ss = sqrt(info/d1)
        if self.count < 3 or d2 < 1.e-10:
            return Trend(self.origin+anchor, slope, 0., -lag, 0., ss, 1.e6)
        a = (.5*self.b2-q0*self.b0-lag*self.b1)/d2
        saved = (abs(self.b0)**2/w + abs(slope)**2*d1 + abs(a)**2*d2)
        residual = sqrt(max(0., (self.square-saved)/w))
        return Trend(self.origin+anchor-q0*a, slope, a, -lag, residual, ss, sqrt(info/d2))
