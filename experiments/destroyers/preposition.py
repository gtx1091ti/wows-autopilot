"""Isolate hull-relative tube slew on observed DD tracks. No command output."""
from collections import defaultdict, deque
from dataclasses import replace
from math import isfinite

from .intercept import solve
from .motion import difference


def slew(mount, current, destination, seconds):
    """Given a valid arc, approach a body-fixed angle without taking a rear shortcut."""
    if seconds < 0 or not isfinite(seconds):
        raise ValueError('invalid slew interval')
    if not (mount.can_fire(current) and mount.can_fire(destination)):
        return None
    a, b = mount.sector
    if a == b:
        distance = difference(destination, current)
    else:
        reference = mount.base + a
        distance = (destination - reference) % 360 - (current - reference) % 360
    cap = mount.dps * seconds
    return current + max(-cap, min(cap, distance))


def aim(battery, mount, state, target, delay):
    intercept = solve(battery, mount, state, target, delay)
    return None if not intercept else difference(intercept.angle, state.heading_deg)


class Preposition:
    """Two matched input histories and the same final autonomous correction.

    At the early observation the mount already faces the instantaneous solution.
    Following the old point and pre-rotating towards the projected release pose
    start there. Both receive the *same* updated forecast 0.30 s before release.
    The result measures one mount, not a common camera or a verified launch.
    """
    def __init__(self):
        self.history = defaultdict(lambda: deque(maxlen=20))
        self.results = defaultdict(list)
        self.reasons = defaultdict(int)

    def push(self, key, obs, projection):
        q = self.history[key]
        if q and obs.epoch - q[-1][0].epoch > .45:
            q.clear()
        q.append((obs, projection))

    def compare(self, key, mount, target, grade):
        q = self.history[key]
        obs, projection = q[-1]
        battery, dt = obs.ship.tubes, .30
        if not grade.valid(obs.epoch, dt):
            return
        # Never expose the later own heading, turn command, or steering trace
        # to the early forecast. Rewind only the synthetic event's target.
        immediate = aim(battery, mount, obs.motion, target, 0.)
        final = aim(battery, mount, projection.at(dt), target, dt)
        if immediate is None or final is None:
            return
        rows = []
        for horizon in (.30, .60, 1.):
            previous = min(q, key=lambda r: abs(obs.epoch - r[0].epoch - horizon))
            past, forecast = previous
            lead = obs.epoch - past.epoch
            tag = str(horizon)
            if abs(lead - horizon) > .10:
                self.reasons[tag + '_no_history'] += 1
                continue
            old_target = replace(target, point=target.at(-lead),
                                 velocity=target.velocity.rotated(-target.turn_dps * lead))
            start = aim(battery, mount, past.motion, old_target, 0.)
            projected = aim(battery, mount, forecast.at(lead + dt), old_target, lead + dt)
            if start is None or projected is None:
                self.reasons[tag + '_no_intercept'] += 1
                continue
            # Reference tracks the instantaneous firing line up to now, with
            # an optimistic exact observation at every new sample.
            follow = start
            last = past.epoch
            for seen, _ in q:
                if seen.epoch <= past.epoch:
                    continue
                current = aim(battery, mount, seen.motion, old_target, seen.epoch - past.epoch)
                follow = None if current is None else slew(mount, follow, current, seen.epoch - last)
                if follow is None:
                    break
                last = seen.epoch
            anticipate = slew(mount, start, projected, lead)
            if follow is None or anticipate is None or not mount.can_fire(final):
                self.reasons[tag + '_sector'] += 1
                continue
            tracked = slew(mount, follow, final, dt)
            advanced = slew(mount, anticipate, final, dt)
            if tracked is None or advanced is None:
                self.reasons[tag + '_sector'] += 1
                continue
            rows.append((tag, lead, tracked, advanced))
        point, heading = grade.at(obs.epoch + dt)
        actual = replace(obs.motion, x=point.x, north=point.north, heading_deg=heading)
        target_angle = aim(battery, mount, actual, target, dt)
        if target_angle is None or not mount.can_fire(target_angle):
            return
        exceeds = abs(difference(target_angle, immediate)) > mount.dps * dt
        for tag, lead, tracked, advanced in rows:
            for group in ('all', 'over_rate' if exceeds else 'within_rate'):
                self.results[tag, group].append((lead, abs(difference(tracked, target_angle)),
                                                abs(difference(advanced, target_angle)),
                                                abs(difference(final, target_angle))))

    def summarize(self):
        from .audit import percentiles
        result = {'exclusions': dict(self.reasons), 'seconds': {}}
        for (h, group), values in self.results.items():
            output = result['seconds'].setdefault(h, {})
            lead, follow, ahead, perfect = zip(*values)
            output[group] = dict(n=len(values), lead_s=percentiles(lead),
                follow_deg=percentiles(follow), preposition_deg=percentiles(ahead),
                no_slew_limit_deg=percentiles(perfect),
                improved=sum(int(y < x - 1e-8) for x, y in zip(follow, ahead)),
                worsened=sum(int(y > x + 1e-8) for x, y in zip(follow, ahead)))
        return result
