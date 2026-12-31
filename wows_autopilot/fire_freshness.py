"""Local observation deadlines, checked again at the mouse-down boundary.

These ages start at client reads. They do not measure the age of the underlying
server state or prove that two UI components were updated on the same frame.
"""
from dataclasses import dataclass
from math import isfinite


# One fresh observation after the last applied camera counts (feedback.md 33).
MIN_OBSERVED_AFTER_INPUT_S=.03


@dataclass(frozen=True)
class ShotFreshness:
    anchor_game_clock: float
    anchor_monotonic: float
    weapon_observed_at: float
    geometry_observed_at: float
    motion_observed_at: float
    plan_observed_at: float

    def assess(self, now_monotonic):
        values = (self.anchor_game_clock, self.anchor_monotonic, now_monotonic,
                  self.weapon_observed_at, self.geometry_observed_at,
                  self.motion_observed_at, self.plan_observed_at)
        if not all(isfinite(v) for v in values) or now_monotonic < self.anchor_monotonic:
            raise ValueError('invalid release observation clock')
        now = self.anchor_game_clock + now_monotonic - self.anchor_monotonic
        stamps = {'weapon': self.weapon_observed_at, 'geometry': self.geometry_observed_at,
                  'motion': self.motion_observed_at, 'plan': self.plan_observed_at}
        limits = {'weapon': .15, 'geometry': .15, 'motion': .25, 'plan': 1.1}
        ages = {name: now - stamp for name, stamp in stamps.items()}
        expired = [name for name, age in ages.items() if not 0 <= age <= limits[name]]
        return {'checked_game_clock': now, 'checked_monotonic': now_monotonic,
                'ages_seconds': ages, 'limits_seconds': limits,
                'locally_current': not expired, 'expired_or_future': expired,
                'source_update_times_verified': False}

    def require_current(self, now_monotonic):
        result = self.assess(now_monotonic)
        if not result['locally_current']:
            raise ValueError('shot observation expired before mouse-down: ' +
                             ', '.join(result['expired_or_future']))
        return result
