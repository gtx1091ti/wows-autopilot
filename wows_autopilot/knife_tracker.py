"""Rendered-pose forecast for two-sided torpedo fire control. No inputs or release authority.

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
from .knife_motion import HelmResponse, MAX_STEP, rotation
from .knife_geometry import Change, Course, KNOT, XY, difference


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


class HullTracker:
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
