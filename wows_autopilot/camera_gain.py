"""Bounded gain adjustment between completed strokes of one held aim."""
from math import isfinite


def gain_after_stroke(current,before_error,after_error,sent_counts):
    if not all(isfinite(v) for values in (current,before_error,after_error,sent_counts) for v in values):
        raise ValueError('finite completed-stroke observations required')
    updated=list(current);observed=[]
    for axis in (0,1):
        if current[axis]<=0:raise ValueError('positive camera gain required')
        gain=(before_error[axis]-after_error[axis])/sent_counts[axis] if abs(sent_counts[axis])>=16 else None
        observed.append(gain)
        # Small or sign-inconsistent strokes cannot distinguish native tracking
        # and projection noise from a camera response measurement.
        if gain is not None and .15<=gain<=3.:
            bounded=max(current[axis]/1.5,min(current[axis]*1.5,gain))
            updated[axis]=.25*current[axis]+.75*bounded
    return tuple(updated),tuple(observed)
