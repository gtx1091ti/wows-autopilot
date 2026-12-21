"""Closed-loop right-hand pass on a cleared 1v1 route. Pure decisions, no desktop access."""
from dataclasses import dataclass
from math import atan2, degrees
from .coverage import Band
from .intercept import solve
from .pursuit import chase_helm
from .motion import Course, KNOT, centre, difference, unit
from .strike import Budget, safe, starboard, wave
from wows_autopilot.control_rollout import Controls


@dataclass(frozen=True)
class Orders:
    phase: str
    gear: int | None = None
    helm: int | None = None
    yaw: float | None = None
    click: bool = False
    reason: str = ''
    reserve: float | None = None
    slot: int | None = None


def body_frame(sample, heading):
    delta = sample.target.body.point - centre(sample.self_state)
    return delta.dot(unit(heading + 90.)), delta.dot(unit(heading))


def corridor(sample, axis, right):
    """Approach the offset early, then recover the direction of the pass."""
    own = sample.self_state
    x, ahead = body_frame(sample, axis)
    velocity = sample.target.body.velocity
    across = velocity.dot(unit(axis + 90.))
    advance = velocity.dot(unit(axis))
    p = sample.model.parameters
    speed = KNOT * max(.78 * p.propulsion.max_forward, own.speed_knots)
    closing = max(.02, speed - advance)
    time_left = max(0., (ahead - .65) / closing)
    lateral = x + across * min(8., time_left) - right
    # Time for the rudder to cross neutral, counter the existing rotation
    # and remove course slip. A half-turn ramp spends half its time closing.
    angle = abs(difference(own.heading_deg, axis))
    turn_rate = degrees(speed / p.turning_radius_km)
    settle = 1 / p.rudder_rate_per_second + angle / max(1., turn_rate) + 1.6
    travel = speed * max(1., time_left - .85 * settle)
    desired = max(-58., min(58., degrees(atan2(lateral, travel))))
    if time_left <= settle + .9 or abs(lateral) <= .1:
        desired = 0.
    aim = axis + desired
    if abs(own.speed_knots) < 2.:
        projected = own.heading_deg
    else:
        projected = Course(sample.model, own, Controls(4, 0), 2.7, step=.18).at(2.7).heading_deg
    error = difference(aim, projected)
    if abs(error) < 1.65:
        return 0
    if abs(error) < 3.5 and own.yaw_rate_deg_s * error < 0:
        return 0
    return (1 if error > 0 else -1) * (2 if abs(error) > 8 else 1)


class StarboardPass:
    """No HE action exists here. A changed aim invalidates only that release.

    Timings refer to the current sample. The active side comes from calibrated
    hardpoints. Never send a second pulse on a timer alone.
    """
    def __init__(self, axis, *, right=.88, budget=Budget(trigger=.13, time_error=.025),
                 scene=None, pursuit=False, automatic_slot=False):
        self.axis = axis
        self.right = right
        self.budget = budget
        self.scene = scene
        self.pursuit = pursuit
        self.automatic_slot = automatic_slot
        self.requested_at = None
        self.confirmed_at = None
        self.check_at = -1.
        self.following = False
        self.previous = None
        self.started = None
        self.shots = []
        self.used = set()
        self.pending = None
        self.stopped = None
        self.lost_since = None

    def feedback(self, sample):
        if not self.pending:
            return None
        t, keys = self.pending
        newly = [k for k in keys if sample.ready.get(k) == 3]
        if len(newly) > 1:
            self.stopped = 'ambiguous_reload'
        elif len(newly) == 1:
            self.used.update(newly)
            self.pending = None
            if len(self.used) == 2:
                self.stopped = 'both_reloads'
            return newly[0]
        elif sample.row['time'] - t > 1.5:
            self.stopped = 'no_reload_receipt'
        return None

    def sent(self, sample):
        if self.pending or self.stopped or len(self.shots) >= 2:
            raise ValueError('no further torpedo input permitted')
        keys = {m.key for m in starboard(sample.ship)} - self.used
        if not keys or any(sample.ready[k] != 1 for k in keys):
            raise ValueError('launchers changed')
        self.shots.append(sample.row['time'])
        self.pending = sample.row['time'], keys

    def switched(self, epoch):
        if self.requested_at is not None or self.confirmed_at is not None:
            raise ValueError('no repeated slot toggle')
        self.requested_at = epoch

    def _prepare(self, sample, helm, mounts):
        """Predict a potential right-side pass before switching slots.

        This is only a preparation test. It never authorizes a release.
        """
        own, target, ship = sample.self_state, sample.target, sample.ship
        frame = sample.snapshot
        t = sample.row['time']
        bearing = (frame.target.point - centre(own)).bearing()
        if self.requested_at is not None:
            if t - self.requested_at > 1.25:
                return self._finish('missing_slot_receipt')
            return Orders('switching', 4, helm, reason='waiting_slot')
        if frame.selection.slot != 0 or frame.selection.torpedoes != ship.tubes.ammo_id:
            return self._finish('unexpected_slot')
        if t < self.check_at or not sample.settled:
            return Orders('approach', 4, helm, bearing, reason='preparing_route')
        self.check_at = t + .16
        seconds = max(180. / m.dps for m in mounts) + self.budget.switch + 1.
        route = Course(sample.model, own, Controls(4, helm), seconds, step=.2)
        for dt, future in zip(route.times, route.states):
            rel = target.at(dt) - centre(future)
            if not .45 < rel.norm() <= 2. or rel.dot(unit(future.heading_deg + 90)) < .3:
                continue
            if rel.norm() <= target.radius + .21:
                continue
            if any(m.ready_in > dt or not m.intact for m in (frame.status[m.key] for m in mounts)):
                continue
            # Only enter if the predicted course can actually expose both
            # starboard arcs and the water path has a positive observation.
            if (self.scene.terrain or self.scene.allies or self.scene.terrain is None
                    or self.scene.allies is None):
                continue
            shots = [solve(ship.tubes, m, future, frame.target, dt) for m in mounts]
            if all(s and m.can_fire(s.angle - future.heading_deg) for s, m in zip(shots, mounts)):
                return Orders('switch', 4, helm, reason='right_arc_predicted', slot=2)
        return Orders('approach', 4, helm, bearing, reason='preparing_route')

    def _finish(self, reason):
        self.stopped = reason
        return Orders('exit', 0, 0, reason=reason)

    def step(self, sample, *, narrow_verified, permit=True):
        if self.stopped:
            return self._finish(self.stopped)
        t = sample.row['time']
        if self.previous is not None and t <= self.previous:
            return Orders('hold', reason='old_sample')
        self.previous = t
        self.feedback(sample)
        if self.stopped:
            return self._finish(self.stopped)
        if not permit or self.scene is None or self.scene.terrain is None or self.scene.allies is None:
            return self._finish('route_or_authority_lost')
        if sample.target is None:
            if self.started is None:
                return Orders('wait', reason='no_visible_target')
            if self.lost_since is None:
                self.lost_since = t
            if t - self.lost_since > 1.:
                return self._finish('lost_target')
            return Orders('track', reason='unobserved')
        self.lost_since = None
        frame = sample.snapshot
        if not frame.in_control or not frame.course_clear:
            return self._finish('veto')
        if frame.target.uid != sample.row['opponent']:
            return self._finish('target_changed')
        own, ship, body = sample.self_state, sample.ship, sample.target
        x, ahead = body_frame(sample, self.axis)
        pending = self.pending
        spacing = (body.body.point - centre(own)).norm()
        # Training rendezvous. Until the opponent's actual public trajectory
        # is on the outbound leg there is nothing to chase.
        if self.pursuit and not self.following:
            # Schedule the turn so the target is still ahead when the
            # starting turn completes. Faster targets need less of a head start.
            projected = body.body.velocity.dot(unit(self.axis))
            threshold = min(.4, max(-1.15, 4.4 - 54. * projected))
            if not sample.settled or ahead < threshold or projected < .04:
                return Orders('wait', reason='waiting_for_pass')
            if abs(difference(body.heading, self.axis)) > 12. or abs(body.body.turn_dps) > 2.:
                return Orders('wait', reason='waiting_for_course')
            self.axis = body.heading
            self.following = True
            x, ahead = body_frame(sample, self.axis)
        along = body.body.velocity.dot(unit(self.axis))
        horizon = max(.5, abs(x)) / (ship.tubes.speed_kn * KNOT) + 1.
        exit_at = -max(1.55, along * horizon + .4) if self.pursuit else -.05
        if spacing < body.radius + .21 or (ahead < .85 and x < body.radius + .31):
            return self._finish('unsafe_pass')
        if ahead < exit_at or (self.started is not None and t - self.started > 120.):
            return self._finish('passed')
        mounts = [m for m in starboard(ship) if m.key not in self.used]
        if any(not frame.status[m.key].intact or not m.measured for m in mounts):
            return self._finish('invalid_tube')
        if self.started is None:
            if not sample.settled:
                return Orders('wait', reason='warming_motion')
            if any(sample.ready[m.key] != 1 for m in mounts):
                return Orders('wait', reason='loading')
            self.started = t
        if not narrow_verified:
            return self._finish('unknown_spread')
        from .tracking import measured_case, cue
        calibrated = measured_case(sample, self.budget)
        if self.pursuit:
            helm = chase_helm(sample, self.axis, self.right, narrow=calibrated)
        else:
            helm = corridor(sample, self.axis, self.right) if ahead > .72 else 0
        if not frame.selection.matches('torpedo', ship.tubes.ammo_id):
            if not self.automatic_slot or self.confirmed_at is not None:
                return self._finish('not_torpedo')
            return self._prepare(sample, helm, mounts)
        if self.confirmed_at is None:
            self.confirmed_at = t
        if not sample.settled:
            return Orders('track', 4, helm, reason='warming_motion')
        if pending and not calibrated:
            return Orders('pending', 4, helm, reason='wait_reload')
        if not pending and any(sample.ready[m.key] != 1 for m in mounts):
            return self._finish('uncommanded_state_change')
        # Locking onto the target is separate from lining up for the pass.
        if not frame.lock:
            return Orders('acquire', 4, helm, (body.body.point - centre(own)).bearing(),
                          reason='lock_required')
        if calibrated and spacing <= 3.4:
            return cue(sample, self.axis, helm, x, ahead, t - self.started,
                       self.budget, self.scene, self.used, pending, self.pursuit)
        if self.used and t - self.shots[-1] < .41:
            return Orders('pending', 4, helm, reason='first_wave')
        if spacing > 3.4:
            return Orders('approach', 4, helm, (body.body.point - centre(own)).bearing())
        if any(abs(v) > 0 for v in (sample.control.rudder, helm)) and spacing > 2.2:
            return Orders('approach', 4, helm, (body.body.point - centre(own)).bearing())
        return self._aim(sample, mounts, x, ahead, helm)

    def _aim(self, sample, mounts, x, ahead, helm):
        frame, own, body = sample.snapshot, sample.self_state, sample.target
        ship, battery = sample.ship, sample.ship.tubes
        # Forecast a steady, cleared leg. Only the real turn estimate in that
        # leg is allowed to condition a release.
        vx = body.body.velocity.dot(unit(self.axis + 90))
        vn = body.body.velocity.dot(unit(self.axis))
        turn = body.body.turn_dps
        if abs(turn) > 2.5 or abs(vx) > .055:
            return Orders('track', 4, helm, reason='maneuvering_target')
        # A straight-line estimate is only used to prepare the sight.
        # The actual wave gate below retains observed turn rate and translation.
        speed = battery.speed_kn * KNOT
        closing = max(.01, own.speed_knots * KNOT - vn)
        goal = max(.18, -vn * max(.3, x) / speed + .22)
        if self.used:
            goal = max(.08, goal - closing * .92)
        lead = min(2.4, max(0., (ahead - goal) / closing))
        nominal = self.budget.trigger
        horizon = max(nominal + 1.8, lead + .55)
        course = Course(sample.model, own, Controls(4, helm), horizon, step=.1)
        predicted = max(nominal, lead)
        angles = []
        for m in mounts:
            result = solve(battery, m, course.at(predicted), frame.target, predicted)
            if result:
                angles.append(difference(result.angle, own.heading_deg))
        if not angles:
            return Orders('track', 4, helm, reason='no_solution')
        desired = own.heading_deg + sum(angles) / len(angles)
        if (ahead > goal + closing * .55 or helm or sample.control.rudder
                or abs(own.yaw_rate_deg_s) > 2.5 or own.speed_knots < .65 * sample.model.parameters.propulsion.max_forward):
            return Orders('lead', 4, helm, desired, reason='positioning')
        active = wave(ship, mounts, course, body, self.scene, nominal, self.budget)
        if not active:
            return Orders('lead', 4, helm, desired, reason='outside_fan')
        if active.lookahead <= 0 and not self.used:
            return Orders('track', 4, helm, reason='no_pair_before_pass')
        if not self.used:
            # Both possible first choices must leave a second shot. Retain the
            # chosen bearing through the final sequential launch of group one.
            permitted = None
            for dt in (.65, .75, .9, 1., 1.15, 1.25):
                if dt > self.budget.max_gap or dt < self.budget.acknowledgement + nominal:
                    continue
                later = wave(ship, mounts, course, body, self.scene, nominal + dt, self.budget)
                if not later or later.lookahead <= 0 or not safe(later, ship, body, self.scene):
                    continue
                available = dt - .4 - 2 * self.budget.time_error
                if available <= 0:
                    continue
                cap = min(self.budget.camera_dps, min(m.dps for m in mounts)) * available
                drift = difference(later.heading, active.heading)
                required = Band(later.band.low - drift - cap, later.band.high - drift + cap)
                possible = active.band.intersect(required)
                if possible and (permitted is None or possible.reserve > permitted.reserve):
                    permitted = possible
            if not permitted:
                return Orders('lead', 4, helm, desired, reason='second_group_unreachable')
        else:
            permitted = active.band
        desired = permitted.aim
        if any(not frame.status[m.key].aligned for m in mounts) or sample.row['camera']['isAnimating']:
            return Orders('align', 4, helm, desired, reason='waiting_for_tubes')
        margin = permitted.reserve
        for m in mounts:
            actual = frame.status[m.key].world_yaw
            miss = abs(difference(actual, desired))
            margin = min(margin, permitted.reserve - miss)
            if margin <= 0 or not safe(active.at_yaw(desired + difference(actual, desired)),
                                        ship, body, self.scene):
                return Orders('align', 4, helm, desired, reason='outside_confirmed_interval')
        if abs(difference(frame.camera, desired)) > permitted.reserve:
            return Orders('align', 4, helm, desired, reason='camera_outside_interval')
        return Orders('release', 4, helm, desired, True, 'all_lanes_covered', margin)
