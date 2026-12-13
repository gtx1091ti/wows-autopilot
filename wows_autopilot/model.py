from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Literal


@dataclass(frozen=True)
class Contact:
    id: str
    kind: Literal['DD', 'CA', 'BB', 'CV', 'SS']
    x: float
    y: float
    observed_at: float
    team: str = 'enemy'
    visible: bool = True
    confidence: float = 1.0
    vx: float = 0.0  # km/s, east
    vy: float = 0.0  # km/s, north
    hp_fraction: float = 1.0
    torpedo_capable: bool = False
    line_of_sight: bool = False
    secondary_arc: bool = False
    main_aim_verified: bool = False
    main_aim_error: float | None = None
    marker: tuple[float, float] | None = None


@dataclass(frozen=True)
class Torpedo:
    x: float
    y: float
    vx: float
    vy: float
    observed_at: float
    confidence: float = 1.0


@dataclass(frozen=True)
class Consumable:
    ready: bool = False
    active: bool = False
    charges: int = 0


@dataclass(frozen=True)
class OwnShip:
    x: float
    y: float
    heading: float  # clockwise from north, degrees
    speed: float  # km/s in game map coordinates; must be calibrated, not UI knots
    hp: float
    max_hp: float
    healable_hp: float = 0
    fires: int = 0
    flooding: bool = False
    steering_disabled: bool = False
    main_ready: bool = False
    secondary_target: str | None = None
    consumables: dict[str, Consumable] = field(default_factory=dict)


@dataclass(frozen=True)
class MapGeometry:
    name: str
    bounds: tuple[float, float, float, float]  # xmin, ymin, xmax, ymax
    islands: tuple[tuple[tuple[float, float], ...], ...] = ()
    verified: bool = False


@dataclass(frozen=True)
class Observation:
    frame_id: str
    observed_at: float  # monotonic seconds within this run
    phase: str
    confidence: float
    own: OwnShip | None = None
    contacts: tuple[Contact, ...] = ()
    torpedoes: tuple[Torpedo, ...] = ()
    map: MapGeometry | None = None
    battle_id: str | None = None
    mode: str | None = None
    ship: str | None = None
    daily_xp: int | None = None
    daily_goal: int | None = None
    daily_period: str | None = None  # read from game/session boundary, not PC midnight
    nav_goal: tuple[float, float] | None = None
    focused: bool = True


@dataclass(frozen=True)
class Action:
    kind: str
    payload: dict
    reason: str
    frame_id: str
    expires_at: float
    priority: int


@dataclass(frozen=True)
class Decision:
    state: str
    actions: tuple[Action, ...] = ()
    reasons: tuple[str, ...] = ()
    metrics: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Profile:
    ship: str = 'Schlieffen'
    mode: str = 'asymmetric'
    calibrated: bool = False
    max_age: float = 1.5
    min_confidence: float = 0.9
    secondary_range: float = 12.5  # observed current port configuration, 2026-12-03
    small_ship_danger_range: float = 6.0
    bb_danger_range: float = 12.0
    broadside_min_angle: float = 55.0
    max_speed: float = 0.1  # provisional game-world km/s, not a claimed ship statistic
    acceleration: float = 0.003
    turn_rate: float = 2.0
    hull_clearance: float = 0.35
    horizon: int = 30
    step: float = 1.0
    lock_dwell: float = 12.0


def decode_observation(raw: dict) -> Observation:
    """Strict dataclass fields; reject NaN/Inf before policy arithmetic."""
    def check(value):
        if isinstance(value, float) and not isfinite(value):
            raise ValueError('non-finite observation')
        if isinstance(value, dict):
            for item in value.values():
                check(item)
        elif isinstance(value, (tuple, list)):
            for item in value:
                check(item)
    check(raw)
    data = dict(raw)
    if data.get('own') is not None:
        own = dict(data['own'])
        own['consumables'] = {k: Consumable(**v) for k, v in own.get('consumables', {}).items()}
        data['own'] = OwnShip(**own)
        if not 0 <= data['own'].hp <= data['own'].max_hp or data['own'].max_hp <= 0:
            raise ValueError('invalid hit points')
    data['contacts'] = tuple(Contact(**v) for v in data.get('contacts', ()))
    data['torpedoes'] = tuple(Torpedo(**v) for v in data.get('torpedoes', ()))
    if data.get('map') is not None:
        data['map'] = MapGeometry(**data['map'])
        xmin, ymin, xmax, ymax = data['map'].bounds
        if xmin >= xmax or ymin >= ymax:
            raise ValueError('invalid map bounds')
    return Observation(**data)
