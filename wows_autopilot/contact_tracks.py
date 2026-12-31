"""Continuous observation by entity. No camera, trigger or visibility authority."""
from collections import deque
from math import hypot, isfinite, pi, radians, remainder

from .contact_estimator import ResponseEstimator
from .vessel_motion import HullPrior, KNOT


def _number(v):
    return type(v) in (float, int) and isfinite(v)


def _plausible(previous, t, x, n, limit, slack):
    if previous is None:
        return True
    dt = t-previous[0]
    return dt > 0. and hypot(x-previous[1], n-previous[2]) <= limit*dt+slack


class Contact:
    """The map channel stays alive when the selected projection moves elsewhere."""
    __slots__ = ('identity', 'generation', 'hull', 'limit', 'map', 'sight',
                 'first_seen', 'last_seen', 'visible', 'pending_return',
                 'marker', 'map_position', 'last_projection', 'projection_key',
                 'projection_marker', 'receipts', 'last_rejection', 'first_fix', 'new_heading',
                 'return_prior', 'return_checks', 'last_source_frame', 'previous_sight')

    def __init__(self, identity, generation, hull, limit, time):
        self.identity, self.generation = identity, generation
        self.hull, self.limit = hull, limit
        self.first_seen = time
        self.last_seen = self.last_source_frame = None
        self.visible, self.pending_return = True, False
        self.previous_sight = self.return_prior = self.first_fix = None
        self.return_checks = 0
        self.map = ResponseEstimator(hull, limit, sparse=True)
        self.marker = self.map_position = None
        self.receipts = deque(maxlen=256)
        self._new_sight()

    def _new_sight(self):
        self.sight = self.last_rejection = None
        self.new_heading = False
        self.projection_marker = self.projection_key = self.last_projection = None
        self.receipts.clear()

    def latest(self):
        a = self.sight and self.sight.state
        b = self.map.state
        if a and (not b or a.time >= b.time-.25):
            return a
        return b

    def prediction(self, now, seconds=0.):
        """Diagnostic extrapolation only, marked even when a marker is held."""
        state = self.latest()
        if state is None or not _number(now) or not _number(seconds):
            return None
        elapsed = now-state.time+seconds
        if now < state.time or seconds < 0. or elapsed > 20.:
            return None
        return dict(pose=state.forecast(elapsed), measured_at=state.time,
                    observed=self.visible and not self.pending_return and elapsed == 0.,
                    uncertainty_km=state.error_at(elapsed), weapon_release_authorized=False)

    def hide(self):
        if self.visible:
            self.return_prior = self.latest()
            self.previous_sight = None
            self.visible, self.pending_return = False, True
            self.return_checks = 0
            self.receipts.clear()

    def _reappeared(self, now, x, n, heading):
        """Require two corroborating fixes, never bridge an unsupported gap."""
        state = self.return_prior
        if state and 0. < now-state.time <= 3. and heading is not None:
            dt = now-state.time
            px, pn, h = state.forecast(dt)
            if (hypot(x-px, n-pn) <= .018+2.*state.error_at(dt) and
                    abs(remainder(heading-h, 2*pi)) <= .08+dt*state.turn_error):
                self.return_checks += 1
                if self.return_checks >= 2:
                    self.pending_return = False
                    self.return_prior = None
                return True
        return False

    def observe_marker(self, t, x, n, heading, bearing=None):
        if self.last_seen is not None:
            if t <= self.last_seen:
                return False
            if self.visible and t-self.last_seen > 1.1:
                self.hide()
        self.last_seen = t
        if not self.visible:
            self.visible = True
            self._new_sight()
        marker = (x, n, heading)
        if marker == self.marker:
            # No independent evidence. Do not leave recontact blocked
            # indefinitely on an old stationary icon. Drop the prior and
            # let a new calibration start from scratch.
            return not self.pending_return or bool(self.return_prior and t-self.return_prior.time <= 3.)
        if self.pending_return and not self._reappeared(t, x, n, heading):
            return False
        if not _plausible(self.map_position, t, x, n, self.limit*1.15, .85*self.limit):
            return False
        self.marker = marker
        if heading is not None:
            self.map.heading(t, heading)
        if self.map_position and self.map_position[1:] == (x, n):
            return True
        self.map_position = (t, x, n)
        self.map.position(t, x, n)
        if self.map.fast.count >= 3 and t-self.map.fast.start >= .6:
            state = self.map.solve(sparse=True, bearing=bearing)
            if state is not None and self.first_fix is None:
                self.first_fix = t
        return True

    def observe_projection(self, t, x, n, heading, signature, marker, quality):
        """A fresh marker can coexist with a held range. Polls do not add evidence."""
        self.last_rejection = None
        if not self.visible:
            self.last_rejection = 'visibility_not_verified'
            return None
        last = self.last_projection
        if last and (t <= last[0] or signature == self.projection_key):
            self.last_rejection = 'repeated_projection'
            return None
        if last and t-last[0] > .5:
            self.receipts.clear()
            if t-last[0] > 1.:
                self.previous_sight = self.sight and self.sight.state
                self._new_sight()
                last = None
        if not _plausible(last, t, x, n, self.limit*1.12, .022):
            self.last_rejection = 'projection_discontinuity'
            return None
        if self.previous_sight and t-self.previous_sight.time > 5.:
            self.previous_sight = None
        if self.sight is None:
            self.sight = ResponseEstimator(self.hull, self.limit)
        sight = self.sight
        if sight.state and 0. < t-sight.state.time < .5:
            dt = t-sight.state.time
            pe, pn, _ = sight.state.forecast(dt)
            if hypot(x-pe, n-pn) > max(.016, 5.*sight.state.error_at(dt)):
                self.last_rejection = 'projection_innovation'
                return None
        self.last_projection = (t, x, n)
        self.projection_key = signature
        self.new_heading = marker != self.projection_marker or sight.bow.time is None
        if self.new_heading:
            # The publication occurred between two reads, not at every render tick.
            delay = .5*min(.15, t-last[0]) if last else 0.
            sight.heading(t-delay, heading)
            self.projection_marker = marker
        sight.position(t, x, n, weight=.64+.31*float(quality))
        self.receipts.append((t, x, n))
        while self.receipts and t-self.receipts[0][0] > 2.25:
            self.receipts.popleft()
        if sight.fast.count >= 4 and t-sight.fast.start >= .3:
            state = sight.solve()
            if state and self.first_fix is None:
                self.first_fix = t
            return state
        return None


class ContactTracks:
    """Memory lives with the battle, not a command lease, salvo or weapon slot."""
    def __init__(self):
        self.contacts = {}
        self.serial = 0
        self.frame = self.geometry = None
        self.metric_rank = 0
        self.current = ()

    def current_contact(self, target):
        match = self.contacts.get(target.entity_id)
        if (match and match.visible and match.identity == self.identity(target)
                and match.last_source_frame == self.frame):
            return match
        return None

    @staticmethod
    def identity(ship):
        return (ship.entity_id, getattr(ship, 'replicated_entity_id', None),
                ship.parameter_id, ship.team_id, ship.kind)

    def observe(self, world, frame, models):
        if self.frame == world.sequence:
            return self.current
        if self.frame is not None and world.sequence < self.frame:
            raise ValueError('contact observation sequence regressed')
        self.frame = world.sequence
        w, h, unit = world.map_width_km, world.map_height_km, world.native_unit_km
        clock = world.game_clock
        own = next((s for s in world.ships if s.own and s.alive), None)
        active = []
        if own and all(_number(x) and x > 0. for x in (w,h,unit)):
            proof = getattr(world, 'map_calibration', None) or {}
            origin = proof.get('origin_native_km') or {}
            dx, dn = origin.get('x', 0.), origin.get('z', 0.)
            if not (_number(dx) and _number(dn)):
                dx = dn = 0.
            rank = 1
            if proof.get('state') == 'verified' and proof.get('verified') is True:
                rank = 3
            elif proof.get('method') == 'static_map_current_frame_dimensions':
                rank = 2
            elif proof.get('declaration_context_matches') and proof.get('declaration'):
                w, h = (proof['declaration'][k] for k in ('width_km', 'height_km'))
                rank = 2
            # A new solution for the map scale is not a new ship. Never
            # differentiate positions measured in two different map frames.
            if self.geometry and abs(self.geometry[2]-unit) > 1.e-6:
                self.contacts.clear()
                self.geometry, self.metric_rank = None, 0
            if rank > self.metric_rank:
                if self.geometry and any(abs(a-b) > .001 for a,b in
                        zip(self.geometry, (w,h,unit,dx,dn))):
                    for c in self.contacts.values():
                        c.map = ResponseEstimator(c.hull, c.limit, sparse=True)
                        c.marker = c.map_position = None
                        c.return_prior = None
                self.geometry, self.metric_rank = (w,h,unit,dx,dn), rank
            w, h, unit, dx, dn = self.geometry
            visible = {s.get('uiId') for s in frame.get('visible_ships', ()) if s.get('alive') in (True, 1)}
            for ship in world.ships:
                key = ship.entity_id
                if (ship.own or ship.team_id == own.team_id or not ship.alive or ship.hp == 0):
                    self.contacts.pop(key, None)
                    continue
                xy = ship.map_xy
                if key not in visible or not xy or not all(_number(v) for v in xy):
                    continue
                identity = self.identity(ship)
                contact = self.contacts.get(key)
                x, n = (xy[0]-.5)*w+dx, (.5-xy[1])*h+dn
                heading = radians(ship.heading_degrees) if _number(ship.heading_degrees) else None
                velocity = ship.map_velocity_xy
                bearing = (velocity[0]*w, -velocity[1]*h) if velocity else None
                if not (contact and contact.identity == identity and
                        contact.observe_marker(clock, x, n, heading, bearing)):
                    model = models.get(ship.parameter_id)
                    bound = getattr(model, 'max_speed_knots', None)
                    limit = bound if _number(bound) and 1 <= bound <= 70 else 70.
                    self.serial += 1
                    contact = Contact(identity, self.serial, HullPrior.from_model(model), limit*KNOT, clock)
                    contact.observe_marker(clock, x, n, heading, bearing)
                    self.contacts[key] = contact
                contact.last_source_frame = self.frame
                active.append(key)
        for key, contact in tuple(self.contacts.items()):
            if contact.last_source_frame != self.frame:
                contact.hide()
                if clock-contact.last_seen > 20.:
                    del self.contacts[key]
        self.current = tuple(active)
        return self.current
