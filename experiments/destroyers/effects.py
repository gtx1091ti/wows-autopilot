"""Resolve equipment and the two separate effects of TriggerSpeed from source data."""
from dataclasses import replace
from math import ceil, isfinite

from wows_autopilot.fleet_motion import effective_config
from .profiles import audited, profile


def _validate(cfg, learned):
    if cfg.kind != 'Destroyer' or str(cfg.ship_id) not in audited()['ships']:
        raise ValueError('experimental destroyer profile required')
    if not isinstance(learned, bool):
        raise ValueError('explicit learned state required')


def speed_branches(cfg, *, learned, detected, panel_kn=None):
    """Return alternatives from a pristine loadout. The effective H-panel wins.

    Missing or stale visibility must be supplied as None. A possible branch
    never proves concealment or authorizes a turn. Apply sensor or skill only
    once, directly to the original unmodified equipment configuration.
    """
    _validate(cfg, learned)
    if detected is not None and type(detected) is not bool:
        raise ValueError('invalid detection state')
    if panel_kn is not None:
        return {'panel': effective_config(cfg, (panel_kn, None, bool(cfg.boost)))}
    if not learned:
        return {'base': cfg}
    branches = {}
    if detected is not False:
        branches['visible'] = cfg
    if detected is not True:
        modifiers = dict(cfg.modifiers)
        skill = audited()['effects']['TriggerSpeed']
        modifiers['speedCoef'] = modifiers.get('speedCoef', 1.) * skill['active']['speedCoef']
        branches['concealed'] = replace(cfg, modifiers=modifiers)
    return branches


def armed_profile(cfg, *, learned, torpedo_module=None, torpedo_speed=False, torpedo_reload=False):
    """Observed kit, not an assertion of installability. No assumed reload booster."""
    _validate(cfg, learned)
    source = audited()['effects']
    base = profile(cfg.ship_id, torpedo_module)
    modifiers = {}
    if type(torpedo_speed) is not bool or type(torpedo_reload) is not bool:
        raise ValueError('unknown torpedo modifiers')
    if torpedo_speed:
        modifiers['torpedoSpeedMultiplier'] = source['TorpedoSpeed']
    if torpedo_reload:
        modifiers['GTShotDelay'] = source['TorpedoReload']
    for name in cfg.equipment:
        for key, factor in source['equipment'].get(name, {}).items():
            modifiers[key] = modifiers.get(key, 1.) * factor
    if learned:
        for key, factor in source['TriggerSpeed']['learned'].items():
            modifiers[key] = modifiers.get(key, 1.) * factor

    def change(battery, key):
        speed = modifiers.get(key + 'RotationSpeed', 1.)
        reload_factor = modifiers.get(key + 'ShotDelay', 1.)
        mounts = tuple(replace(m, dps=m.dps * speed, reload_s=m.reload_s * reload_factor)
                       for m in battery.mounts)
        reach = modifiers.get('GMMaxDist' if key == 'GM' else 'torpedoRangeCoefficient', 1.)
        length = battery.range_km * reach
        if not isfinite(length) or length <= 0 or (
                battery.flight_s and ceil(length) >= len(battery.flight_s)):
            raise ValueError('unsupported ballistic range')
        return replace(battery, mounts=mounts, range_km=length,
                       speed_kn=battery.speed_kn * modifiers.get('torpedoSpeedMultiplier', 1.))
    return replace(base, main=change(base.main, 'GM'),
                   tubes=change(base.tubes, 'GT') if base.tubes else None)
