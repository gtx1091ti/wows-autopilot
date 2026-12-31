"""Camera-only feed-forward of a changing relative point under native lock."""
from collections import deque
from dataclasses import dataclass
from math import ceil, hypot, isfinite
from .projection_geometry import project_native_point


class SightDrift:
    def __init__(self):
        self.rows = deque(maxlen=3)
        self.clear()

    def clear(self):
        self.rows.clear()
        self._before_step = None
        self.rising = (0., 0.)
        self.key = None
        self.range_step = None
        self.motor_rate = None

    def observe(self, measurement, lead, now):
        """Reproject successive offsets about *one* centre in *one* camera.

        Differences of the original screen pixels include own motion and
        mouse input. A fixed offset must yield zero even in a rapid pan.
        """
        t = measurement['observed_game_clock']
        offset = lead.get('offset_native_world')
        if (not offset or lead.get('observed_at') != t or
                not 0 <= now-t <= .075 or lead.get('final')):
            self.clear()
            return None
        key = (lead['context'], lead['target_id'], lead.get('contact_generation'),
               lead['aim_part'], (lead.get('impact_selection') or {}).get('anchor_m'))
        if self.key != key or self.rows and not 0 < t-self.rows[-1][0] <= .18:
            self.clear()
        self.key = key
        before_step, self._before_step = self._before_step, None
        previous_rise, self.rising = self.rising, [0., 0.]
        self.range_step = None
        self.motor_rate = None
        self.rows.append((t, tuple(offset), lead.get('flight_time_s')))
        if len(self.rows) < 3:
            return None
        center = measurement['position_native']
        xy = [project_native_point(measurement, tuple(v+d for v,d in zip(center,off)), now,
                                   allow_behind=True) for _,off,_ in self.rows]
        if any(p is None for p in xy):
            return None
        # On a transition between hull and water the query can briefly
        # change flight time without an equivalent change of target motion.
        # Only classify the first outlier after two agreeing measurements.
        # A second sample at the new range or a real body shift ends it.
        a,b,c = self.rows
        bridge = None
        if all(type(row[2]) in (int,float) and isfinite(row[2]) for row in self.rows):
            dt = c[0]-b[0]
            recent = abs(b[2]-a[2])/(b[0]-a[0])
            if abs(c[2]-b[2]) > .01+dt*max(.4,2.*recent):
                self._before_step = a
                cx,cy = measurement['principal_ui_pixels']
                self.range_step = (max(hypot(u-cx,v-cy) for u,v in xy[:2]),
                                   hypot(xy[2][0]-xy[1][0],xy[2][1]-xy[1][1]))
            elif (before_step and c[0]-before_step[0]<=.22 and
                  abs(c[2]-b[2])<=.01+dt*.4):
                # The new range persisted. Compare motion immediately before
                # and after the discontinuity in THIS camera, excluding the
                # crossing itself. Only the motor may use this estimate.
                bridge = project_native_point(measurement,
                    tuple(v+d for v,d in zip(center,before_step[1])),now,allow_behind=True)
        result, motor = [], []
        for i in (0, 1):
            first, last = (xy[j+1][i]-xy[j][i] for j in (0,1))
            a, b = (delta/(self.rows[j+1][0]-self.rows[j][0])
                    for j,delta in enumerate((first,last)))
            # The harmonic mean suppresses isolated changes in the lead.
            # A reversal is never carried across a camera correction.
            if a*b <= 0 or not isfinite(a+b):
                result.append(0.)
                rate = 0.
                if bridge is not None and a*b < 0:
                    shift = xy[0][i]-bridge[i]
                    earlier = shift/(self.rows[0][0]-before_step[0])
                    if earlier*b>0 and isfinite(earlier+b):
                        signal = min(abs(shift),abs(last))
                        rate = (2*earlier*b/(earlier+b))*signal**2/(signal**2+.25)
                motor.append(rate)
                continue
            joint = 2*a*b/(a+b)
            signal = min(abs(first),abs(last))
            weight = signal*signal/(signal*signal+.25)
            filtered = weight*joint
            result.append(filtered)
            # The press veto keeps the filtered rate. For the motor, brake
            # on slowing drift, but only follow a rising speed after two
            # consistent increases. A lone range step must not seed a rise.
            rate = filtered
            if not self.range_step:
                if abs(b) <= abs(a):
                    rate = b
                else:
                    self.rising[i] = b-a
                    if previous_rise[i]*b > 0 and signal >= 1. and abs(b) <= 2.*abs(a):
                        rate = .5*(b+filtered)
            motor.append(filtered+weight*(rate-filtered))
        if any(motor) and all(map(isfinite,motor)):
            self.motor_rate = tuple(motor)
        return tuple(result) if any(result) and all(map(isfinite,result)) else None


    def isolated_range_step(self, error, tolerance):
        """Keep the motor still for a single inconsistent near-centre reading."""
        if not self.range_step:
            return False
        prior,shift = self.range_step
        return (prior<=tolerance and shift>tolerance and
                tolerance<hypot(*error)<=3.*tolerance)


@dataclass(frozen=True, slots=True)
class TriggerAlignment:
    """A motor objective on the first eligible bank's clock. No fire authority."""
    zero_in: float
    press_in: float
    centre: tuple
    ray: tuple
    protect_feedback: bool = False

    def reserve_for_review(self, rate, period, age, settle, tolerance, duration):
        """Skip optional centring when the next settled read would miss the slot.

        A short movement can end between callbacks. Count whole camera reads
        and include readout and review time. Forecasting may keep the mouse
        still; it never makes either of the two measured rays eligible.
        """
        if (not self.protect_feedback or not period or self.press_in <= 0.
                or self.ray is None or not 0. < period <= .15):
            return False
        first_read = ceil((age + duration + settle) / period) * period
        if first_read + .003 <= self.press_in:
            return False
        for ray in (self.centre,self.ray):
            if (hypot(*ray)>tolerance or
                    hypot(*tracking_goal(ray,rate,age+self.press_in,tolerance))>.65*tolerance):
                return False
        return True

    def placement(self, error, forecast, velocity, period, age, settle, tolerance, *, feedback_horizon=None):
        # Even a two-packet trim needs a real post-input projection.
        # Work backwards from the intended first press. A healthy camera
        # only needs one such slot; use the latest one we can still reach.
        feedback=max(2./120.+settle,(feedback_horizon or period)-age)
        last=feedback<=self.press_in<feedback+period
        if self.zero_in<=0. or self.zero_in>.13+period:
            return None
        # The same target-relative point must work at both the validation
        # read and the expected zero. Centre the correction between them.
        arrival=tracking_goal(error,velocity,max(feedback_horizon or period,self.zero_in+age),tolerance)
        point=tuple((a+b)*.5 for a,b in zip(forecast,arrival))
        if last and self.ray is not None and hypot(*(a-b for a,b in zip(self.ray,self.centre)))<=tolerance:
            # Minimise the larger residual using the measured barrel ray.
            # Never introduce a fixed pixel offset or modify either test.
            point=tuple(p+.5*(r-c) for p,r,c in zip(point,self.ray,self.centre))
        return point,last


def tracking_goal(error, drift, seconds, tolerance):
    """Bound the motor demand, never the observed error or the point of impact."""
    if not drift or hypot(*error) > 6*tolerance:
        return error
    horizon = max(0., min(.13,seconds))
    dx, dy = (v*horizon for v in drift)
    length = hypot(dx,dy)
    factor = min(1.,1.6*tolerance/max(1.e-9,length))
    return error[0]+dx*factor, error[1]+dy*factor
