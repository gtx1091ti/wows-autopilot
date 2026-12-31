"""Register a persistent contact to the current precise sight, never to a gun."""
from math import atan2, cos, hypot, isfinite, pi, remainder, sin

from .vessel_motion import Movement, KNOT, clamp, gain


def _registration(contact, t, x, n, heading):
    track = contact.map
    model = track.state
    if (model is None or contact.pending_return or not contact.visible or
            not 0. <= t-model.time <= .85 or track.bow.time is None or
            not 0. <= t-track.bow.time <= .85 or track.fast.count < 3):
        return None
    age = t-model.time
    px, pn, h = model.forecast(age)
    if (hypot(x-px, n-pn) > .010 + min(.018, 2.*model.error_at(age)) + .2*model.speed or
            abs(remainder(heading-h, 2*pi)) > .08+age*model.turn_error):
        return None
    return model, age


def _merge(model, age, fine, span, limit):
    """Use a registered prior for preaim. Never average positions from unlike clocks."""
    if not fine:
        return model
    distance = hypot(*(a-b for a,b in zip(model.velocity, fine.velocity)))
    uncertainty = max(.00045, model.velocity_error+age*.002)
    weight = (gain(fine.velocity_error, uncertainty) * gain(.008, distance)
              * clamp(1.-span/1.75, 0., 1.))
    now = model.speed_at(age)
    speed = fine.speed + weight*(now-fine.speed)
    course = fine.course + weight*remainder(model.course_at(age)-fine.course, 2*pi)
    acceleration=clamp(fine.acceleration,-speed/fine.speed_tau,(limit-speed)/fine.speed_tau)
    return Movement(fine.time, fine.x, fine.north, fine.heading, course, speed,
        acceleration, fine.speed_tau, fine.yaw_rate, fine.sustained_rate,
        fine.yaw_tau, fine.drift_change, fine.drift_tau, fine.error_km,
        fine.velocity_error, fine.turn_error)


def _reacquire(previous, state, t, span, x, n, heading, limit):
    """A coasting sight can inform preaim only while corroborated by the map."""
    age=t-previous.time
    if not 0. < age <= 5.:
        return state
    px,pn,h=previous.forecast(age)
    error=previous.error_at(age)
    residual=hypot(px-x,pn-n)
    if (residual > min(.04,.005+2.*error) or abs(remainder(heading-h,2*pi))>.10):
        return state
    # Decay smoothly before the first independent registration is possible.
    trust=gain(.010,error+residual)*max(0.,1.-span/.35)
    if not trust:
        return state
    velocity=state.speed+trust*(previous.speed_at(age)-state.speed)
    course=state.course+trust*remainder(previous.course_at(age)-state.course,2*pi)
    accel=clamp(state.acceleration,-velocity/state.speed_tau,(limit-velocity)/state.speed_tau)
    return Movement(t,x,n,state.heading,course,velocity,accel,state.speed_tau,
                    state.yaw_rate,state.sustained_rate,state.yaw_tau,
                    state.drift_change,state.drift_tau,state.error_km,
                    max(state.velocity_error,previous.velocity_error),
                    max(state.turn_error,previous.turn_error))


def _agrees(model, age, fine, flight, length_m):
    if not .1 <= flight <= 15 or not fine:
        return False
    # Compare unblended physical transport on the same future interval. No
    # permission follows from just matching the target's position at t=0.
    x0, n0 = model.displacement(age)
    x1, n1 = model.displacement(age+flight)
    u, v = fine.displacement(flight)
    if not length_m:
        return False
    # In this arena each physical metre spans two map metres. The furthest
    # possible body point is therefore length_m map metres from the centre.
    alpha = model.heading + model.turn_at(age+flight)
    beta = fine.heading + fine.turn_at(flight)
    east = .001*length_m*(sin(alpha)-sin(beta))
    north = .001*length_m*(cos(alpha)-cos(beta))
    dx, dn = x1-x0-u, n1-n0-v
    return max(hypot(dx+east, dn+north), hypot(dx-east, dn-north)) <= .010


def observe(contact, measurement, ref, clock, context, tick, unit, flight):
    """Return the selected body's motion only after an independent sight reading."""
    t = measurement['observed_game_clock']
    if not 0 <= clock-t <= .25:
        raise ValueError('target motion measurement expired')
    point = measurement['position_native']
    x, n = point[0]*unit, point[2]*unit
    raw = ref['map_position']
    angle = raw['yaw']
    if not all(isfinite(v) for v in (t, x, n, angle)):
        raise ValueError('finite target measurement required')
    marker = raw.get('position') or {}
    fix = (marker.get('x'), marker.get('y'), angle)
    screen = ref['screen']['position']
    own = ref['own_position_native']
    signature = (screen['x'], screen['y'], ref['distance']['distanceToShipBW'],
                 own['x'], own['z'], ref['screen']['heightOffset'])
    fine = contact.observe_projection(t, x, n, angle, signature, fix,
                                      measurement.get('surface_marker_weight', 0.))
    if contact.last_rejection or contact.pending_return:
        return None
    rows = contact.receipts
    span = t-rows[0][0]
    count = len(rows)
    registered = _registration(contact, t, x, n, angle)
    if not fine and not registered:
        return None
    state = _merge(*registered, fine, span, contact.limit) if registered and span < 1.75 else fine
    if not state:
        return None
    residual = fine.error_km if fine else state.error_at(t-state.time)
    independent = bool(fine and fine.time == t and residual <= .010
                       and contact.sight.posture_confirmed(fine))
    full = independent and count >= 10 and span >= 1.75
    verified = False
    if (not full and independent and registered and span >= .35 and count >= 5 and
            contact.map.fast.count >= 6 and t-contact.map.fast.start >= 2.5 and
            isinstance(flight, (int, float)) and 0. < flight <= 15.):
        verified = _agrees(*registered, fine, flight, contact.hull.length_m)
    quality = 'projection' if full else ('registered' if verified else 'preaim')
    dx, dn = (fine.x-x, fine.north-n) if fine else (0., 0.)
    shift = hypot(dx,dn)
    if shift > .010:
        return None
    # A map-only preaim starts from the fresh marker, not the older map centre.
    if fine is None and t > state.time:
        state = state.at_age(t-state.time)
        state = Movement(t, x, n, angle, state.course, state.speed,
            state.acceleration, state.speed_tau, state.yaw_rate, state.sustained_rate,
            state.yaw_tau, state.drift_change, state.drift_tau, residual,
            state.velocity_error, state.turn_error)
    if registered and contact.previous_sight and not (full or verified):
        state=_reacquire(contact.previous_sight,state,t,span,x,n,angle,contact.limit)
    return dict(model_kind='contact_trajectory', observed_at=t, sequence=tick,
        context=context[:2], target_id=context[2], contact_generation=contact.generation,
        position_km=(x, n), projection_origin_offset_km=(dx, dn),
        heading_radians=state.heading, turn_rate_rad_s=state.yaw_rate,
        velocity_km_s=state.velocity, turn_rate_supported=True, transport=state.transport(),
        speed_cap_km_s=contact.limit, net_longitudinal_acceleration_km_s2=state.acceleration,
        acceleration_evidence=dict(state='weighted_response',
                                   acceleration_supported=abs(state.acceleration) > 1.e-9),
        history_span_s=span, fit_residual_game_m=residual*1000.,
        history_qualification=dict(sample_count=count, evidence=quality,
            continuous_s=t-contact.first_seen, registered_duration=flight if verified else None,
            velocity_error_km_s=state.velocity_error, turn_error_rad_s=state.turn_error),
        final_fire_eligible=full or verified, actual_controls_known=False,
        weapon_release_authorized=False, source='current projection and continuous visible motion')


def ready(state, flight):
    q = state.get('history_qualification') or {}
    span, count = state.get('history_span_s', 0.), q.get('sample_count', 0)
    if not (0. <= state.get('fit_residual_game_m', float('inf')) <= 10. and
            state.get('contact_generation') and state.get('transport')):
        return False
    if q.get('evidence') == 'projection':
        return count >= 10 and span >= 1.75
    if q.get('evidence') == 'registered':
        checked = q.get('registered_duration')
        return (count >= 5 and span >= .35 and type(checked) in (int, float)
                and abs(flight-checked) <= 1.e-6)
    return False
