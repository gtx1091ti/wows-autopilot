"""Online body and course estimation for a single continuous observation channel.

No ship ids, weapon decisions, wall clock, or assumptions about the next order.
The nominal hull and measured response only constrain the continuation.
"""
from math import atan2, cos, exp, expm1, hypot, isfinite, pi, remainder, sin
from .motion_moments import Moments
from .vessel_motion import KNOT, Movement, clamp, gain


def _unit(a):
    return max(0., min(1., a))


def _blend(a, b, weight):
    return a+(b-a)*weight


def _arc(a, b, weight):
    return a+remainder(b-a, 2*pi)*weight


def _translation(fit, noise, gain_scale):
    u = fit.velocity
    v = abs(u)
    accel = u.conjugate()*fit.acceleration/max(1.e-9, v)
    # Multiplying the residual by a derivative scale is essential: a tiny
    # position error need not be a tiny acceleration error.
    sigma = hypot(noise, .71*fit.residual)
    sa = sigma*fit.curvature_scale
    a = clamp(accel.real, -.012, .012)*gain(gain_scale, sa)
    return v, a, sa, sigma*fit.slope_scale, -accel.imag/max(.008, v)


def _attitude(fit, age, max_slew):
    noise = max(.00055, fit.residual)*fit.curvature_scale
    change = fit.acceleration.real
    change = clamp(change*gain(change, 1.4*noise+.001), -max_slew, max_slew)
    rate = fit.velocity.real + (fit.age+age)*change
    heading = fit.position.real + age*(fit.velocity.real+change*(fit.age+.5*age))
    return heading, rate, change, noise


def _correct(previous, current, dt, noise, measured_velocity_error):
    """Propagate to now, then blend innovations. Never sleep or hold the last point."""
    if previous is None or not 0 < dt <= .65:
        return current
    p, q = previous, current
    predicted_speed = p.speed_at(dt)
    dv = abs(q.speed-predicted_speed)
    damp = .85*(.15+_unit((noise-.000025)/.00029))
    damp *= 1.-.8*_unit((dv/(.005+2*measured_velocity_error))**2)
    new_rate = p.sustained_rate+(p.yaw_rate-p.sustained_rate)*exp(-dt/p.yaw_tau)
    agreement = 1.-.8*_unit((abs(q.yaw_rate-new_rate)/.015)**2)

    def fraction(response):
        return -expm1(-dt/max(.006, response))

    rate = _blend(new_rate, q.yaw_rate, fraction(.15*agreement))
    end_rate = _blend(p.sustained_rate, q.sustained_rate, fraction(.30*agreement))
    drift = _blend(p.drift_change*exp(-dt/p.drift_tau), q.drift_change, fraction(.30*agreement))
    course = _arc(p.course_at(dt), q.course, fraction(.18*max(.25, damp)*agreement))
    speed = _blend(predicted_speed, q.speed, fraction(.32*damp))
    accel = _blend(p.acceleration*exp(-dt/p.speed_tau), q.acceleration, fraction(.48*damp))
    tau = _blend(p.speed_tau, q.speed_tau, fraction(.48*damp))
    return Movement(q.time, q.x, q.north, q.heading, course, speed, accel, tau,
                    rate, end_rate, q.yaw_tau, drift, q.drift_tau, q.error_km,
                    q.velocity_error, q.turn_error)


class ResponseEstimator:
    """Coupled surge, drift and yaw with independent observation clocks."""

    __slots__ = ('hull', 'limit', 'recent', 'fast', 'slow', 'bow', 'long_bow',
                 'angle', 'state', 'fast_residual', 'mean_acceleration', 'turn_load',
                 'bow_period', 'bow_deviation', 'recent_effort', 'recent_speed')

    def __init__(self, hull, limit, *, sparse=False):
        self.hull, self.limit = hull, limit
        self.recent = Moments(.36 if sparse else .16)
        self.fast = Moments(.84 if sparse else .35)
        self.slow = Moments(1.75 if sparse else 1.1)
        self.bow = Moments(.60 if sparse else .35)
        self.long_bow = Moments(1.45 if sparse else 1.1)
        self.angle = self.state = None
        self.bow_period = self.bow_deviation = 0.
        self.recent_effort = self.recent_speed = 0.
        self.fast_residual = self.mean_acceleration = self.turn_load = 0.

    def heading(self, clock, angle):
        if self.bow.time is not None and clock <= self.bow.time:
            return
        if self.angle is not None:
            interval = clock-self.bow.time
            if 0. < interval <= 1.1:
                if not self.bow_period:
                    self.bow_period = interval
                else:
                    self.bow_deviation = _blend(self.bow_deviation, abs(interval-self.bow_period), .25)
                    self.bow_period = _blend(self.bow_period, interval, .25)
            angle = self.angle + remainder(angle-self.angle, 2*pi)
        self.angle = angle
        self.bow.add(clock, angle)
        self.long_bow.add(clock, angle)

    def posture_confirmed(self, motion):
        if self.bow.time is None or motion.time != self.fast.time:
            return False
        delay = motion.time-self.bow.time
        if not 0. <= delay:
            return False
        if delay <= .5:
            return True
        # A .8 s marker cadence is valid only after independent marker
        # updates have demonstrated it. The current precision centre is still
        # mandatory. Bound *uncertainty* in the body points, not the yaw itself.
        if (self.bow.count < 3 or self.hull.length_m <= 0 or
                delay > min(1.1, self.bow_period+2.*self.bow_deviation+.12)):
            return False
        acceleration = abs(motion.sustained_rate-motion.yaw_rate)/motion.yaw_tau
        angle_error = delay*(motion.turn_error+.5*delay*acceleration)
        return motion.error_km + self.hull.length_m*.001*angle_error <= .010

    def position(self, clock, x, north, weight=1.):
        value = complex(x, north)
        self.recent.add(clock, value, weight)
        self.fast.add(clock, value, weight)
        self.slow.add(clock, value, weight)

    def _exit_trend(self, clock, speed, nominal, helm, effort, slip, change,
                    measured, noise, acceleration, tau, confidence):
        """Estimate continuing recovery from a turn, not a new engine order.

        The same yaw can be an entry or an exit. Carry the earlier load
        and the speed the hull has actually reached. Require a measured
        positive trend before using either. Braking, renewed helm and
        little headroom below rated speed all reduce this continuation.
        """
        dt = clock-self.state.time if self.state else 0.
        load = effort*gain(slip, .026)
        self.recent_effort = max(load, self.recent_effort*exp(-dt/7.))
        self.recent_speed = max(speed, _blend(self.recent_speed, speed, -expm1(-dt/12.)))
        headroom = max(0., nominal-speed)
        recovering = max(0., measured, acceleration)
        if not headroom or not recovering or self.recent_effort <= load:
            return acceleration, tau
        weight = gain(self.recent_effort-load, .10)*gain(.45, effort)*gain(.006, change)
        weight *= _unit(headroom/(.35*nominal))*gain(speed, .028)*_unit(1.65*speed/nominal)
        positive = max(gain(max(0., measured), .0005+.35*noise),
                       gain(max(0., acceleration), .0004))
        prior = _unit((self.recent_speed-speed)/max(.005, .13*nominal))
        weight *= (.8+.2*positive)*gain(.0014, min(0., measured))
        weight *= max(positive, prior)*gain(recovering, .00042)
        weight *= gain(.00075, min(0., acceleration))*gain(.00075, min(0., measured))
        # The resolved portion of surge already includes the effect.
        weight *= 1.-confidence
        restored = min(.0045, headroom/max(5.,tau))*min(1., .24+6.4/helm)
        return (_blend(acceleration, max(acceleration, restored), weight),
                _blend(tau, max(tau, 5.), weight))

    def solve(self, *, sparse=False, bearing=None):
        fast, slow = self.fast.fit(), self.slow.fit()
        clock = self.fast.time
        if not fast or not slow or self.fast.count < 3:
            return None
        if self.state is not None and clock <= self.state.time:
            return self.state
        nominal = self.hull.rated_knots*KNOT or self.limit*.85
        radius = self.hull.radius_m*.001 or 1.
        helm = self.hull.rudder_time_s or 16.
        age = clock-self.fast.start
        durable = _unit((age-1.8)/1.5)
        limit = min(.086, 2*nominal/max(.5, radius)/max(2., helm*.34))
        bow, long_bow = self.bow.fit(), self.long_bow.fit()
        if bow and long_bow:
            dt = clamp(clock-self.bow.time, 0., min(1.1,max(.5,self.bow_period+2.*self.bow_deviation+.12)))
            h, r, change, uncertainty = _attitude(bow, dt, 1.8*limit)
            h1, r1, a1, _ = _attitude(long_bow, dt, 1.8*limit)
            recent_turn = gain(r-r1, max(.0035, uncertainty*(bow.age+dt)*.8))
            turn_weight = .7*durable*(1.-.95*recent_turn)*(1.-.8*gain(change, limit*.32))
            h = _arc(h, h1, turn_weight)
            r = _blend(r, r1, turn_weight)
            slew = _blend(change, a1, turn_weight)
        else:
            h = self.angle if self.angle is not None else atan2(fast.velocity.real, fast.velocity.imag)
            r = slew = change = 0.
            uncertainty = .07
        if not isfinite(r) or abs(r) > .30:
            return None

        # The tangent of the fitted chord precedes the last observation.
        # Estimate longitudinal change separately from centripetal acceleration.
        floor = .0025 if sparse else .00017
        vf, af, se, sv, curve = _translation(fast, floor, .0025)
        vs, a_slow, se_slow, _, curve_slow = _translation(slow, floor, .0025)
        vf *= 1+.25*min(.16, (fast.age*(bow.velocity.real if bow else r))**2)
        vs *= 1+.25*min(.16, (slow.age*(long_bow.velocity.real if long_bow else r))**2)
        mismatch = vf-vs-a_slow*(slow.age-fast.age)
        divergence = gain(af-a_slow, .00075+se)
        continuity = durable*(1.-gain(mismatch, .0026+sv*1.7))*(1.-.85*divergence)
        acceleration = _blend(af, a_slow, .6*continuity)
        speed = vf + acceleration*fast.age
        broader = vs+a_slow*slow.age
        agreement = durable*(1.-gain(speed-broader, .001+2*sv))*(1.-divergence)
        speed = _blend(speed, broader, agreement*gain(sv, .001)*.8)
        recent = self.recent.fit()
        if recent and not sparse:
            vj, _, _, sj, _ = _translation(recent, floor, .0025)
            # A change in propulsion first disagrees with the velocity
            # expected at the recent tangent. Look for a matching change in
            # acceleration before displacing the sustained estimate.
            innovation = vj-(vf+acceleration*(fast.age-recent.age))
            surprise = gain(innovation, .00125+.5*sj)
            jerk = clamp((af-a_slow)*fast.age/max(.6, slow.age-fast.age), -.0025, .0025)
            acceleration = _blend(acceleration, af+jerk, .40*surprise*divergence)
            trust = .6*gain(.0014, sj)
            trust += (1.-trust)*.2*(surprise+divergence)
            speed = _blend(speed, vj+recent.age*acceleration, trust)
        if vf > self.limit*1.1 or speed > self.limit*1.15:
            return None
        speed = clamp(speed, 0., self.limit)
        # A change in motion never toggles the entire forecast on one threshold.
        sa = _blend(se, se_slow, continuity)
        a = clamp(acceleration, -.010, .010)*gain(acceleration, .8*sa)
        load = _unit(abs(r)*radius/max(.008, speed))
        pressure = load*load*_unit((speed/nominal-.42)*2.8)
        persistent = continuity*gain(a_slow, .0002+se_slow)
        evidence = gain(.0007, sa)*(.65+.35*persistent)
        # An observed net deceleration can persist for many seconds. Give it
        # that support only when it dominates the measured acceleration noise.
        # The rest of the time, turn entry, rudder reversal and a new power
        # trend shorten the continuation horizon without an on/off step.
        changing = gain(af-a_slow, .0007+se)
        opposing = _unit(-a_slow*af/(1.e-6+af*af))
        strong = gain(.00015, fast.residual)*gain(af, 2.5*se)
        confirmed = strong*(.85+.15*gain(a_slow, se_slow))*(1.-.55*opposing)
        brief = (.2+4.*evidence)*(1.-.7*pressure)*(1.-.60*changing)*(1.-.72*gain(change, .005))
        speed_tau = max(.08, _blend(brief, 12.*(1.-.65*pressure), confirmed))
        a = _blend(a, clamp(af, -.009, .009), .4*confirmed)

        if recent and not sparse:
            # Resolve a fresh speed change from the shortest tangent only
            # when both it and the longer arc are spatially coherent. A
            # sub-pixel step in a noisy range history carries little weight.
            vj, aj, recent_noise, _, _ = _translation(recent, .000008, .0035)
            coherent = gain(.000055, recent.residual)*gain(.00018, fast.residual)
            resolved = coherent*gain(aj, .00044+recent_noise*1.2)
            a = _blend(a, clamp(aj, -.013, .013), resolved)
            speed = clamp(_blend(speed, vj+recent.age*aj, .7*resolved), 0., self.limit)
            speed_tau = _blend(speed_tau, 9.*(1.-.62*pressure), resolved)

        # The tangent can still turn left when the bow is already coming
        # back to starboard. The relative angle is an independently evolving
        # state, never a fixed pivot point or a forced copy of bow yaw.
        rbar = bow.velocity.real if bow else r
        sr = long_bow.velocity.real if long_bow else r
        observed = _blend(rbar, curve, gain(.011, se/max(.008, vf)))
        slower = _blend(sr, curve_slow, gain(.011, se_slow/max(.008, vs)))
        course = atan2(fast.velocity.real, fast.velocity.imag)+fast.age*observed
        wide_course = atan2(slow.velocity.real, slow.velocity.imag)+slow.age*slower
        course_error = se/max(.008, vf)
        wc = durable*gain(course_error, .017)*(1.-.8*gain(change, .005))
        wc *= 1.-.85*gain(remainder(course-wide_course, 2*pi), .02+course_error)
        course = _arc(course, wide_course, wc)
        if sparse and bearing and speed > .003 and hypot(*bearing) > .003:
            prior_course = atan2(*bearing)
            course = _arc(course, prior_course, .45*gain(.15, remainder(prior_course-course, 2*pi)))
        slip = remainder(h-course, pi)
        end_rate = clamp(r+.2*slew, -.25, .25)
        slip_lag = .25+2.5*_unit(speed/nominal)**2.2
        slide = (.65*clamp(rbar-observed, -.11, .11)
                 +clamp(slip_lag*end_rate-slip, -.25, .25)*gain(change, .005))
        if speed < .01:
            slide *= _unit(speed/.01)
        if not sparse and bow:
            # Additional lateral work since the tangent, not a second
            # application of the complete observed turn loss. On recovery
            # only the released part is available for renewed acceleration.
            earlier = h-r*fast.age+.5*slew*fast.age*fast.age
            prior_slip = remainder(earlier-atan2(fast.velocity.real,fast.velocity.imag), pi)
            now_load = max(0., sin(slip)*r)
            old_load = max(0., sin(prior_slip)*rbar)
            surge = _unit((speed/nominal-.50)/.32)*gain(.0027,max(0.,af))
            extra = 6.4*speed*max(0.,now_load-old_load)*surge*(1.-.6*confirmed)
            freed = (.4*speed*max(0.,old_load-now_load)*_unit((1.04-speed/nominal)*2.5)
                     *gain(.003,min(0.,a)))
            effect = freed-extra
            weight = gain(effect,.0008)
            speed_tau = _blend(speed_tau,3.4,weight)
            if a*effect < 0.:
                a *= 1.-.4*weight
            a = clamp(a+effect,-.010,.012)
            # Incipient turn resistance is visible in yaw before it is
            # resolved by longitudinal samples. Discount only *uncertain*
            # continued acceleration on a rising turn. A clean, measured
            # acceleration under power still has priority.
            if recent and a > 0. and r*change > 0.:
                effort = _unit((abs(r)+3.*abs(change))*radius/max(.015,speed))
                ambiguous = gain(recent.residual,.000042)*(1.-.85*resolved)
                turn_in = effort*effort*ambiguous*gain(change,.003)*gain(r,.001)
                speed_tau *= max(.12,1.-.95*turn_in)
                a *= 1.-.4*turn_in
            if cos(h-course) > 0. and speed > .003:
                a, speed_tau = self._exit_trend(clock, speed, nominal, helm, load, slip,
                                                change, af, se, a, speed_tau,
                                                max(confirmed, resolved if recent else 0.))
            else:
                self.recent_speed = self.recent_effort = 0.
            # A rapidly changing yaw is poor evidence for sustaining its
            # instantaneous peak throughout a long flight. Keep current
            # yaw and constant arcs intact. Only temper the continuation.
            transient = gain(change, .005)*gain(r, .02)*gain(.020, uncertainty)
            end_rate *= 1.-.30*transient*gain(r*radius, .025)
        position_error = max(floor, fast.residual)
        velocity_error = max(.0001, hypot(sv, fast.age*sa))
        turn_error = min(.15, max(.0005, uncertainty*(bow.age if bow else 1.)))
        q = Movement(clock, fast.position.real, fast.position.imag, h, course,
                     speed, a, speed_tau, r, end_rate, .85, slide, 1.,
                     position_error, velocity_error, turn_error)
        if self.state:
            q = _correct(self.state, q, clock-self.state.time, fast.residual, sv)
        # Bound the entire future speed law, including a possible blend of
        # an older time constant and a new acceleration estimate.
        speed = clamp(q.speed, 0., self.limit)
        tau = q.speed_tau
        a = clamp(q.acceleration, -speed/tau, (self.limit-speed)/tau)
        self.fast_residual = fast.residual
        self.mean_acceleration = a_slow
        self.turn_load = load
        self.state = Movement(clock, q.x, q.north, q.heading, q.course, speed, a,
                              tau, q.yaw_rate, q.sustained_rate, q.yaw_tau,
                              q.drift_change, q.drift_tau, position_error,
                              velocity_error, turn_error)
        return self.state
