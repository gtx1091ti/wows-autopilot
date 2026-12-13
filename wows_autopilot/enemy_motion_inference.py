"""Shared, causal engine/rudder hypothesis inference for final-shot preparation.

Candidate compatibility is conditional on the supplied ship profiles and search
grid. It is not observation of the enemy's controls or a firing authorization.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
from math import copysign, isfinite
from time import perf_counter
from .control_rollout import MotionParameters
from .enemy_propulsion import EnemyPropulsionHypothesis, EnemySteeringHypothesis
from .motion_hypothesis_filter import assess
from .propulsion import PropulsionState, advance


@dataclass(frozen=True)
class MotionProfileHypothesis:
    name: str
    ship_parameter_id: int
    parameters: MotionParameters
    source: str

    def __post_init__(self):
        p = self.parameters
        if not self.name or not self.source or type(self.ship_parameter_id) is not int or self.ship_parameter_id <= 0:
            raise ValueError('named ship-bound profile and provenance required')
        if p.propulsion is None:
            raise ValueError('ship-specific propulsion required')
        values = (p.km_per_second_per_knot, p.turning_radius_km, p.yaw_tau, p.rudder_exponent)
        if not all(isfinite(v) and v > 0 for v in values):
            raise ValueError('positive steering response parameters required')


def initial_rudder_candidates(parameters, speed_knots, turn_rate_rad_s,
                              turn_acceleration_rad_s2=None):
    """Invert the declared yaw-lag model, retaining alternatives for noise.

    omega_dot = (omega_equilibrium - omega) / yaw_tau. A turning ship
    can already be centering or counter-steering; omega alone cannot tell.
    The derivative is a supplied causal estimate, never a future difference.
    """
    values = (speed_knots, turn_rate_rad_s)
    if not all(isfinite(v) for v in values) or (turn_acceleration_rad_s2 is not None and not isfinite(turn_acceleration_rad_s2)):
        raise ValueError('finite observed motion required')
    full_rate = speed_knots * parameters.km_per_second_per_knot / parameters.turning_radius_km
    if abs(full_rate) < 1e-5:
        # Near a stop, yaw does not identify the rudder. Keep both directions.
        return (-1., 0., 1.)
    rates = [turn_rate_rad_s]
    if turn_acceleration_rad_s2 is not None:
        rates.append(turn_rate_rad_s + parameters.yaw_tau * turn_acceleration_rad_s2)
    candidates = {0.}
    for rate in rates:
        effective = max(-1., min(1., rate / full_rate))
        candidates.add(copysign(abs(effective) ** (1 / parameters.rudder_exponent), effective))
    return tuple(sorted(candidates))


def build_candidates(observations, profiles, *, context, target_id, ship_parameter_id,
                     initial_turn_rate_rad_s, initial_turn_acceleration_rad_s2=None):
    if not 1 <= len(profiles) <= 4 or len({p.name for p in profiles}) != len(profiles):
        raise ValueError('one to four uniquely named profile hypotheses required')
    if not observations:
        raise ValueError('motion history required')
    first = observations[0]
    speed = first['speed_knots']
    candidates = []
    for profile in profiles:
        if profile.ship_parameter_id != ship_parameter_id:
            raise ValueError('profile belongs to a different ship')
        p = profile.parameters.propulsion
        equilibrium = p.power_forward * (speed / p.max_forward) ** 2 if speed >= 0 else -p.power_reverse * (speed / p.max_reverse) ** 2
        powers = sorted({-p.power_reverse, 0., equilibrium, p.power_forward})
        rudders = initial_rudder_candidates(profile.parameters, speed, initial_turn_rate_rad_s,
                                            initial_turn_acceleration_rad_s2)
        for gear in (-1, 0, 1, 2, 3, 4):
            for power_index, power in enumerate(powers):
                for command in (-2, -1, 0, 1, 2):
                    for initial_index, initial in enumerate(rudders):
                        name = f'{profile.name}:g{gear}:p{power_index}:r{command}:i{initial_index}'
                        steering = EnemySteeringHypothesis(profile.parameters, initial, ((0, command),),
                            profile.source + '; hidden rudder hypothesis', ship_parameter_id)
                        candidates.append(EnemyPropulsionHypothesis(name, context, first['sequence'], target_id,
                            p, PropulsionState(speed, power, gear), gear, first['heading_radians'], initial_turn_rate_rad_s,
                            profile.source, 'enumerated gear/power/rudder; not observed controls', ship_parameter_id,
                            steering=steering))
    return tuple(candidates)


def transition_candidates(seeds, span):
    """Bounded single changes, including independently timed throttle/rudder.

    Seeds are selected from past-motion fit, never recorded control labels.
    Repeated changes and changes outside this timing grid remain unmodeled.
    """
    if not 0 < span <= 12 or not 1 <= len(seeds) <= 8:
        raise ValueError('bounded seed set and history required')
    result = []
    for seed in seeds:
        old_gear = seed.commanded_gear
        old_rudder = seed.steering.rudder_commands[0][1]
        for fraction in (.25, .5, .75):
            at = span * fraction
            for gear in (-1, 0, 1, 2, 3, 4):
                for rudder in (-2, -1, 0, 1, 2):
                    if (gear, rudder) == (old_gear, old_rudder):
                        continue
                    result.append(replace(seed, name=seed.name+f':change{fraction}:g{gear}:r{rudder}',
                        gear_commands=((0, old_gear), (at, gear)) if gear != old_gear else None,
                        steering=replace(seed.steering, rudder_commands=((0, old_rudder), (at, rudder)) if rudder != old_rudder else ((0, old_rudder),))))
        for gear_at, rudder_at in ((span/3, 2*span/3), (2*span/3, span/3)):
            for gear in (-1, 0, 1, 2, 3, 4):
                for rudder in (-2, -1, 0, 1, 2):
                    if gear == old_gear or rudder == old_rudder:
                        continue
                    result.append(replace(seed, name=seed.name+f':separate{gear_at}:g{gear}:r{rudder}',
                        gear_commands=((0, old_gear), (gear_at, gear)),
                        steering=replace(seed.steering, rudder_commands=((0, old_rudder), (rudder_at, rudder)))))
    return tuple(result)


def infer_motion(observations, profiles, *, context, target_id, ship_parameter_id,
                 initial_turn_rate_rad_s, initial_turn_acceleration_rad_s2=None,
                 speed_source, include_transitions=True, cache_propulsion=True, **tolerances):
    started = perf_counter()
    bank = build_candidates(observations, profiles, context=context, target_id=target_id,
        ship_parameter_id=ship_parameter_id, initial_turn_rate_rad_s=initial_turn_rate_rad_s,
        initial_turn_acceleration_rad_s2=initial_turn_acceleration_rad_s2)
    compatible, diagnostics = [], []
    # Mirrored turns and different headings often share the exact engine state.
    # Cache only this inference call, with no rounding or older-frame reuse.
    solver = lru_cache(maxsize=65536)(advance) if cache_propulsion else None

    def evaluate(candidates):
        # Chunking bounds each numerical call; it never discards alternatives.
        for start in range(0, len(candidates), 128):
            report = assess(observations, candidates[start:start+128], context=context, target_id=target_id,
                ship_parameter_id=ship_parameter_id, speed_source=speed_source, propulsion_solver=solver, **tolerances)
            compatible.extend(report['compatible_hypotheses'])
            diagnostics.extend(report['diagnostics'])

    evaluate(bank)
    transitions = ()
    if include_transitions:
        by_name = {h.name: h for h in bank}
        # Preserve each configuration's transition alternatives even when a
        # constant-control hypothesis already happens to fit the observations.
        seeds = []
        for profile in profiles:
            ranked = sorted((d for d in diagnostics if d['name'].startswith(profile.name+':')),
                            key=lambda d: d['normalized_score'])
            seeds.extend(by_name[d['name']] for d in ranked[:2])
        transitions = transition_candidates(seeds, observations[-1]['game_clock']-observations[0]['game_clock'])
        evaluate(transitions)
    count = len(compatible)
    return {'state': 'ambiguous_candidates' if count > 1 else 'single_compatible_candidate' if count else 'no_candidate_explains_history',
        'compatible_hypotheses': tuple(compatible), 'diagnostics': sorted(diagnostics, key=lambda d: d['normalized_score']),
        'context': context, 'target_id': target_id, 'ship_parameter_id': ship_parameter_id,
        'source_frame': observations[-1]['sequence'], 'observed_at': observations[-1]['game_clock'],
        'history_seconds': observations[-1]['game_clock']-observations[0]['game_clock'],
        'candidate_count': len(bank)+len(transitions), 'transition_candidate_count': len(transitions),
        'elapsed_seconds': perf_counter()-started, 'speed_source': speed_source,
        'propulsion_cache': solver.cache_info()._asdict() if solver else None,
        'selected_hypothesis': None, 'engine_state_directly_observed': False,
        'limitations': ['Finite initial power and rudder grid; unknown equipment requires explicit profile hypotheses.',
            'Transitions explored from two best historical seeds per profile; not an exhaustive control-history search.',
            'One change per control on a finite timing grid; future controls are assumed held.',
            'Turning drag remains an empirical ship-specific approximation.'],
        'input_sent': False, 'weapon_release_authorized': False}


def final_predictions(world, inference, *, dimensions, aim_part, horizon_s=15):
    """Bridge all surviving states to fire control without picking a hidden state."""
    from .main_fire_control import propulsion_predictions, MAX_FINAL_CANDIDATES
    from .motion_equivalence import group_equivalent_hypotheses
    identity = (world.source_session+'/'+str(world.battle_serial), world.sequence, world.game_clock)
    if identity != (inference['context'], inference['source_frame'], inference['observed_at']):
        raise ValueError('inference does not belong to this current world observation')
    hypotheses = inference['compatible_hypotheses']
    base = {'predictions': (), 'candidate_count': len(hypotheses), 'input_sent': False,
            'weapon_release_authorized': False, 'selected_hypothesis': None}
    if not hypotheses:
        return dict(base, state='no_candidate_explains_history')
    grouped=group_equivalent_hypotheses(hypotheses)
    base.update(distinct_candidate_count=grouped['distinct_count'],equivalent_members=grouped['members'],
                equivalence_is_exact=True)
    if grouped['distinct_count'] > MAX_FINAL_CANDIDATES:
        return dict(base, state='candidate_count_exceeds_final_budget')
    predictions = propulsion_predictions(world, inference['target_id'], grouped['representatives'], horizon_s,
                                         dimensions=dimensions, aim_part=aim_part)
    return dict(base, state='all_candidates_projected', predictions=predictions)
