"""Conservative candidate selection for a single execution-time path check.

All published gaps, first hits and waivers still use the scalar swept geometry.
These arrays only discard pairs proved to affect neither the minimum nor a
threshold crossing. No clocks, commands or geometry are shared across frames.
"""
from math import cos, radians, sin

import numpy as np


def _previous(a):
    # The guard also checks the initial point as a zero-duration step.
    return np.concatenate((a[:1], a[:-1]), axis=0)


def _candidates(lower, upper, threshold, by_object):
    # The comparison with holding excludes the zero-duration step. The first
    # real step includes that same endpoint and the extra uncertainty growth.
    limit = upper[1:].min(axis=0 if by_object else None)
    if threshold is not None:
        limit = np.maximum(limit, threshold)
    # The navigation domain is in km (maps <= 200 km). Pad only the search;
    # every accepted candidate is tested against the original, exact limits.
    include = (lower <= limit + 1e-8) | ~np.isfinite(lower) | ~np.isfinite(limit)
    return np.argwhere(include).tolist()


class PathBounds:
    """Pose columns for one path. Target columns are broadcast over all poses."""

    def __init__(self, path, age, axis, beam):
        self.axis, self.beam = axis, beam
        self.t, self.x, self.n, self.sin, self.cos = (
            np.asarray([(t, s.x, s.north, sin(radians(s.heading_deg)), cos(radians(s.heading_deg)))
                        for t, s in path], dtype=float).T[:, :, None])
        self.time = self.t + age

    def ships(self, contacts, threshold, by_object):
        # For each pair of capsules project both axes onto the line of
        # centres. The gap of the projections is a lower bound. The distance
        # between any two points on the axes gives an upper bound.
        x, n, vx, vn, sx, sn, radius, growth = np.asarray([
            (c['x'], c['n'], c['vx'], c['vn'],
             c.get('hull',(self.axis,))[0]*sin(radians(c['h'])) if c['h'] is not None else 0.,
             c.get('hull',(self.axis,))[0]*cos(radians(c['h'])) if c['h'] is not None else 0.,
             self.beam+c.get('hull',(0,self.beam))[1]+(c.get('hull',(self.axis,))[0] if c['h'] is None else 0.),
             .01 if c['known'] else .15) for c in contacts], dtype=float).T
        dx = x + vx*self.time - self.x
        dn = n + vn*self.time - self.n
        ax, an = self.axis*self.sin, self.axis*self.cos
        a = dx*ax + dn*an
        b = dx*sx + dn*sn
        distance = np.hypot(dx, dn)
        # A coincident pair has no separating axis.
        lo = np.maximum(0., distance - (np.abs(a)+np.abs(b))/np.maximum(distance, 1e-12)) - radius
        lo = np.where(distance < 1e-12, -radius, lo)
        da, db = np.sign(a), np.sign(b)
        hi = np.minimum(distance, np.hypot(dx-da*ax-db*sx, dn-da*an-db*sn)) - radius
        dt = self.t - _previous(self.t)
        half_travel = .5*np.hypot(self.x-_previous(self.x)-vx*dt, self.n-_previous(self.n)-vn*dt)
        allowance = half_travel + growth*self.time
        return _candidates(np.minimum(lo, _previous(lo))-allowance,
                           np.minimum(hi, _previous(hi))-allowance, threshold, by_object)

    def torpedoes(self, tracks, threshold, by_object):
        # The body-frame torpedo segment is inside its endpoint box. The
        # axis-to-box distance cannot exceed the axis-to-segment distance.
        x, n, vx, vn, uncertainty = np.asarray([
            (t['x'],t['n'],t['vx'],t['vn'],t['uncertainty']) for t in tracks], dtype=float).T
        dx = x + vx*self.time - self.x
        dn = n + vn*self.time - self.n
        along, across = dx*self.sin+dn*self.cos, dx*self.cos-dn*self.sin

        def box_gap(values, half):
            prev = _previous(values)
            return np.maximum(0., np.maximum(np.minimum(prev,values), -np.maximum(prev,values))-half)

        lo = np.hypot(box_gap(along, self.axis), box_gap(across, 0.))
        endpoint = np.hypot(np.maximum(0., np.abs(along)-self.axis), across)
        hi = np.minimum(endpoint, _previous(endpoint))
        allowance = self.beam + uncertainty + .01*self.time
        return _candidates(lo-allowance, hi-allowance, threshold, by_object)
