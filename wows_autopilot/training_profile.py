"""Named training ceilings; looking up a ceiling is not execution authority.

Full-battle limits require BOTH an explicit full profile and a capture bearing
the same purpose. Old short experiments keep their existing ceilings. These
helpers carry no mutable deadline and cannot renew a capture or an input lease.
"""
from dataclasses import dataclass
from math import isfinite


SHORT = 'bounded_training'
FULL = 'full_battle_training'
RAPID = 'rapid_main_training'
ASYMMETRIC = 'asymmetric_battle'
SHORT_PURPOSES = frozenset(('field_capture', 'static_aim_lab', 'moving_aim_lab'))


@dataclass(frozen=True)
class CaptureCaps:
    purpose: str
    max_wall_seconds: int
    max_samples: int


@dataclass(frozen=True)
class TrainingProfileCaps:
    name: str
    max_duration_seconds: int
    max_navigation_inputs: int
    max_fire_events: int
    max_physical_clicks: int
    max_capture_wall_seconds: int
    max_capture_samples: int
    allowed_capture_purposes: frozenset[str]

    @property
    def max_clicks(self):
        return self.max_physical_clicks


_PROFILES = {
    SHORT: TrainingProfileCaps(SHORT, 180, 180, 8, 8, 300, 600, SHORT_PURPOSES),
    FULL: TrainingProfileCaps(FULL, 600, 600, 20, 40, 900, 1800, frozenset((FULL,))),
    # Explicit private battery drill, using the same bounded FULL telemetry.
    # No increase to default, regular training or live battle allowances.
    RAPID: TrainingProfileCaps(RAPID, 600, 600, 96, 192, 900, 1800, frozenset((FULL,))),
    ASYMMETRIC: TrainingProfileCaps(ASYMMETRIC, 1800, 1800, 200, 400, 2100, 4200, frozenset((ASYMMETRIC,))),
}
_CAPTURES = {
    'field_capture': CaptureCaps('field_capture', 90, 180),
    'static_aim_lab': CaptureCaps('static_aim_lab', 300, 600),
    'moving_aim_lab': CaptureCaps('moving_aim_lab', 300, 600),
    FULL: CaptureCaps(FULL, 900, 1800),
    ASYMMETRIC: CaptureCaps(ASYMMETRIC, 2100, 4200),
}


def _profile(profile):
    name = SHORT if profile is None else profile
    if not isinstance(name, str) or name not in _PROFILES:
        raise ValueError('unknown training profile; explicit named profile required')
    return _PROFILES[name]


def capture_caps(purpose=None):
    name = 'field_capture' if purpose is None else purpose
    if not isinstance(name, str) or name not in _CAPTURES:
        raise ValueError('unknown capture purpose')
    return _CAPTURES[name]


def resolve_training_profile(profile_name=None, *, capture_purpose=None):
    """Resolve strict profile/purpose pairing, without inventing quotas."""
    profile = _profile(profile_name)
    capture = capture_caps(capture_purpose)
    if capture.purpose not in profile.allowed_capture_purposes:
        raise ValueError('training profile and capture purpose do not match')
    return profile


# Observed private gun drills used up to 3.21 reservations/s including
# advance pairs. This is an upper bound, never a reset or an input rate.
GUNBOAT_EVENTS_PER_SECOND=4


def gunboat_budget(seconds):
    if type(seconds) not in (int,float) or not 0<seconds<=_PROFILES[ASYMMETRIC].max_duration_seconds:
        raise ValueError('bounded gunboat duration required')
    return int(seconds*GUNBOAT_EVENTS_PER_SECOND)


def training_profile_limits(profile=None,*,parameter_id=None):
    """Read-only ceilings for staging; call validate_profile_capture to bind."""
    caps = _profile(profile)
    if caps.name==ASYMMETRIC and parameter_id is not None:
        from .ship_identity import GUNBOATS
        if parameter_id in GUNBOATS:
            from dataclasses import replace
            maximum=gunboat_budget(caps.max_duration_seconds)
            caps=replace(caps,max_fire_events=maximum,max_physical_clicks=2*maximum)
    return {'name': caps.name, 'max_duration_seconds': caps.max_duration_seconds,
        'max_navigation_inputs': caps.max_navigation_inputs, 'max_fire_events': caps.max_fire_events,
        'max_clicks': caps.max_physical_clicks, 'max_capture_wall_seconds': caps.max_capture_wall_seconds,
        'max_capture_samples': caps.max_capture_samples,
        'capture_purpose': next(iter(caps.allowed_capture_purposes)) if len(caps.allowed_capture_purposes)==1 else None,
        'allowed_capture_purposes': tuple(sorted(caps.allowed_capture_purposes))}


def consumable_profile_limits(profile=None, parameter_id=None):
    """Hard caps only; the host still takes min(cap, initially observed charges)."""
    caps = _profile(profile)
    limits=({'damage_control': 5, 'repair': 4, 'hydro': 3} if caps.name in (FULL, ASYMMETRIC) else
            {'damage_control': 1, 'repair': 1, 'hydro': 1})
    if caps.name==ASYMMETRIC:
        from .combat_instruction import spec, INSTRUCTION
        from .ship_identity import LATOUCHE_TREVILLE, KNIFE_SHIPS, GUNBOATS, GERMAN_LARGE_CRUISERS, unlimited_damage_control
        if unlimited_damage_control(parameter_id):
            # The shortest observed active period on this roster is 5 s.
            # A coarse upper bound only. Fresh READY + a confirmed cycle
            # are still mandatory. Never manufacture or replenish charges.
            limits['damage_control']=caps.max_duration_seconds//5
        instruction=spec(parameter_id)
        if instruction:
            # Refillable meter. One press per verified charge, additionally
            # bounded by the original duration and the minimum active time.
            limits[INSTRUCTION]=int(caps.max_duration_seconds/instruction['boostDuration'])
        if parameter_id in GUNBOATS:
            # Only actual, bound charges may be used, including optional heal.
            return {'damage_control':limits['damage_control'],'engine_boost':4,'repair':4}
        if parameter_id in KNIFE_SHIPS:
            return {'damage_control':limits['damage_control'], 'engine_boost':4}
        if parameter_id==LATOUCHE_TREVILLE:
            limits.update(engine_boost=4,auxiliary_boost=4)
        if parameter_id in GERMAN_LARGE_CRUISERS:
            # The actual loadout provides either sonar or the auxiliary
            # booster. The original per-battle observation caps both.
            limits.update(auxiliary_boost=4,hydro=4)
    return limits


def validate_profile_capture(profile, limits):
    """Validate actual one-shot capture limits under the explicit profile.

    Capture reuse, tightening-only updates and original monotonic deadlines are
    enforced by their existing stateful probe/scope owners, never by relabeling
    an old capture with this helper's returned ceilings.
    """
    if not isinstance(limits, dict):
        raise ValueError('actual capture limits dictionary required')
    purpose = limits.get('purpose', 'field_capture')
    if not isinstance(purpose, str):
        raise ValueError('explicit capture purpose must be a known string')
    caps = resolve_training_profile(profile, capture_purpose=purpose)
    capture = capture_caps(purpose)
    identity, wall, samples = limits.get('id'), limits.get('wall_seconds'), limits.get('samples')
    if not isinstance(identity, str) or not 1 <= len(identity) <= 80:
        raise ValueError('bounded original capture identity required')
    if type(wall) not in (int, float) or not isfinite(wall) or not 0 < wall <= capture.max_wall_seconds:
        raise ValueError('capture wall limit outside named purpose')
    if type(samples) is not int or not 1 <= samples <= capture.max_samples:
        raise ValueError('capture sample limit outside named purpose')
    if limits.get('start_when', 'battle_active') not in ('battle_active', 'visible_enemy'):
        raise ValueError('unknown capture start condition')
    wait = limits.get('wait_wall_seconds', 300)
    if type(wait) not in (int, float) or not isfinite(wait) or not 0 < wait <= 300:
        raise ValueError('capture initial wait remains bounded to300s')
    return caps
