"""Causal longitudinal speed from timestamped horizontal positions in km."""
from collections import deque
from math import atan2,copysign,cos,degrees,hypot,radians,sin

import numpy as np


class PositionSpeed:
    def __init__(self):
        self.samples = deque(maxlen=5)
        self.slow_since = None
        self.obstructed = False
        self.speed_knots = None
        self.contact_velocity=None

    @property
    def n_points(self):
        return len(self.samples)

    @property
    def speed_source(self):
        if self.n_points < 2:
            return 'hud_provisional'
        return 'five_point' if self.n_points == 5 else 'short_fit'

    def update(self, clock, position, heading, km_per_second_per_knot, initial_speed,gear=0):
        speed = initial_speed
        if self.samples:
            gap = clock - self.samples[-1][0]
            if gap <= 0:
                raise ValueError('speed observation clock did not advance')
            if gap > 1.5:
                self.samples.clear()
                self.slow_since = None
        self.samples.append((clock, position))
        self.contact_velocity=None
        if len(self.samples) >= 2:
            times = np.array([t - clock for t, _ in self.samples])
            positions = np.array([p for _, p in self.samples]) - position
            coefficients = np.polynomial.polynomial.polyfit(
                times, positions, min(2, len(times) - 1))
            east, north = coefficients[1]
            angle = radians(heading)
            speed = copysign(hypot(east, north) / km_per_second_per_knot,
                             east * sin(angle) + north * cos(angle))
            # Collision can sharply change the observed travel direction within
            # the regular five-point window. Keep the quicker of the two
            # position-derived speeds for the separate shoreline forecast.
            short=(positions[-1]-positions[-2])/(times[-1]-times[-2])
            if hypot(*short)>hypot(east,north):
                east,north=short
            observed=copysign(hypot(east,north)/km_per_second_per_knot,east*sin(angle)+north*cos(angle))
            course=degrees(atan2(east,north))+(180 if observed<0 else 0)
            self.contact_velocity=(observed,(heading-course+180)%360-180)
        if self.n_points==5 and gear!=0 and abs(speed)<1:
            if self.slow_since is None:
                self.slow_since=clock
        else:
            self.slow_since=None
        self.obstructed=self.slow_since is not None and clock-self.slow_since>=3
        self.speed_knots=speed
        return speed
