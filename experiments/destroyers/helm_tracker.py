"""Rendered-pose forecast for offline replay. No inputs or release authority.

The hull displayed now may correspond to a slightly earlier position of the
rudder. Fit this relationship on completed turns. Input acknowledgements
are never delayed or modified.
"""
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, replace
from math import ceil, isfinite

import numpy as np

from wows_autopilot.control_rollout import Controls, MotionState
from .helm_response import HelmResponse, MAX_STEP, rotation
from .motion import Change, Course, KNOT, XY, centre, difference
from .profiles import profile
from .training_input import point


def rack_heading(reference, mounts, pos, map_yaw):
    """Recover heading from *stationary deck bases*, never launcher bearings."""
    if len(reference) != 4 or len(mounts) != 4 or not isfinite(map_yaw):
        return None

    def order(vectors):
        return sorted(vectors, key=lambda p: p.north)

    nominal = order([m.offset for m in reference])
    local = order([(p - pos).rotated(-map_yaw) for p in mounts])

    def axis(group):
        return (group[3] + group[2] - group[1] - group[0]) * .5

    if (axis(local).norm() < .02 or axis(nominal).norm() < .02 or
            abs(axis(local).norm() - axis(nominal).norm()) > .003):
        return None
    correction = difference(axis(local).bearing(), axis(nominal).bearing())
    if not abs(correction) < 12.:
        return None
    aligned = [p.rotated(-correction) for p in local]
    for i in (0, 2):
        pair = sorted(aligned[i:i+2])
        if not pair[0].x < -.002 < .002 < pair[1].x:
            return None
        for expected, seen in zip(sorted(nominal[i:i+2]), pair):
            if not (expected - seen).norm() < .004:
                return None
    return (map_yaw + correction) % 360.


@dataclass(frozen=True)
class Frame:
    time: float
    pos: XY
    heading: float
    control: Controls
    actuator: float


def derivative(rows, interval=.31):
    """Causal endpoint fit. Use the original timestamps, including any skipped reads."""
    end = rows[-1]
    keep = [v for v in rows if end.time - v.time <= interval]
    if len(keep) < 6 or end.time - keep[0].time < .23:
        return None
    t = np.array([q.time-end.time for q in keep])
    if np.diff(t).max() > .105:
        return None
    data = np.array([(q.pos.x-end.pos.x, q.pos.north-end.pos.north,
                      difference(q.heading, end.heading)) for q in keep])
    design = np.column_stack((np.ones(len(t)), t, t*t))
    coeff, _, rank, _ = np.linalg.lstsq(design, data, rcond=None)
    residual = np.abs(data - design @ coeff)
    if rank != 3 or residual[:, :2].max() > .002 or residual[:, 2].max() > .15:
        return None
    x, north, yaw = map(float, coeff[1])
    v = XY(x, north)
    speed = v.norm() / KNOT
    slip = difference(end.heading, v.bearing()) if speed > 1. else 0.
    if not (speed < 75. and abs(slip) < 40. and abs(yaw) < 25.):
        return None
    return speed, yaw, slip


@dataclass(frozen=True)
class Forecast:
    model: HelmResponse
    initial: MotionState
    effective: Controls
    pending: tuple
    phase_s: float
    epoch: float

    def course(self, duration, orders=()):
        """Orders are hypothetical changes in the receipt clock, starting now."""
        commands = [q for q in self.pending if q.at <= duration]
        for q in orders:
            if not 0 <= q.at <= duration:
                raise ValueError('order outside forecast')
            if q.at + self.phase_s <= duration:
                commands.append(replace(q, at=q.at+self.phase_s))
        return Course(self.model, self.initial, self.effective, duration, commands)


class Phase:
    """Estimate the actuator lead from past rotation over short measured spans."""
    CANDIDATES = (.18, .24, .30, .36, .42, .48, .54)

    def __init__(self):
        self.seconds = .36
        self.start = None
        self.calibrations = 0

    def update(self, times, actuator, state, stamp):
        reference = self.start
        if reference is None or stamp-reference[0] > .55:
            self.start = (stamp, state)
            return
        t0, old = reference
        dt = stamp - t0
        if dt < .30:
            return
        self.start = (stamp, state)
        if t0 - self.CANDIDATES[-1] < times[0] or min(old.speed_knots, state.speed_knots) < 10:
            return
        count = ceil(dt / MAX_STEP)
        step = dt / count
        candidates = np.array(self.CANDIDATES)
        sample = np.linspace(t0, stamp, count+1)[None, :] - candidates[:, None]
        helms = np.interp(sample, times, actuator)
        if np.ptp(helms) < .065:
            return
        angles = []
        for helm in helms.tolist():
            w, d, angle = old.yaw_rate_deg_s, old.course_slip_deg, 0.
            for j in range(count):
                v = old.speed_knots + (state.speed_knots-old.speed_knots)*(j+.5)/count
                w1, d = rotation(v, d, w, .5*(helm[j]+helm[j+1]),
                                 (helm[j+1]-helm[j])/step, step)
                angle += (w+w1)*.5*step
                w = w1
            angles.append(angle)
        actual = difference(state.heading_deg, old.heading_deg)
        errors = abs(np.asarray(angles)-actual)
        if np.ptp(angles) < .18 or errors.min() > .23:
            return
        # Preserve the previous estimate on a flat or ambiguous likelihood.
        likelihood = np.exp(-.5*(errors/.075)**2 - .5*((candidates-self.seconds)/.12)**2)
        estimate = np.average(candidates, weights=likelihood)
        self.seconds += .30 * (float(estimate) - self.seconds)
        self.calibrations += 1


class Tracker:
    """Consume only observations already read by the control process."""
    def __init__(self):
        self.history = deque(maxlen=256)
        self.phase = Phase()
        self.model = None
        self.start = None
        self.scope = None

    def reset(self):
        self.history.clear()
        self.phase = Phase()
        self.start = None

    def read(self, sample):
        row = sample.row
        scope = row['session'], row['self'], sample.ship.parameter
        if self.scope != scope:
            self.reset()
            self.scope = scope
        if self.model is None or self.model.base is not sample.model:
            self.model = HelmResponse(sample.model)
        bases = tuple(point(m['pos']) for m in row['modules'])
        pos = centre(sample.self_state)
        nominal = profile(sample.ship.parameter).tubes
        if not nominal or sample.ship.tubes.ammo_id != nominal.ammo_id:
            self.reset()
            return None
        angle = rack_heading(nominal.mounts, bases, pos, sample.self_state.heading_deg)
        if angle is None:
            self.reset()
            return None
        return self.push(Frame(row['time'], pos, angle, sample.control,
                               sample.self_state.rudder_fraction), self.model)

    def push(self, frame, model):
        t = frame.time
        if not all(map(isfinite, (t, *frame.pos, frame.heading, frame.actuator))) or abs(frame.actuator)>1.00001:
            self.reset()
            return None
        rows = self.history
        if rows and not 0 < t - rows[-1].time < .13:
            self.reset()
        if rows and frame.control.telegraph > 0 and rows[-1].control.telegraph == 0:
            self.start = t
        if frame.control.telegraph <= 0:
            self.start = None
        rows.append(frame)
        while rows[0].time < t-1.20:
            rows.popleft()
        if t - rows[0].time < .58:
            return None
        result = derivative(rows)
        if result is None:
            self.phase.start = None
            return None
        v, w, d = result
        times = [a.time for a in rows]
        angles = [a.actuator for a in rows]
        state = MotionState(*frame.pos, frame.heading, v, frame.actuator, w, course_slip_deg=d)
        self.phase.update(times, angles, state, t)
        effective = t - self.phase.seconds
        first = bisect_right(times, effective)-1
        if first < 0:
            return None
        helm = float(np.interp(effective, times, angles))
        active = control = rows[first].control
        pending = []
        for r in list(rows)[first+1:]:
            if r.control != control:
                pending.append(Change(r.time-effective,
                                      r.control.telegraph if control.telegraph != r.control.telegraph else None,
                                      r.control.rudder if control.rudder != r.control.rudder else None))
                control = r.control
        engine = model.parameters.propulsion
        # Only full-ahead runs have a known engine history in the retained
        # duels. At a partial detent infer a conservative equilibrium spool.
        gear = active.telegraph
        power = engine.power_forward * (max(0, gear)/4)**2
        if self.start is not None:
            power = min(power, engine.power_forward*max(0., effective-self.start)/engine.spool_forward)
        state = replace(state, rudder_fraction=helm, engine_previous_gear=gear, engine_power=power)
        return Forecast(model, state, active, tuple(pending), self.phase.seconds, t)
