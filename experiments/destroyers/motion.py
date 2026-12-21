"""Offline comparison and the shared knife-destroyer kinematics."""
from wows_autopilot.knife_geometry import (
    KNOT, XY, unit, centre, origin, difference, Contact, Change, EffectChange,
    Course, Controls, MotionState, _transition,
)


def release_course(sample, helm, duration):
    """The ordinary pilot has no pending-history estimate. Replay can supply one."""
    clock = getattr(sample, 'helm_forecast', None)
    order = Controls(4, helm)
    if clock is None:
        return Course(sample.model, sample.self_state, order, duration, step=.1)
    if (clock.epoch != sample.row['time'] or clock.model is not sample.model
            or centre(clock.initial) != centre(sample.self_state)):
        raise ValueError('stale launch projection')
    if order != sample.control:
        # This pass is changing helm. It can prepare the sight only.
        return Course(sample.model, sample.self_state, order, duration, step=.1)
    return clock.course(duration)
