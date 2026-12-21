"""Parallel approach in an already cleared, single-target training corridor."""
from math import atan2, copysign, degrees

from .motion import Change, Course, KNOT, centre, difference, unit
from wows_autopilot.control_rollout import Controls

# Existing training input interval plus the next observation at nominal 60 Hz.
KEY_INTERVAL = .22
DETENT = KEY_INTERVAL + 1 / 60


def coast(sample):
    """Estimate the pose after centring, preserving the actual turn and slip.

    From full rudder we must pass through the half detent. Neither detent is
    the actual rudder angle. Include one drift time constant after travel.
    """
    control = sample.control.rudder
    model = sample.model
    shift = 1 / model.parameters.rudder_rate_per_second
    slip = model.kinematics.get('course_slip_tau_s', model.parameters.yaw_tau)
    duration = shift + slip + model.parameters.yaw_tau
    step = min(DETENT, shift / 6)
    half = int(control / 2)
    changes = (Change(DETENT, rudder=0),) if half else ()
    return Course(model, sample.self_state, Controls(4, half), duration,
                  changes=changes, step=step).at(duration), duration


def chase_helm(sample, axis, right, *, narrow):
    """Return the discrete rudder command. No slot or release authority.

    For a closing leg with slope decreasing to zero, the integrated lateral
    travel is about L*tan(a)/2. Penalize the tangent as the remaining leg
    becomes short compared with the turning radius. Tend to parallel as
    the available straight length L runs out. Do not divide by a nearly
    zero or negative closing rate when both ships have similar speed.
    """
    body = sample.target.body
    p = sample.model.parameters
    speed = p.propulsion.max_forward * KNOT
    radius = p.turning_radius_km
    forecast, delay = coast(sample)
    rel = body.point + body.velocity * delay - centre(forecast)
    side, nose = unit(axis + 90.), unit(axis)
    # Large targets use the broad release gate while still slightly ahead.
    # Smaller targets may be fired on abeam, as in the crossing solver.
    station = 0. if narrow else .18
    length = max(0., rel.dot(nose) - station)
    closing = max(.02, speed - body.velocity.dot(nose))
    time_left = length / closing
    travel = speed * time_left
    dx = rel.dot(side) - right + body.velocity.dot(side) * min(time_left, 8.)
    angle = degrees(atan2(2. * dx * travel, travel**2 + (.8 * radius)**2))
    error = difference(axis + angle, forecast.heading_deg)
    current = sample.control.rudder
    # A small correction should be allowed to finish. Returning from full
    # helm and starting a fresh turn incur different angular increments.
    rate = degrees(speed / radius)
    if error * current < 0 or abs(error) < rate * DETENT * (.45 if current else 1.05):
        return 0
    if abs(current) == 1 and abs(error) < rate * .5 / p.rudder_rate_per_second:
        return current
    return int(copysign(2, error))
