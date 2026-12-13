from math import hypot

from .model import Action, Decision, Observation, Profile
from .navigation import plan


class Controller:
    def __init__(self, profile: Profile | None = None):
        self.profile = profile or Profile()
        self.battle_id = None
        self.lock_since = 0.0
        self.confirmed_lock = None

    def decide(self, obs: Observation, now: float) -> Decision:
        p = self.profile
        def action(kind, payload, reason, priority=50):
            return Action(kind, payload, reason, obs.frame_id, obs.observed_at + p.max_age, priority)
        if not 0 <= now - obs.observed_at <= p.max_age or obs.confidence < p.min_confidence or not obs.focused:
            return Decision('hold', reasons=('stale, uncertain, or unfocused observation',))
        if obs.phase == 'port':
            if obs.daily_xp is None or obs.daily_goal is None or not obs.daily_period:
                return Decision('read_daily_progress', (action('read_daily_progress', {}, 'verify stopping condition'),))
            if obs.daily_xp >= obs.daily_goal:
                return Decision('complete', reasons=('daily experience target observed in port',))
            if obs.ship != p.ship or obs.mode != p.mode:
                return Decision('hold', reasons=('ship or battle mode mismatch',))
            if not p.calibrated:
                return Decision('calibration_required', reasons=('live navigation and input validation incomplete',))
            return Decision('queue', (action('queue', {}, 'daily experience still needed'),),
                            metrics={'remaining_xp': obs.daily_goal - obs.daily_xp})
        if obs.phase == 'results':
            return Decision('return_port', (action('return_port', {}, 'verify cumulative daily XP before another battle'),))
        if obs.phase in ('queue', 'loading', 'dead'):
            return Decision('wait', reasons=('wait for next observable phase; do not abandon battle',))
        if obs.phase != 'battle' or not obs.own or not obs.battle_id:
            return Decision('hold', reasons=('unknown phase or missing own ship/battle identity',))
        if obs.own.hp <= 0:
            return Decision('wait', reasons=('own ship destroyed',))
        if obs.mode != p.mode or obs.ship != p.ship:
            return Decision('hold', reasons=('unexpected live ship or mode',))
        if obs.battle_id != self.battle_id:
            self.battle_id, self.confirmed_lock, self.lock_since = obs.battle_id, None, now
        if obs.own.secondary_target != self.confirmed_lock:
            self.confirmed_lock, self.lock_since = obs.own.secondary_target, now
        contacts = [v for v in obs.contacts if v.team == 'enemy' and v.visible and
                    v.confidence >= p.min_confidence and 0 <= now - v.observed_at <= p.max_age]
        torpedoes = [v for v in obs.torpedoes if v.confidence >= p.min_confidence and
                     0 <= now - v.observed_at <= p.max_age]
        distance = lambda v: hypot(v.x - obs.own.x, v.y - obs.own.y)
        emergency = lambda v: v.torpedo_capable and v.kind in ('DD', 'CA', 'SS') and distance(v) <= p.small_ship_danger_range
        rank = lambda v: (not emergency(v), {'DD': 0, 'SS': 1, 'CA': 2, 'BB': 3, 'CV': 4}.get(v.kind, 5),
                          v.hp_fraction, distance(v), v.id)
        eligible = [v for v in contacts if v.line_of_sight and v.secondary_arc and distance(v) <= p.secondary_range]
        target = min(eligible, key=rank) if eligible else None
        current = next((v for v in eligible if v.id == self.confirmed_lock), None)
        if current and target and now - self.lock_since < p.lock_dwell and not emergency(target):
            target = current
        actions = []
        metrics = {'visible_enemies': len(contacts), 'secondary_target': target.id if target else None}
        # Consumption is based on confirmed cooldown/charge state, never assumed success.
        ready = lambda name: (c := obs.own.consumables.get(name)) is not None and c.ready and not c.active and c.charges > 0
        hp_ratio = obs.own.hp / obs.own.max_hp
        if ready('damage_control') and (obs.own.flooding or obs.own.fires >= 2 or
                (obs.own.fires and hp_ratio < .2) or (obs.own.steering_disabled and bool(contacts))):
            actions.append(action('consumable', {'name': 'damage_control'}, 'damage or steering emergency', 5))
        if ready('repair') and (obs.own.healable_hp >= .14 * obs.own.max_hp or
                               (hp_ratio < .3 and obs.own.healable_hp > 0)):
            actions.append(action('consumable', {'name': 'repair'}, 'recover observed repairable damage', 10))
        if ready('hydro') and (torpedoes or any(v.torpedo_capable and distance(v)<=8. for v in contacts)):
            actions.append(action('consumable', {'name': 'hydro'}, 'observed torpedo or close torpedo-capable enemy', 6))
        if target and target.id != obs.own.secondary_target and target.marker is not None:
            actions.append(action('secondary_lock', {'target_id': target.id, 'marker': target.marker}, 'priority threat in firing arc', 20))
        main_targets = [v for v in contacts if v.line_of_sight and v.main_aim_verified and
                        v.main_aim_error is not None and v.main_aim_error <= 1.0]
        if obs.own.main_ready and main_targets:
            primary = min(main_targets, key=rank)
            actions.append(action('main_fire', {'target_id': primary.id}, 'freshly verified firing solution', 40))
        if not obs.map or not obs.map.verified:
            return Decision('map_required', tuple(sorted(actions, key=lambda a: a.priority)),
                            ('navigation unavailable until map geometry is verified',), metrics)
        nav_target = target or (min(contacts, key=rank) if contacts else None)
        if nav_target is None and obs.nav_goal is None:
            return Decision('route_required', tuple(sorted(actions, key=lambda a: a.priority)),
                            ('no enemy or verified initial route',), metrics)
        route = plan(obs, contacts, torpedoes, nav_target, p)
        metrics['navigation'] = route
        actions.append(action('navigate', {'heading': route['heading'], 'throttle': route['throttle']},
                              'minimize predicted collision, torpedo and broadside exposure before damage positioning', 15))
        state = 'recover' if route['collision_risk'] + route['torpedo_risk'] + route['broadside_exposure'] > 0 else 'engage'
        return Decision(state, tuple(sorted(actions, key=lambda a: a.priority)), metrics=metrics)
