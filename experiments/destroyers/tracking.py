"""Measured stream branch for a narrow target on a fast starboard pass."""
from .motion import KNOT, Course, difference, unit
from .strike import safe, starboard
from .coverage import Footprint, Band
from .crossing import crossing_wave, MEASURED
from .intercept import solve
from wows_autopilot.control_rollout import Controls


def measured_case(sample, budget):
    if not sample.target or not sample.ship.tubes:
        return False
    p = sample.ship.tubes
    # The ordinary proof needs positive beam after timing and position error.
    # Use the continuous crossing proof for thin targets, not a ship-name rule.
    return (p.ammo_id in MEASURED and abs(p.speed_kn - 60.) < .01 and
            sample.target.width <= budget.position_error + budget.time_error *
            (p.speed_kn + sample.model.parameters.propulsion.max_forward) * KNOT)


def cue(sample, axis, helm, right, ahead, elapsed, budget, scene, used, pending, pursuit=False):
    from .pass_controller import Orders
    own, frame, ship = sample.self_state, sample.snapshot, sample.ship
    target = Footprint.centreline(sample.row['poses'][str(frame.target.uid)]['parameter'],
                                 frame.target, sample.target.heading)
    timing = MEASURED[ship.tubes.ammo_id]
    active = tuple(m for m in starboard(ship) if m.key not in used)
    if not active:
        return Orders('outbound', 4, 0)
    speed = ship.tubes.speed_kn * KNOT
    velocity = target.body.velocity
    along = velocity.dot(unit(axis))
    closing = max(.01, KNOT * own.speed_knots - along)
    # Forecast the centre ray and roll forward every new observation. For a
    # fast crossing aim beyond the present contact, even during reload ACK.
    window = -along * (max(.3, right) / speed + timing.effective_delays[1])
    if not pursuit:
        window = max(0., window)
    until = (ahead - window - KNOT * own.speed_knots * timing.pivot_s) / closing
    lead = min(1.25, max(.095, until - .5)) if not (used or pending) else .095
    if pursuit and ahead < .35:
        lead = .095
    trajectory = Course(sample.model, own, Controls(4, helm), 2.1, step=.1)
    forecasts = []
    # Shot delay is separate from motion of the pivot. The downstream solver
    # advances the target only, so there is no second shift of the firing point.
    moving_centre = target.inner_contact()
    for m in active:
        guess = solve(ship.tubes, m, trajectory.at(lead + timing.pivot_s),
                      moving_centre, lead + timing.effective_delays[1])
        if guess:
            forecasts.append(difference(guess.angle, own.heading_deg))
    if not forecasts:
        return Orders('track', 4, helm, reason='unreachable')
    # Use observed parallax only after alignment. During a swing the difference
    # from the camera contains traverse lag, which is not a calibration value.
    def bias(m):
        s = frame.status[m.key]
        error = difference(s.world_yaw, frame.camera)
        return error if s.aligned and abs(error) < 5. else 0.
    corrections = {m.key: bias(m) for m in active}
    desired = own.heading_deg + sum(forecasts) / len(forecasts) - sum(corrections.values()) / len(active)
    if pending:
        return Orders('pending', 4, helm, desired, reason='continuous_follow_during_ack')
    if (right <= 0 or abs(target.body.turn_dps) > 2.5 or abs(own.yaw_rate_deg_s) > 2.5
            or abs(own.rudder_fraction) > .09 or helm or sample.control.rudder
            or own.speed_knots < .65 * sample.model.parameters.propulsion.max_forward):
        return Orders('lead', 4, helm, desired, reason='positioning')
    if (until > 2.5 and (not pursuit or ahead > .15)) or ahead > 1.95:
        return Orders('lead', 4, helm, desired, reason='preposition')
    if (any(not s.aligned or not abs(difference(s.world_yaw, frame.camera)) < 5.
            for s in (frame.status[m.key] for m in active))
            or sample.row['camera']['isAnimating']):
        return Orders('align', 4, helm, desired, reason='waiting_for_tubes')
    band = crossing_wave(ship, active, trajectory, target, scene, 0., budget, corrections)
    exit_at = window - .28 if pursuit else 0.
    if band is None or band.lookahead <= exit_at:
        return Orders('lead', 4, helm, desired, reason='whole_spread_not_covered')
    camera = band.yaw + difference(frame.camera, band.yaw)
    margin = band.band.reserve - abs(camera - band.yaw)
    if margin <= 0 or not safe(band.at_yaw(camera), ship, target, scene):
        return Orders('align', 4, helm, band.yaw if pursuit else desired, reason='outside_confirmed_interval')
    if not used:
        pair = False
        # While the first group is in flight the unused mount continues to
        # traverse. Both possible orders must have a reachable second window.
        for gap in (.34, .42, .51, .65, .8, 1., 1.2):
            if gap > budget.max_gap:
                continue
            later = crossing_wave(ship, active, trajectory, target, scene, gap, budget, corrections)
            if later is None or later.lookahead <= exit_at:
                continue
            drift = difference(later.heading, band.heading)
            turn = min(m.dps for m in active) * max(0., gap - budget.time_error)
            permitted = later.band.intersect(Band(camera + drift - turn, camera + drift + turn))
            if permitted and abs(permitted.aim - camera) <= budget.camera_dps * gap:
                if safe(later.at_yaw(permitted.aim), ship, target, scene):
                    pair = True
                    break
        if not pair:
            return Orders('lead', 4, helm, desired, reason='second_group_unreachable')
    return Orders('release', 4, helm, desired, True, 'whole_spread_crossing', margin)
