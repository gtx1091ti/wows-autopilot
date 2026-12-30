"""Offline profile reader. Keeping this outside assets/fleet is intentional."""
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import permutations
import json
from math import isfinite
from pathlib import Path

from wows_autopilot.firing_arcs import available, inside
from wows_autopilot.fleet_motion import catalogue, hull_capsule
from .motion import XY, centre, difference


@dataclass(frozen=True)
class Mount:
    key: str
    offset: XY
    base: float
    sector: tuple
    dead: tuple
    barrels: int
    dps: float  # degrees per second
    reload_s: float
    fans: tuple
    interval_s: float = 0.
    measured: bool = False

    def can_fire(self, relative):
        return available(relative, {'horizSector': self.sector, 'deadZone': self.dead}, self.base)

    def traverse(self, start, end):
        """Travel in the physical sector. A dead zone inhibits release, not rotation."""
        a, b = self.sector
        if a == b:
            return abs(difference(end, start))
        if not all(inside((value - self.base) % 360, a, b) for value in (start, end)):
            return float('inf')
        return abs((end - self.base - a) % 360 - (start - self.base - a) % 360)


@dataclass(frozen=True)
class Battery:
    mounts: tuple[Mount, ...]
    range_km: float
    ammo_id: int
    flight_s: tuple = ()
    speed_kn: float = 0.
    arming_s: float = 0.


@dataclass(frozen=True)
class Profile:
    parameter: int
    name: str
    role: str
    main: Battery
    tubes: Battery | None


@lru_cache(maxsize=1)
def audited():
    data = json.loads(Path(__file__).with_name('catalog.json').read_bytes())
    motion = catalogue()
    if (data['schema'] != 1 or data['offline_only'] is not True
            or any(data[key] != motion[key] for key in ('build', 'source_sha256'))):
        raise ValueError('experiment build does not match movement data')
    return data


def _mounts(parameter, rows):
    axis, beam = hull_capsule(parameter)
    return tuple(Mount(r['hardpoint'], XY(r['reference_xy'][0] * beam,
                                           r['reference_xy'][1] * (axis + beam)),
                       r['base'], tuple(r['sector']), tuple(map(tuple, r['dead'])),
                       r['barrels'], r['rotation'], r['reload'], tuple(r.get('fan_values_deg', ())),
                       r.get('interval_s', 0.))
                 for r in rows)


@lru_cache(maxsize=16)
def profile(parameter, torpedo_module=None):
    item = audited()['ships'][str(parameter)]
    main = item['main']
    guns = Battery(_mounts(parameter, main['mounts']), main['range_km'],
                   main['he_id'], tuple(main['he_time_s']))
    choices = item['torpedoes']
    if torpedo_module is None and len(choices) == 1:
        torpedo_module, = choices
    # Missing selection on a ship with multiple possible kits: HE is still known.
    tubes = None
    if torpedo_module is not None:
        if torpedo_module not in choices:
            raise ValueError('unrecognised torpedo module')
        t = choices[torpedo_module]
        tubes = Battery(_mounts(parameter, t['mounts']), t['range_km'], t['ammo_id'],
                        speed_kn=t['speed_kn'], arming_s=t['arming_s'])
    return Profile(parameter, item['name'], item['role'], guns, tubes)


def bind_positions(battery, own, observations, *, uncertainty_km):
    """World coordinates in map km, same timestamp. Never infer a live HUD index.

    Require a unique one-to-one assignment compatible with the given error bound.
    Ambiguous, incomplete and duplicated samples do not certify a launcher.
    """
    if not isfinite(uncertainty_km) or not 0 <= uncertainty_km or len(battery.mounts) > 6:
        raise ValueError('invalid geometry uncertainty or unsupported layout')
    local = tuple((p - centre(own)).rotated(-own.heading_deg) for p in observations)
    if len(local) != len(battery.mounts) or len(set(local)) != len(local):
        return None
    valid = [order for order in permutations(local)
             if all((p - m.offset).norm() <= uncertainty_km + 1e-9
                    for p, m in zip(order, battery.mounts))]
    if len(valid) != 1:
        return None
    return replace(battery, mounts=tuple(replace(m, offset=p, measured=True)
                                        for p, m in zip(valid[0], battery.mounts)))
