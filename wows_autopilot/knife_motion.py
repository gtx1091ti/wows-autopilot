"""Measured high-speed destroyer response. Other roles retain the fleet model.

Calibration range, holdouts and caveats are in DESTROYER_MOTION.md.
"""
from dataclasses import replace
from math import ceil, cos, isfinite, radians, sin, sqrt
from types import MappingProxyType

from wows_autopilot.fleet_motion import canonical_hash, resolve
from wows_autopilot.propulsion import PropulsionState, advance as engine_step


# The validity domain is a physical hull, not an account, vehicle or ammo ID.
# Both actual loadouts and transient speed bonuses vary on this hull. Other
# hulls first need a validated scaling for their inertia and side resistance.
REFERENCE = dict(maxSpeed=44., turningRadius=740., rudderPower=46_300_000.,
                 mass=4_108_000., sideDragCoef=50_900., maxRudderAngle=30.)
MAX_STEP = .05
# Dimensionless regressions except for angles (degrees), time (s), speed (kt).
# The basis and order of the terms are explicit in the three functions below.
TORQUE = (358.1629533, .1133178, 2.734677, 5.4834048, .3091966,
          -.5730177, .7023867, .0001, -1.5839296)
LATERAL = (20.0477374, 14.3928815, -20.3823102, 29.74917, -15.1152085,
           -20., -20., -1.7292818, 3.8808366, 14.7378271,
           .7326424, .889991, 1.6576071, -1.)
RESISTANCE = (1.3378418, -3.2837551, .8223687, 3.3760113, 4.104048,
              -1.1408811, -.7358478, -.9341138, .4422793)
PROFILE = MappingProxyType(dict(schema=1, step=MAX_STEP, reference=REFERENCE['maxSpeed'],
                                torque=TORQUE, lateral=LATERAL, resistance=RESISTANCE))


def supported(model):
    """Reject other physics, even on a similarly named or role-matched ship."""
    identity = getattr(model, 'identity', {})
    if identity.get('basis') != 'structural_fleet_response':
        return False
    cfg = resolve(identity['ship_parameter_id'], identity['equipment'],
                  hull=identity['hull'], engine=identity['engine'])
    return (cfg.kind == 'Destroyer' and cfg.hull['size'][0] == 141.
            and all(cfg.hull[k] == v for k, v in REFERENCE.items())
            and cfg.catalogue_digest == identity['source_sha256']
            and model.kinematics['fleet_response']['reference_speed'] == REFERENCE['maxSpeed']
            and model.parameters.max_rudder_angle_deg == REFERENCE['maxRudderAngle']
            and model.parameters.turning_radius_km * 1000 == REFERENCE['turningRadius'])


def extra_drag(speed, helm, slip, yaw):
    """Extra quadratic drag lags the helm, even while the helm crosses zero."""
    a, b, c, d, e, f, g, h, j = RESISTANCE
    u = max(.18, speed / REFERENCE['maxSpeed'])
    s, w = slip / 30., yaw / 8.
    incidence = helm - s
    work = (a * abs(s) + (b + d * u) * s*s
            + (c + g * abs(helm)) * helm * w / u
            + (e * abs(incidence) + f * u) * s * incidence
            + (h + j * u) * w*w)
    return max(0., min(1., work))


def _slip_rate(u, slip, yaw, helm, slew):
    """Sway response in the rotating frame. Clip extrapolation in counterhelm."""
    a, b, c, d, e, f, g, h, i, j, k, l, m, n = LATERAL
    # Extend dissipatively: only the basis is limited to the observed
    # interval; the restoring term still acts on the complete slip.
    s = max(-1.1, min(1.1, slip / 20.))
    r, drift = abs(helm), abs(s)
    attack = 1.5 * helm - s
    inflow = max(.16, u)
    damping = a / inflow + b*s*s*u + c*drift*r + g*r + j*drift*u
    force = (d*attack*abs(attack)*drift + e*helm*u + h*slew
             + yaw * (f*u/8 + i/(8*inflow) + k + l*drift + m*u*u + n*abs(attack)))
    rate = yaw - (slip/20.)*damping - force * (u / inflow)
    # Very large opposite angles are outside the identified surface.
    # Blend towards dissipative rotation instead of reinforcing residual slip.
    opposing = min(1., max(0., -8 * s * helm))
    return rate + opposing * (yaw - slip * max(.75, .74/inflow) - rate)


def rotation(speed, slip, yaw, helm, slew, dt):
    """Implicit midpoint for quadratic yaw damping, explicit midpoint for slip."""
    force, width, power, quadratic, linear, attack, drift, centre, inflow = TORQUE
    u = min(1.4, speed / REFERENCE['maxSpeed'])
    mid = slip + .5*dt*_slip_rate(u, slip, yaw, helm, slew)
    # Do not extrapolate high co-rotating lift into opposite hard helm.
    flow_slip = max(-22., min(22., mid))
    flow_slip *= 1. - min(1., max(0., -helm * flow_slip * .4 - 1.))
    incidence = sin(radians(30*helm - flow_slip))
    r = abs(helm)
    load = ((r + centre) / (r + width)) ** 1.5
    gain = max(.03, 1. + attack*abs(incidence) + drift*abs(flow_slip/30) + inflow*(u - 1.)*r)
    torque = quadratic * force * u**power * incidence * load * gain
    # Solve mean + dt/2 * (linear + quadratic*|mean|) * mean = yaw + dt/2*torque.
    driven = yaw + dt * .5 * torque
    damp = 1. + dt * .5 * linear
    mean = 2*driven / (damp + sqrt(damp*damp + 2*dt*quadratic*abs(driven)))
    final = slip + dt * _slip_rate(u, mid, mean, helm, slew)
    return 2*mean - yaw, final


class HelmResponse:
    """Immutable configuration wrapper. A forecast has no feedback from later poses."""
    def __init__(self, base):
        if not supported(base):
            raise ValueError('outside validated helm profile')
        self.base = base
        self.parameters = base.parameters
        self.kinematics = base.kinematics
        self.identity = dict(base.identity, basis='experimental_helm', live_verified=False,
                             candidate_sha256=canonical_hash([base.identity['candidate_sha256'], dict(PROFILE)]))
        self.after_boost = HelmResponse(base.after_boost) if base.after_boost else None

    def alternative_platform(self, controls, nominal_endpoint_kn):
        # The German secondary-ship cruise plateaus do not apply here.
        return None

    def advance(self, state, controls, dt, platform=None):
        if (not 0. < dt <= 1. or platform is not None or state.engine_power is None
                or not all(map(isfinite, (state.x, state.north, state.speed_knots,
                                          state.rudder_fraction, state.heading_deg, state.engine_power,
                                          state.course_slip_deg, state.yaw_rate_deg_s)))
                or abs(state.rudder_fraction) > 1.000001):
            raise ValueError('valid bounded helm prediction required')
        remaining = state.boost_remaining_s
        if remaining is not None and self.after_boost is not None:
            if not 0 <= remaining < float('inf'):
                raise ValueError('invalid boost countdown')
            after = self.after_boost
            if remaining == 0:
                return after.advance(state, controls, dt)
            if remaining <= dt:
                mid = self.advance(replace(state, boost_remaining_s=None), controls, remaining)
                field = 'power_forward' if mid.engine_power >= 0 else 'power_reverse'
                ratio = getattr(after.parameters.propulsion, field) / getattr(self.parameters.propulsion, field)
                mid = replace(mid, engine_power=mid.engine_power * ratio, boost_remaining_s=0.)
                return after.advance(mid, controls, dt - remaining) if dt - remaining > 1e-9 else mid
            remaining -= dt
        n = max(1, ceil(dt / MAX_STEP - 1e-10))
        for _ in range(n):
            state = self._step(state, controls, dt/n)
        return replace(state, boost_remaining_s=remaining)

    def _step(self, s, c, dt):
        p, k = self.parameters, self.kinematics
        # The deceleration-to-reverse regime has no DD turn calibration.
        if s.speed_knots < 0 or (s.speed_knots == 0 and c.telegraph < 0):
            return self.base.advance(replace(s, boost_remaining_s=None), c, dt)
        limit = p.rudder_rate_per_second * dt
        change = max(-limit, min(limit, c.rudder/2 - s.rudder_fraction))
        helm = s.rudder_fraction + change * .5
        v, d, w = s.speed_knots, s.course_slip_deg, s.yaw_rate_deg_s
        extra = extra_drag(v, helm, d, w)
        # An expiring speed modifier at full ahead does not request reverse
        # thrust. Keep the normal downshift path when the order actually changes.
        cruise = s.engine_cruising or (c.telegraph == s.engine_previous_gear == 4
                                      and v > p.propulsion.max_forward and s.engine_power > 0)
        initial = PropulsionState(v, s.engine_power, s.engine_previous_gear, s.engine_downshift,
                                  cruise, s.engine_rebuilding)
        engine, _ = engine_step(initial, c.telegraph, p.propulsion, dt, 1. + extra,
                                cruise_turn_compensation=k['cruise_turn_compensation'],
                                braking_turn_drag_fraction=k['braking_turn_drag_fraction'],
                                require_balanced_cruise_snap=k['require_balanced_cruise_snap'],
                                preserve_power_reversal=k['preserve_power_reversal'],
                                downshift_from_speed=k['downshift_from_speed'],
                                brake_release_fraction=k['brake_release_fraction'])
        if engine.speed < 0:
            return self.base.advance(replace(s, boost_remaining_s=None), c, dt)
        speed = .5 * (v + engine.speed)
        yaw, slip = rotation(speed, d, w, helm, change/dt, dt)
        turn = .5 * (yaw + w) * dt
        course = radians(s.heading_deg + .5 * (turn - d - slip))
        travel = speed * p.km_per_second_per_knot * dt
        return replace(s, x=s.x + sin(course)*travel, north=s.north + cos(course)*travel,
                       heading_deg=(s.heading_deg + turn) % 360, speed_knots=engine.speed,
                       rudder_fraction=s.rudder_fraction + change, yaw_rate_deg_s=yaw,
                       course_slip_deg=slip, engine_power=engine.power,
                       engine_previous_gear=engine.previous_gear, engine_downshift=engine.downshift,
                       engine_cruising=engine.cruising, engine_rebuilding=engine.rebuilding)

    def bundle(self):
        """Only a validated base and the matching experimental parameters travel to JS."""
        from dataclasses import asdict

        def export(model):
            data = dict(schema=1, parameters=asdict(model.parameters),
                        kinematics=dict(model.kinematics), identity=model.identity)
            if model.after_boost is not None:
                data['after_boost'] = export(model.after_boost)
            return data
        return dict(base=export(self.base), response=dict(PROFILE), identity=self.identity)
