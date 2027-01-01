"""Latest-observation check of one strategic navigation command, without IO.

This module never chooses a target, firing side, alternative heading, or speed.
It checks both a latched next pulse and the existing ACK-paced control sequence.
Clearance envelopes and propagated motion are assumptions, not proven safety.
"""
from dataclasses import asdict, replace
from math import cos, degrees, hypot, isfinite, pi, radians, sin

from .control_rollout import Controls, MotionParameters, MotionState, rollout, step
from .control_feedback import FORECAST_ACK_INTERVAL, available_controls
from .director_training_bridge import checked_public_map
from .world_state import own_navigation_position
from .swept_clearance import PathBounds
from .fleet_motion import hull_capsule
from .surface_course import collision_course
from .helm_release import DELAYED_ACK, recover_release


HORIZON_SECONDS = 16.
CENTER_CLEARANCE_KM = .5
SHIP_CLEARANCE_KM = .45   # legacy centre distance, kept only for reports; WP14 uses the hull gap below
# Own and contact capsules come from their respective hull dimensions.
# Historical frames without IDs keep the legacy dimensions below. A contact
# without a heading is a disc enclosing all orientations.
HULL_HALF_BEAM_KM = .0336
HULL_AXIS_KM = .28205-HULL_HALF_BEAM_KM
DEFAULT_HULL = (HULL_AXIS_KM,HULL_HALF_BEAM_KM)
_MARGINS = __import__('json').loads((__import__('pathlib').Path(__file__).resolve().parents[1]/
                                     'output/wp-reports/WP14-measured-margins.json').read_text(encoding='utf8'))
SHIP_GAP_KM = float(_MARGINS['envelope_tracking_km'])
# User ruling 2026-12-13 (battle 3): torpedoes use the same hull-capsule gap as torpedo_evasion.js and
# platform_safety.js (robust gap = capsule gap - track uncertainty - 10 m/s growth). The former 200 m
# centre-distance rule cannot be met inside a 383 m fan gap and vetoed every comb while the latched order
# sailed into two torpedoes.
TORPEDO_GAP_KM = 0.
# A committed passage can outlast the 24 s trigger scan. The same
# physical time span must be checked here and in torpedo_evasion.js.
TORPEDO_PROGRAM_MAX_SECONDS = 36.


def _point_segment(px, py, ax, ay, bx, by):
    dx, dy = bx-ax, by-ay
    length = dx*dx+dy*dy
    u = max(0., min(1., ((px-ax)*dx+(py-ay)*dy)/length)) if length else 0.
    return hypot(px-ax-u*dx, py-ay-u*dy)


def _axis_segment_distance(l0, u0, l1, u1, axis=DEFAULT_HULL[0]):
    if u0*u1 <= 0 and u0 != u1:
        l = l0+(l1-l0)*u0/(u0-u1)
        if abs(l) <= axis:
            return 0.
    return min(_point_segment(-axis, 0, l0, u0, l1, u1), _point_segment(axis, 0, l0, u0, l1, u1),
               _point_segment(l0, u0, -axis, 0, axis, 0), _point_segment(l1, u1, -axis, 0, axis, 0))


def _body(state, x, n):
    a = radians(state.heading_deg)
    dx, dn = x-state.x, n-state.north
    return dx*sin(a)+dn*cos(a), dx*cos(a)-dn*sin(a)


def torpedo_step_gap(a, b, track, t0, t1, hull=DEFAULT_HULL):
    """Raw hull-capsule gap while the torpedo runs from its t0 to its t1 position (same as torpedo_evasion.js)."""
    l0, u0 = _body(a, track['x']+track['vx']*t0, track['n']+track['vn']*t0)
    l1, u1 = _body(b, track['x']+track['vx']*t1, track['n']+track['vn']*t1)
    return _axis_segment_distance(l0, u0, l1, u1, hull[0])-hull[1]


def torpedo_program_schedule(program, clock, desired, horizon=TORPEDO_PROGRAM_MAX_SECONDS, refresh=1., stale=1.5):
    """Remaining committed evasion phases as a rollout program from game clock ``clock``.

    Execution follows the accepted proposal, refreshed about once a second, so the ordered phase may lag the
    program by up to ``stale`` seconds; a lagging phase is assumed to switch at the next refresh.
    Returns None when ``desired`` is not a current (or just superseded) phase of the program.
    """
    phases = sorted(((float(p['gameClock']), Controls(int(p['telegraph']), int(p['rudder']))) for p in program['phases']),
                    key=lambda p: p[0])
    end = float(program['startedAtGameClock'])+float(program['horizonSeconds'])
    seconds = min(horizon, end-clock)
    if seconds <= 0:
        return None
    index = None
    for k, (at, controls) in enumerate(phases):
        following = phases[k+1][0] if k+1 < len(phases) else None
        if controls == desired and at <= clock+refresh and (following is None or following > clock-stale):
            index = k
    if index is None:
        return None
    schedule, now, current = [], 0., desired
    for at, controls in phases[index+1:]:
        offset = min(seconds, max(at-clock, now, refresh if at <= clock else 0.))
        if offset > now:
            schedule.append((current, offset-now))
            now = offset
        current = controls
    if seconds > now:
        schedule.append((current, seconds-now))
    return schedule


def maneuver_only_hold(validation):
    """These predicates concern a proposed hull path, not the current shell trajectory."""
    if not isinstance(validation,dict) or validation.get('allowed') is not False:return False
    hazards=validation.get('hazards') or []
    path_hazards={'map_boundary','public_obstacle','observed_motion_obstructed','visible_ship_path','observed_torpedo_path',
                  'observed_torpedo_velocity_unresolved','observed_torpedo_coordinate_binding_unresolved',
                  'torpedo_track_position_stale','visible_torpedo_track_missing'}
    return bool(hazards) and all(h.get('kind') in path_hazards for h in hazards)


def finite(value):
    return type(value) in (int, float) and isfinite(value)


def segment_distance(ax, an, bx, bn):
    """Nearest distance of the relative-motion segment to the origin."""
    dx, dn = bx-ax, bn-an
    squared = dx*dx+dn*dn
    fraction = max(0., min(1., -(ax*dx+an*dn)/squared)) if squared else 0.
    return hypot(ax+fraction*dx, an+fraction*dn)


def _segment_pair_distance(p, q, r, s):
    """Minimum distance between 2-D segments pq and rs."""
    def point_segment(o, a, b):
        dx, dn = b[0]-a[0], b[1]-a[1]; l = dx*dx+dn*dn
        u = max(0., min(1., ((o[0]-a[0])*dx+(o[1]-a[1])*dn)/l)) if l else 0.
        return hypot(o[0]-a[0]-u*dx, o[1]-a[1]-u*dn)
    def cross(o, a, b):
        return (a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
    d1, d2, d3, d4 = cross(r, s, p), cross(r, s, q), cross(p, q, r), cross(p, q, s)
    if (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0) and d1 and d2 and d3 and d4:
        return 0.
    return min(point_segment(p, r, s), point_segment(q, r, s), point_segment(r, p, q), point_segment(s, p, q))


def hull_gap(ax, an, ah, bx, bn, bh, hull=DEFAULT_HULL, other=DEFAULT_HULL):
    """Exact gap between two hull capsules (km); bh=None means unknown heading (covering disc)."""
    a = radians(ah); ua = (hull[0]*sin(a), hull[0]*cos(a))
    p, q = (ax-ua[0], an-ua[1]), (ax+ua[0], an+ua[1])
    if bh is None:
        return _segment_pair_distance(p, q, (bx, bn), (bx, bn))-hull[1]-(other[0]+other[1])
    b = radians(bh); ub = (other[0]*sin(b), other[0]*cos(b))
    return _segment_pair_distance(p, q, (bx-ub[0], bn-ub[1]), (bx+ub[0], bn+ub[1]))-(hull[1]+other[1])


def boundary_gap(s, width, height, hull=DEFAULT_HULL):
    """Exact hull-capsule gap to the playable rectangle (corner-origin km)."""
    a = radians(s.heading_deg); ux, un = hull[0]*sin(a), hull[0]*cos(a)
    return min(min(x, width-x, n, height-n) for x, n in ((s.x-ux, s.north-un), (s.x+ux, s.north+un)))-hull[1]


def contact_step_gap(contact, age, t0, s0, t1, s1, exact=True, hull=DEFAULT_HULL):
    if not exact:  # legacy centre-distance path (no exact field bound)
        return segment_distance(contact['x']+contact['vx']*(age+t0)-s0.x, contact['n']+contact['vn']*(age+t0)-s0.north,
                                contact['x']+contact['vx']*(age+t1)-s1.x, contact['n']+contact['vn']*(age+t1)-s1.north
                                )-(.01 if contact['known'] else .15)*(age+t1)
    """Conservative swept hull gap over one step: min endpoint gap minus half the relative displacement."""
    g0 = hull_gap(s0.x, s0.north, s0.heading_deg, contact['x']+contact['vx']*(age+t0), contact['n']+contact['vn']*(age+t0), contact['h'],hull,contact.get('hull',DEFAULT_HULL))
    g1 = hull_gap(s1.x, s1.north, s1.heading_deg, contact['x']+contact['vx']*(age+t1), contact['n']+contact['vn']*(age+t1), contact['h'],hull,contact.get('hull',DEFAULT_HULL))
    rel = hypot((s1.x-s0.x)-contact['vx']*(t1-t0), (s1.north-s0.north)-contact['vn']*(t1-t0))
    return min(g0, g1)-rel/2-(.01 if contact['known'] else .15)*(age+t1)


def next_control(current, desired):
    """Mirror current ControlFeedback's wire sequence, not tactical priority."""
    from .control_feedback import next_axis
    axis = next_axis(current, desired)
    if axis == 'telegraph':
        sign = 1 if desired.telegraph > current.telegraph else -1
        return ('w' if sign > 0 else 's'), Controls(current.telegraph+sign, current.rudder)
    if axis == 'rudder':
        sign = 1 if desired.rudder > current.rudder else -1
        return ('e' if sign > 0 else 'q'), Controls(current.telegraph, current.rudder+sign)
    return None, current


def steering_context(world,frame,motion,params,public_map,torpedoes,now_game):
    """Bound read-only inputs for the JS proposal check; no path is chosen here."""
    context={}
    validate_navigation(world,frame,motion,Controls(world.telegraph,world.rudder_command),params,
                        public_map,torpedoes,now_game,platform_context=context,context_only=True)
    return context or None


def validate_navigation(world, frame, motion, desired, params, public_map, torpedoes, now_game,*,dynamics=None,confirmed_contact=False,platform_context=None,context_only=False,terrain_binding=None,parallel_helm=None,torpedo_program=None,ram_target=None):
    """Return a passive 16-second validation, anchored to the latest world.

    ``motion`` supplies only inferred propulsion and yaw state. Observed pose,
    HUD speed, rudder and applied controls are taken from ``world`` every call.
    ``torpedoes`` must come from a current TorpedoTracker update; track position
    is compared with this frame's public visible torpedo coordinates as well.
    """
    if dynamics is not None and dynamics.parameters!=params:raise ValueError('navigation guard/model parameters differ')
    advance=dynamics.advance if dynamics is not None else None
    result = {'allowed': False, 'proposed_key': None, 'execute': False,
        'shared_motion_model':dynamics is not None,'motion_model_identity':getattr(dynamics,'identity',None),
        'context': [world.source_session, world.battle_serial], 'source_sequence': world.sequence,
        'observed_game_clock': world.game_clock,
        'validation_game_clock': now_game if finite(now_game) else None,
        'desired_controls': asdict(desired) if isinstance(desired, Controls) else None,
        'source': {'session': world.source_session, 'battle_serial': world.battle_serial,
            'sequence': world.sequence, 'game_clock': world.game_clock},
        'forecast_seconds': HORIZON_SECONDS, 'trajectories': [], 'hazards': [],
        'strategic_target_or_sector_changed': False, 'exact_safety_proven': False,
        'assumptions': {
            'own_propulsion_and_yaw': 'carried inferred state; latest observed pose/speed/rudder replace old pose',
            'future_rudder_ack_seconds': FORECAST_ACK_INTERVAL, 'future_throttle_ack_seconds': FORECAST_ACK_INTERVAL,
            'map_center_clearance_km': CENTER_CLEARANCE_KM,
            'ship_hull_gap_km': SHIP_GAP_KM, 'ship_clearance_metric': 'hull_capsule_gap',
            'torpedo_robust_hull_gap_km': TORPEDO_GAP_KM, 'torpedo_clearance_metric': 'hull_capsule_gap_minus_uncertainty',
            'unknown_ship_speed_bound_km_s': .15,
            'known_ship_velocity_uncertainty_growth_km_s': .01,
            'known_torpedo_velocity_uncertainty_growth_km_s': .01,
            'observed_map_dimension_relative_tolerance': .02,
        }}
    try:
        if terrain_binding is not None and terrain_binding.source!='field':
            result['terrain_source']=terrain_binding.source
            raise ValueError('verified navigation field required')
        arena = checked_public_map(public_map)
        width, height = arena['widthKm'], arena['heightKm']
        if (world.map_name != arena['mapName'] or
                any(not finite(v) or abs(v-expected) > expected*.02 for v, expected in
                    ((world.map_width_km, width), (world.map_height_km, height)))):
            raise ValueError('latest metric map identity/dimensions mismatch')
        if ((frame.get('session'), frame.get('battle_serial'), frame.get('sequence'), frame.get('game_clock')) !=
                (world.source_session, world.battle_serial, world.sequence, world.game_clock)):
            raise ValueError('latest navigation world/frame identity mismatch')
        if frame.get('schema') != 2 or frame.get('battle_started') is not True:
            raise ValueError('active structured battle observation required')
        if (not finite(now_game) or not finite(world.age_seconds) or
                not 0 <= now_game-world.game_clock <= .75 or not 0 <= world.age_seconds <= .75):
            raise ValueError('latest navigation observation expired or future')
        if not isinstance(motion, MotionState) or not isinstance(desired, Controls) or not isinstance(params, MotionParameters):
            raise ValueError('typed motion, desired control and parameters required')
        current = Controls(world.telegraph, world.rudder_command)
        own = [s for s in world.ships if s.own]
        if len(own) != 1 or own[0].alive is not True or own[0].entity_id != world.own_id:
            raise ValueError('one living observed own ship required')
        own = own[0]
        hull=hull_capsule(getattr(own,'parameter_id',None))
        result['assumptions']['own_hull_km']={'axis':hull[0],'beam':hull[1]}
        if (own.map_xy is None or len(own.map_xy) != 2 or not all(finite(v) for v in own.map_xy) or
                not finite(own.heading_degrees) or not finite(world.speed_knots) or
                not finite(world.rudder_radians) or not finite(motion.engine_power) or
                not finite(motion.yaw_rate_deg_s)):
            raise ValueError('latest own pose/control or inferred propulsion unavailable')
        from .ship_identity import KNIFE_SHIPS,DUTY_DESTROYERS
        knife=getattr(own,'parameter_id',None) in KNIFE_SHIPS
        if ram_target is not None and (not knife or type(ram_target) is not int or
                not any(s.entity_id==ram_target and s.team_id!=own.team_id and s.alive and s.map_xy
                        and s.kind in ('Battleship','AirCarrier','Cruiser') for s in world.ships)):
            raise ValueError('invalid deliberate contact target')
        # The measured 55 kt full-helm DD trace reached 10.27 deg/s.
        yaw_limit=max(10.,degrees(params.propulsion.max_forward*params.km_per_second_per_knot/
                                  params.turning_radius_km)*1.25) if getattr(own,'parameter_id',None) in DUTY_DESTROYERS and params.propulsion else 10.
        if not (-1 <= world.speed_knots/70 <= 1 and abs(world.rudder_radians) <= pi/6+.02 and
                abs(motion.yaw_rate_deg_s) <= yaw_limit):
            raise ValueError('own motion outside declared navigation envelope')
        # Do not clamp a measured location into the playable rectangle. An
        # outside/boundary observation must remain visible to the validator.
        x,north,position_source=own_navigation_position(world,own,width,height)
        if position_source!='map_marker':result['position_source']=position_source
        initial = replace(motion, x=x, north=north,
            heading_deg=own.heading_degrees % 360, speed_knots=motion.clearance_speed(world.speed_knots),
            rudder_fraction=world.rudder_radians/(pi/6))
        if motion.obstructed or confirmed_contact:
            if motion.speed_source not in ('short_fit','five_point') or motion.n_points<2:
                raise ValueError('position-derived contact motion unavailable')
            measured_speed,slip=motion.contact_velocity or (motion.speed_knots,motion.course_slip_deg)
            if not finite(measured_speed) or not finite(slip):raise ValueError('invalid measured contact velocity')
            initial=replace(initial,speed_knots=measured_speed,course_slip_deg=slip)
        age = now_game-world.game_clock
        actuation = initial
        remaining = age
        # A new pulse cannot retroactively act at the snapshot's pose. Carry
        # currently observed controls through its age before testing the pulse.
        while not context_only and remaining > 1e-9:
            dt = min(.25, remaining)
            actuation = advance(actuation,current,dt) if advance is not None else step(actuation, current, params, dt)
            remaining -= dt
        desired = available_controls(world,current,desired)
        if parallel_helm:
            from .control_feedback import helm_axis
            issued=parallel_helm['issue'];steps=parallel_helm['steps']
            if (not issued or len(issued)!=len(set(issued)) or len(steps)>2 or
                    len({helm_axis(k) for k in steps})!=len(steps) or not set(issued)<=set(steps)):
                raise ValueError('invalid independent helm steps')
            for k in issued:
                axis=helm_axis(k);delta=getattr(desired,axis)-getattr(current,axis)
                if axis in world.jammed_axes or not delta or (k in ('w','e'))!=(delta>0):
                    raise ValueError('helm step does not approach the accepted order')
            result['authorized_axis_keys']=list(issued)
            # Preserve the accepted order in desired_controls. Only an issued
            # axis can converge on a single-axis retry. A pending second key
            # stays in steps and must still be swept in both arrival orders.
            if len(steps)==1:
                axis=helm_axis(steps[0])
                desired=replace(current,**{axis:getattr(desired,axis)})
        key, after = next_control(current, desired)
        if parallel_helm and len(issued)==1:
            from .navigation_receipts import after_key
            key=issued[0]
            after=after_key(current,key)
        result.update(proposed_key=key, observed_controls=asdict(current), reachable_controls=asdict(desired),
            post_pulse_controls=asdict(after), observed_motion=asdict(initial),
            observation_age_seconds=age, actuation_motion_estimate=asdict(actuation),
            public_map_calibration_id=arena['calibrationId'])
        obstacles = [{'x': point['x']+width/2, 'n': point['n']+height/2,
                      'radius': point['radiusKm']} for point in arena['obstacles']]
        # A guard must not trap a ship that already overlaps a coarse shoreline
        # proxy. Compare braking with leaving the current input latched. This
        # applies only to inherited obstacle violations, never new obstacles,
        # map borders, ships or torpedoes.
        braking_step=(key=='s' and after.telegraph<current.telegraph and after.telegraph>=0 or
                      key=='w' and current.telegraph<0 and after.telegraph==0)
        baseline=None
        if braking_step and any(hypot(actuation.x-o['x'],actuation.north-o['n'])-o['radius']<CENTER_CLEARANCE_KM for o in obstacles):
            baseline=[(0.,actuation)]+rollout(actuation,[(current,HORIZON_SECONDS)],params,
                dt=.25,initial_controls=current,feedback_period=FORECAST_ACK_INTERVAL,throttle_period=FORECAST_ACK_INTERVAL,step_function=advance)

        contacts = []
        for ship in world.ships:
            if ship.own or not ship.alive:
                continue
            if ship.map_xy is None or len(ship.map_xy) != 2 or not all(finite(v) for v in ship.map_xy):
                result['hazards'].append({'kind': 'visible_ship_position_unresolved', 'entity_id': ship.entity_id})
                continue
            if ram_target is not None and ship.entity_id==ram_target:
                result['intentional_enemy_contact']=ram_target
                continue
            velocity,extra=collision_course(ship,width,height)
            if extra and (terrain_binding is None or ship.team_id==own.team_id):
                velocity,extra=None,0.
            known=velocity is not None
            vx,vn=velocity if known else (0.,0.)
            course = getattr(ship,'allied_course_km_s',None)
            if ship.team_id==own.team_id and course is not None and len(course)==2 and all(finite(v) for v in course):
                vx,vn=course
                known=True
            axis,beam=hull_capsule(getattr(ship,'parameter_id',None))
            if extra:
                # This capsule is shared by the broad phase, scalar sweep and JS.
                # Retain the residual in addition to normal velocity uncertainty.
                result.setdefault('traffic_reacquired',[]).append(dict(id=ship.entity_id,
                      velocity_km_s=(vx,vn),extra_radius_km=extra))
            contacts.append({'hull': (axis,beam+extra), 'id': ship.entity_id, 'x': ship.map_xy[0]*width,
                'n': (1-ship.map_xy[1])*height, 'vx': vx, 'vn': vn, 'known': known,
                'h': ship.heading_degrees if finite(ship.heading_degrees) else None,
                'team_relation': 'ally' if ship.team_id == own.team_id else 'enemy'})

        # Live battle 15 (1433-1459 s): an unresolved torpedo velocity was a hazard on every proposed input, so
        # every change of orders was vetoed for 26 s while the latched full rudder (holding has the same unknown)
        # carried the hull broadside into two torpedoes. A missing observation is recorded, never charged to a
        # change of orders; the strategy layer decides with the same torpedo observations.
        raw_torpedoes = {}
        for raw in frame.get('visible_torpedoes', []):
            if raw.get('ownerTeamId') == own.team_id:
                continue
            identity = (raw.get('uiId'), raw.get('shotId'))
            if any(type(v) is not int for v in identity) or identity in raw_torpedoes:
                raise ValueError('visible hostile torpedo identity ambiguous')
            raw_torpedoes[identity] = raw
        tracks = []
        seen = set()
        for track in torpedoes:
            identity = tuple(track.get('id') or ())
            if len(identity) != 2 or identity in seen or identity not in raw_torpedoes:
                raise ValueError('torpedo track is not a unique currently visible observation')
            seen.add(identity)
            if not track.get('velocity_known') or not all(finite(track.get(k)) for k in ('vx', 'vn')):
                result.setdefault('observation_gaps', []).append({'kind': 'observed_torpedo_velocity_unresolved', 'id': list(identity)})
                continue
            if not all(finite(track.get(k)) for k in ('x', 'north', 'uncertainty_km')) or track['uncertainty_km'] < 0:
                raise ValueError('finite torpedo track with uncertainty required')
            raw = raw_torpedoes[identity]
            position = raw.get('position') or {}
            if (not finite(world.native_unit_km) or world.native_unit_km <= 0 or own.native_xz is None or
                    not all(finite(position.get(k)) for k in ('x', 'z'))):
                result.setdefault('observation_gaps', []).append({'kind': 'observed_torpedo_coordinate_binding_unresolved', 'id': list(identity)})
                continue
            x = initial.x+(position['x']-own.native_xz[0])*world.native_unit_km
            n = initial.north+(position['z']-own.native_xz[1])*world.native_unit_km
            if hypot(x-track['x'], n-track['north']) > .05:
                result.setdefault('observation_gaps', []).append({'kind': 'torpedo_track_position_stale', 'id': list(identity)})
                continue
            # Anchor the rollout to current raw position, never a cached point.
            sample = {'id': list(identity), 'x': x, 'n': n, 'vx': track['vx'], 'vn': track['vn'],
                      'uncertainty': track['uncertainty_km']}
            # Only a bound linear weapon with a measured track can be
            # projected during a temporary observation gap in an active wave.
            if (raw.get('type') == track.get('type') == 'normal' and
                    type(track.get('observations')) is int and track['observations'] >= 2):
                sample['linear'] = True
            tracks.append(sample)
        for identity in raw_torpedoes.keys()-seen:
            result.setdefault('observation_gaps', []).append({'kind': 'visible_torpedo_track_missing', 'id': list(identity)})

        if platform_context is not None:
            platform_context.update(ownHull=result['assumptions']['own_hull_km'],width=width,height=height,initial=asdict(initial),current=asdict(current),
                                    torpedo_snapshot_complete=(isinstance(frame.get('visible_torpedoes'), list)
                                                              and len(raw_torpedoes) == len(tracks)),
                                    early_helm_ack=(frame.get('probe_sampling') or {}).get('cruise_transition_enabled') is True,
                                    age=age,obstacles=obstacles,contacts=contacts,tracks=tracks,
                                    existingHazards=list(result['hazards']),jammed_axes=sorted(world.jammed_axes),
                                    confirmed_contact=bool(confirmed_contact),source_sequence=world.sequence)
        if context_only:return result

        def trajectories():
            if parallel_helm:
                # Both commands originate from this observed pose. Include a lost step,
                # two opposite arrival orders, and subsequent convergence to the intent.
                held=parallel_helm['steps']
                from .navigation_receipts import after_key
                schedules=[('parallel_together',[(0.,k) for k in held]),
                           ('parallel_delayed',[(DELAYED_ACK,k) for k in held]),
                           ('parallel_convergence',[(.5,k) for k in held])]
                # A fresh cruise transition may arrive between regular
                # samples. Check the fastest detent-by-detent closure as
                # well as latching, delay, split-axis and ordinary closure.
                if ((frame.get('probe_sampling') or {}).get('cruise_transition_enabled') is True
                        and (abs(desired.telegraph-current.telegraph)>1 or abs(desired.rudder-current.rudder)>1)):
                    schedules.append(('parallel_early_ack',[(0.,k) for k in held]))
                if len(held)==2:
                    for first,second in (held,held[::-1]):
                        schedules.append(('parallel_only_'+first,[(0.,first)]))
                        schedules.append(('parallel_late_'+second,[(0.,first),(DELAYED_ACK,second)]))
                for label,schedule in schedules:
                    target=current
                    for _,k in schedule:target=after_key(target,k)
                    def project_pair(platform=None):
                        state=actuation;applied=current;points=[(0.,state)]
                        for tick in range(int(HORIZON_SECONDS*4)):
                            t=tick*.25
                            for at,k in schedule:
                                if t==at:applied=after_key(applied,k)
                            if (label=='parallel_convergence' and t>=1. and tick%2==0 or
                                    label=='parallel_early_ack' and tick>=1):
                                def toward(old,goal):return old+(goal>old)-(goal<old)
                                applied=Controls(toward(applied.telegraph,desired.telegraph),toward(applied.rudder,desired.rudder))
                            state=dynamics.advance(state,applied,.25,platform) if dynamics else step(state,applied,params,.25)
                            points.append((t+.25,state))
                        return points
                    points=project_pair()
                    yield label,target,points,None
                    if dynamics:
                        alt=dynamics.alternative_platform(target,points[-1][1].speed_knots)
                        if alt:yield label+'_platform',target,project_pair(alt),alt
            for label,target in (('next_pulse_then_latched_hold',after),('ack_paced_convergence',desired)):
                def project(solver):
                    return [(0.,actuation)]+rollout(actuation,[(target,HORIZON_SECONDS)],params,
                        dt=.25,initial_controls=after,feedback_period=FORECAST_ACK_INTERVAL,throttle_period=FORECAST_ACK_INTERVAL,
                        step_function=solver)
                nominal=project(advance)
                yield label,target,nominal,None
                selector=getattr(dynamics,'alternative_platform',None)
                alternative=selector(target,nominal[-1][1].speed_knots) if selector else None
                if alternative is not None:
                    yield label+'_platform',target,project(lambda s,c,dt:dynamics.advance(s,c,dt,alternative)),alternative

        # Live 2026-12-09: a rudder correction near spawn-formation allies was vetoed for 20 s while
        # the latched full rudder (always "allowed") kept circling past the same ally. A ship-path
        # hazard is charged to a proposed input only when it brings that ship closer than holding
        # the current controls would.
        exact = terrain_binding is not None and terrain_binding.source == 'field'
        ship_threshold = SHIP_GAP_KM if exact else SHIP_CLEARANCE_KM
        boundary_threshold = SHIP_GAP_KM if exact else CENTER_CLEARANCE_KM
        def scan_path(path, ships, torps, *, baseline=False):
            # Compute swept gaps once. The hold branch needs an exact minimum
            # per object. For an input branch only the global minima and all
            # possible threshold crossings can affect evidence or a veto.
            ship_rows = [[] for _ in path]
            torp_rows = [[] for _ in path]
            ship_min, torp_min = {}, {}
            bounds = PathBounds(path, age, *hull) if (ships and exact) or torps else None
            if ships:
                indices = (bounds.ships(ships, None if baseline else ship_threshold, baseline) if exact else
                           ((i, j) for i in range(len(path)) for j in range(len(ships))))
                for i, j in indices:
                    contact = ships[j]
                    t0, a = path[max(0, i-1)]
                    t1, b = path[i]
                    d = contact_step_gap(contact, age, t0, a, t1, b, exact,hull)
                    ship_rows[i].append((contact, d))
                    if i:
                        cid = contact['id']
                        ship_min[cid] = min(ship_min.get(cid, d), d)
            if torps:
                for i, j in bounds.torpedoes(torps, None if baseline else TORPEDO_GAP_KM, baseline):
                    track = torps[j]
                    t0, a = path[max(0, i-1)]
                    t1, b = path[i]
                    d = torpedo_step_gap(a, b, track, age+t0, age+t1,hull)-track['uncertainty']-.01*(age+t1)
                    torp_rows[i].append((track, d))
                    if i:
                        tid = tuple(track['id'])
                        torp_min[tid] = min(torp_min.get(tid, d), d)
            return ship_rows, torp_rows, ship_min, torp_min

        def torpedo_worst(path):
            return min(scan_path(path, (), tracks)[3].values(), default=None)
        hold_minimum = {}
        hold_torpedo_minimum = {}
        hold_torpedo_worst = None
        # Committed evasion (torpedo_evasion.js): the torpedo question is asked of the whole remaining program,
        # not of its current phase held for 16 s; the comparison is with holding over the same horizon.
        program_worst = None
        if torpedo_program and tracks and finite(now_game):
            schedule = torpedo_program_schedule(torpedo_program, now_game, desired)
            if schedule:
                seconds = sum(d for _, d in schedule)
                program_path = [(0., actuation)]+rollout(actuation, schedule, params, dt=.25, initial_controls=current,
                    feedback_period=FORECAST_ACK_INTERVAL, throttle_period=FORECAST_ACK_INTERVAL, step_function=advance)
                program_hold = [(0., actuation)]+rollout(actuation, [(current, max(seconds, HORIZON_SECONDS))], params, dt=.25,
                    initial_controls=current, feedback_period=FORECAST_ACK_INTERVAL, throttle_period=FORECAST_ACK_INTERVAL,
                    step_function=advance)
                program_worst, hold_torpedo_worst = torpedo_worst(program_path), torpedo_worst(program_hold)
                result['torpedo_program'] = {'seconds': seconds, 'robust_gap_km': program_worst,
                    'hold_robust_gap_km': hold_torpedo_worst, 'state': torpedo_program.get('state'),
                    'points': [{'seconds': t, 'x': st.x, 'north': st.north, 'heading_degrees': st.heading_deg,
                                'speed_knots': st.speed_knots} for t, st in program_path[::4]]}
            else:
                result['torpedo_program'] = {'ignored': 'order_is_not_a_current_program_phase_or_program_expired'}
        # Only a change of orders is compared with holding; when the request is to hold, a hazard
        # still stands so the planner replans (2026-12-09 live: latched full rudder vetoed its own release).
        hold_path = hold_boundary = None
        if desired != current and (contacts or exact or tracks):
            hold_path = [(0., actuation)]+rollout(actuation, [(current, HORIZON_SECONDS)], params,
                dt=.25, initial_controls=current, feedback_period=FORECAST_ACK_INTERVAL, throttle_period=FORECAST_ACK_INTERVAL,
                step_function=advance)
            _, _, hold_minimum, hold_torpedo_minimum = scan_path(hold_path, contacts, tracks, baseline=True)
            # Same rule for torpedoes (live battle 15): a change of orders is charged with a torpedo path only when
            # it brings that torpedo closer than holding the current controls would.
            if program_worst is None and hold_torpedo_minimum:
                hold_torpedo_worst = min(hold_torpedo_minimum.values())
            if exact:
                hold_boundary = min(boundary_gap(state, width, height,hull) for _, state in hold_path)
                result['hold_baseline'] = {'boundary_km': hold_boundary, 'path': [
                    dict(x=state.x, north=state.north, heading_degrees=state.heading_deg) for _, state in hold_path]}
        if hold_minimum:
            result['ship_path_hold_baseline_km'] = {str(c['id']): hold_minimum[c['id']] for c in contacts}
        if hold_torpedo_minimum:
            result['torpedo_hold_baseline_km'] = {str(t['id']): hold_torpedo_minimum[tuple(t['id'])] for t in tracks}

        for label,target,trajectory,platform in trajectories():
            ship_rows, torp_rows, ship_min, torp_min = scan_path(trajectory, contacts, tracks)
            no_worse_than_hold = {cid for cid, gap in ship_min.items()
                                 if cid in hold_minimum and gap >= hold_minimum[cid]-1e-6}
            # Battle 3: compare the worst torpedo gap with holding, never torpedo by torpedo.
            branch_worst = program_worst if program_worst is not None else min(torp_min.values(), default=None)
            torpedo_no_worse = (branch_worst is not None and hold_torpedo_worst is not None and
                                branch_worst >= hold_torpedo_worst-1e-6)
            torpedo_charged = branch_worst is not None and branch_worst < TORPEDO_GAP_KM and not torpedo_no_worse
            points = [{'seconds': t, 'x': state.x, 'north': state.north,
                'heading_degrees': state.heading_deg, 'speed_knots': state.speed_knots,
                'rudder_fraction': state.rudder_fraction} for t, state in trajectory]
            metrics = {'map_clearance_km': float('inf'), 'ship_clearance_km': None, 'torpedo_clearance_km': None}
            hazards = {}
            def hazard(kind, identity, t, clearance, **details):
                marker = (kind, str(identity))
                if marker not in hazards:
                    hazards[marker] = dict(kind=kind, id=identity, first_seconds=t, clearance_km=clearance, **details)
            def waive(kind, identity, t, clearance, baseline):
                waived = result.setdefault('waived_hazards', [])
                if not any(w['kind'] == kind and w['id'] == identity and w['trajectory'] == label for w in waived):
                    waived.append({'kind': kind, 'id': identity, 'trajectory': label, 'seconds': t, 'clearance_km': clearance,
                                   'hold_minimum_km': baseline, 'reason': 'change_of_orders_no_worse_than_holding'})
            branch_boundary = min(boundary_gap(state, width, height,hull) for _, state in trajectory) if hold_boundary is not None else None
            previous_time, previous = trajectory[0]
            escape_clearances={};braking_relief={}
            for index,obstacle in enumerate(obstacles):
                start=hypot(actuation.x-obstacle['x'],actuation.north-obstacle['n'])-obstacle['radius']
                if not start<CENTER_CLEARANCE_KM:continue
                minimum=min(segment_distance(a.x-obstacle['x'],a.north-obstacle['n'],
                    b.x-obstacle['x'],b.north-obstacle['n'])-obstacle['radius']
                    for (_,a),(_,b) in zip(trajectory,trajectory[1:]))
                end_state=trajectory[-1][1]
                finish=hypot(end_state.x-obstacle['x'],end_state.north-obstacle['n'])-obstacle['radius']
                if minimum>=start-.01 and finish>=start+min(.05,CENTER_CLEARANCE_KM-start):
                    escape_clearances[index]={'start_km':start,'minimum_km':minimum,'end_km':finish}
                elif baseline is not None:
                    baseline_minimum=min(segment_distance(a.x-obstacle['x'],a.north-obstacle['n'],
                        b.x-obstacle['x'],b.north-obstacle['n'])-obstacle['radius']
                        for (_,a),(_,b) in zip(baseline,baseline[1:]))
                    if minimum>=baseline_minimum-1e-6:
                        braking_relief[index]={'start_km':start,'minimum_km':minimum,'end_km':finish,
                            'current_input_minimum_km':baseline_minimum,
                            'basis':'reduces_existing_drive_without_worsening_inherited_overlap_forecast'}
            # Legacy circle minima are still logged, even on the exact
            # field path. Distance to a circle is 1-Lipschitz: a whole
            # segment inside the reach disc cannot improve a smaller
            # initial minimum or cross the boundary if farther than reach.
            reach = max(hypot(s.x-actuation.x, s.north-actuation.north) for _, s in trajectory)
            nearest = min((hypot(actuation.x-o['x'], actuation.north-o['n'])-o['radius']
                           for o in obstacles), default=0.)
            possible = [(i, o) for i, o in enumerate(obstacles)
                        if hypot(actuation.x-o['x'], actuation.north-o['n'])-o['radius']
                        <= reach + max(nearest, CENTER_CLEARANCE_KM) + 1e-8]
            for step_idx, (t, state) in enumerate(trajectory):
                clearance = boundary_gap(state, width, height,hull) if exact else min(state.x, width-state.x, state.north, height-state.north)
                metrics['map_clearance_km'] = min(metrics['map_clearance_km'], clearance)
                if clearance < boundary_threshold:
                    if hold_boundary is not None and branch_boundary >= hold_boundary-1e-6:
                        waive('map_boundary', None, t, clearance, hold_boundary)
                    else:
                        hazard('map_boundary', None, t, clearance)
                for index, obstacle in possible:
                    clearance = segment_distance(previous.x-obstacle['x'], previous.north-obstacle['n'],
                        state.x-obstacle['x'], state.north-obstacle['n'])-obstacle['radius']
                    metrics['map_clearance_km'] = min(metrics['map_clearance_km'], clearance)
                    if clearance < CENTER_CLEARANCE_KM and index not in escape_clearances and index not in braking_relief:
                        hazard('public_obstacle', index, previous_time, clearance)
                for contact, clearance in ship_rows[step_idx]:
                    metrics['ship_clearance_km'] = clearance if metrics['ship_clearance_km'] is None else min(metrics['ship_clearance_km'], clearance)
                    if clearance < ship_threshold and contact['id'] not in no_worse_than_hold:
                        hazard('visible_ship_path', contact['id'], previous_time, clearance,
                               team_relation=contact['team_relation'], velocity_known=contact['known'])
                    elif clearance < ship_threshold:
                        waived = result.setdefault('waived_hazards', [])
                        if not any(w['id'] == contact['id'] and w['trajectory'] == label for w in waived):
                            waived.append({'kind': 'visible_ship_path', 'id': contact['id'], 'trajectory': label,
                                           'seconds': previous_time, 'clearance_km': clearance,
                                           'hold_minimum_km': hold_minimum[contact['id']],
                                           'reason': 'change_of_orders_no_worse_than_holding'})
                for track, clearance in torp_rows[step_idx]:
                    metrics['torpedo_clearance_km'] = clearance if metrics['torpedo_clearance_km'] is None else min(metrics['torpedo_clearance_km'], clearance)
                    if program_worst is not None:
                        continue
                    if clearance < TORPEDO_GAP_KM and torpedo_no_worse:
                        waive('observed_torpedo_path', track['id'], previous_time, clearance, hold_torpedo_worst)
                    elif clearance < TORPEDO_GAP_KM:
                        hazard('observed_torpedo_path', track['id'], previous_time, clearance)
                previous_time, previous = t, state
            if program_worst is not None and torpedo_charged:
                hazard('observed_torpedo_path', 'committed_evasion_program', 0., program_worst)
            elif program_worst is not None and program_worst < TORPEDO_GAP_KM:
                waive('observed_torpedo_path', 'committed_evasion_program', 0., program_worst, hold_torpedo_worst)
            branch = {'mode': label, 'points': points, 'metrics': metrics, 'hazards': list(hazards.values()),
                      'increasing_initial_clearance':escape_clearances,'braking_in_initial_overlap':braking_relief}
            if platform is not None:branch['alternative_platform']=platform
            result['trajectories'].append(branch)
            result['hazards'].extend(dict(item, trajectory=label) for item in branch['hazards'])
        if motion.obstructed or confirmed_contact:
            passive=[(0.,actuation)]+rollout(actuation,[(Controls(0,current.rudder),5.)],params,dt=.25,
                                             step_function=advance)
            passive_tips=[_hull_tip_positions(dict(x=s.x,north=s.north,heading_degrees=s.heading_deg),sum(hull))
                          for _,s in passive]
            lowering=(current.telegraph>0 and desired==Controls(0,current.rudder) and key=='s')
            apply_shore_relief(result,arena,passive_tips,lowering,sum(hull))
        if terrain_binding is not None:
            result['terrain_source']=terrain_binding.source
            if terrain_binding.source=='field':
                if terrain_binding.last_seq!=world.sequence and hasattr(terrain_binding,'recheck'):
                    terrain_binding.recheck(world, frame)
                if terrain_binding.source!='field' or terrain_binding.last_seq!=world.sequence:
                    raise ValueError('field observation no longer matches recheck')
                from .field_guard import assess_field_branches
                relief_active=motion.obstructed or confirmed_contact
                evidence=[dict(x=s.x,north=s.north,heading_degrees=s.heading_deg) for _,s in passive] if relief_active else None
                if relief_active and terrain_binding.occupied is None:raise ValueError('no verified local shoreline identity')
                # Re-evaluate one notch at a time only for a stationary,
                # confirmed, occupied shore contact. Keep all other hazards.
                pinned_braking=bool(relief_active and lowering and confirmed_contact and
                    motion.obstructed and getattr(world,'collision_warning_level',None)==4 and
                    abs(world.speed_knots)<=1 and abs(initial.speed_knots)<=1 and
                    after==Controls(current.telegraph-1,current.rudder) and not parallel_helm)
                assess_field_branches(result,arena,terrain_binding,passive=evidence,
                                      lowering=relief_active and lowering,pinned_braking=pinned_braking)
                if (result['hazards'] and not relief_active and not world.jammed_axes
                        and not torpedo_program and ram_target is None and not platform_context):
                    recover_release(result,current=current,desired=desired,group=parallel_helm,
                        model=dynamics,start=actuation,binding=terrain_binding,contacts=contacts,
                        tracks=tracks,scan=scan_path,horizon=HORIZON_SECONDS,
                        ship_gap=ship_threshold,torpedo_gap=TORPEDO_GAP_KM,
                        hold_minimum=hold_minimum,hold_torpedo_worst=hold_torpedo_worst)
        result['allowed'] = not result['hazards']
        result['status'] = 'no_forecast_hazard_in_declared_envelope' if result['allowed'] else 'navigation_recheck_hold'
        result['replan_required'] = not result['allowed']
        if result['replan_required'] and hold_path is not None and not (motion.obstructed or confirmed_contact):
            result['confirmed_controls_projection']=[
                dict(seconds=t,x=s.x,north=s.north,heading_degrees=s.heading_deg,speed_knots=s.speed_knots,
                     rudder_fraction=s.rudder_fraction,yaw_rate_deg_s=s.yaw_rate_deg_s) for t,s in hold_path]
    except (ValueError, TypeError, KeyError) as error:
        result['hazards'].append({'kind': 'navigation_observation_unavailable', 'reason': str(error)})
        result['status'] = 'navigation_observation_unavailable'
        result['replan_required'] = True
    return result


def _hull_tip_positions(point,half_length=.28205):
    angle=radians(point['heading_degrees'])
    return [(point['x']+sign*half_length*sin(angle),point['north']+sign*half_length*cos(angle)) for sign in (1,-1)]


def apply_shore_relief(proposed,arena,passive_tips=None,lowering=False,half_length=.28205):
    """Verify both hull tips for every inherited island in each five-second branch."""
    branches=proposed['trajectories']
    if not branches:return
    relief=[]
    for branch in branches:
        path=[p for p in branch['points'] if p['seconds']<=5]
        if not path or path[0]['seconds']!=0 or path[-1]['seconds']!=5:
            raise ValueError('incomplete local relief projection')
        offsets=[_hull_tip_positions(p,half_length) for p in path];allowed=set();minimum_delta=None;end_gain=None
        comparisons=[]
        for i,ob in enumerate(arena['obstacles']):
            x=ob['x']+arena['widthKm']/2;n=ob['n']+arena['heightKm']/2
            initial=[hypot(px-x,pn-n)-ob['radiusKm'] for px,pn in offsets[0]]
            if min(initial)>=CENTER_CLEARANCE_KM and hypot(path[0]['x']-x,path[0]['north']-n)-ob['radiusKm']>=CENTER_CLEARANCE_KM:
                continue
            delta=min(segment_distance(a[j][0]-x,a[j][1]-n,b[j][0]-x,b[j][1]-n)-ob['radiusKm']-initial[j]
                      for a,b in zip(offsets,offsets[1:]) for j in (0,1))
            minimum_delta=delta if minimum_delta is None else min(delta,minimum_delta)
            gain=min(hypot(px-x,pn-n)-ob['radiusKm']-start
                     for (px,pn),start in zip(offsets[-1],initial))
            end_gain=gain if end_gain is None else min(end_gain,gain)
            relative=None
            if passive_tips is not None:
                if len(passive_tips)!=len(offsets):raise ValueError('passive coast and candidate timestamps differ')
                relative=min(segment_distance(a[j][0]-x,a[j][1]-n,b[j][0]-x,b[j][1]-n)-
                             segment_distance(pa[j][0]-x,pa[j][1]-n,pb[j][0]-x,pb[j][1]-n)
                             for a,b,pa,pb in zip(offsets,offsets[1:],passive_tips,passive_tips[1:]) for j in (0,1))
                passive_delta=min(segment_distance(a[j][0]-x,a[j][1]-n,b[j][0]-x,b[j][1]-n)-ob['radiusKm']-initial[j]
                                  for a,b in zip(passive_tips,passive_tips[1:]) for j in (0,1))
                comparisons.append(dict(id=i,passive_delta_km=passive_delta,relative_delta_km=relative))
            eligible=relative>=-.001 if relative is not None and passive_delta < -1e-9 else delta>=-.005
            if lowering or eligible:
                allowed.add(i)
            else:
                branch['hazards'].append(dict(kind='shore_tip_clearance_decreases',id=i,minimum_delta_km=delta))
        # Keep hazards from all other sources and all previously clear obstacles.
        branch['hazards']=[h for h in branch['hazards'] if h['kind']!='public_obstacle' or h['id'] not in allowed]
        if minimum_delta is None:
            branch['hazards'].append(dict(kind='obstruction_without_inherited_shore_proxy'))
        relief.append(dict(mode=branch['mode'],minimum_tip_delta_km=minimum_delta,terminal_tip_gain_km=end_gain,
                           passive_comparisons=comparisons,lowering_ahead_thrust=lowering))
    proposed['hazards']=[h for h in proposed['hazards'] if 'trajectory' not in h]
    for branch in branches:
        proposed['hazards'].extend(dict(h,trajectory=branch['mode']) for h in branch['hazards'])
    proposed.update(motion_prediction='obstructed',shore_relief=relief)
    return
