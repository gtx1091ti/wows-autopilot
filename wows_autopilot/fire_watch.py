"""Isolated read-only consumer of the already bound replay packet stream.

Only the sandbox recorder reads this output. No second file tail, no work on
the JS request path and no waiting for a trajectory before making an order.
"""
from __future__ import annotations
from .client_data import profile as client_profile

from collections import deque
import math
from pathlib import Path
import queue
import threading
import time

from .fire_ledger import Contact, FireLedger
from .shell_contact import measured_hull
from .game_visibility import TerrainColumns
from .enemy_battery import profiles
from .world_state import own_navigation_position

MAX_VIEW_AGE = 1.5


def hull_for(parameter, catalog):
    key = str(parameter)
    entry = profiles()['ships'].get(key)
    fact = catalog.get(key)
    if not entry or not fact or entry['kind']!=fact.get('kind') or not entry.get('hull_m'):
        return None
    return measured_hull(parameter,profiles())


def scope_of(world):
    return world.source_session,world.battle_serial,getattr(world,'own_id',None)


class ObservationSession:
    """Deterministic feed used both offline and by the bounded live queue."""
    def __init__(self,root,catalog):
        self.root = Path(root)
        self.catalog = catalog
        self.identity = None
        self.field = None
        self.ledger = None
        self.last_frame = None

    def clear(self):
        self.ledger = self.identity = None
        self.last_frame = None

    def pause(self, world, state):
        # A temporary clock resync can contain the missing end of an
        # already observed projectile. Keep history only within this epoch.
        if (state!='synchronizing' or not self.identity or self.identity[:3]!=scope_of(world)
                or self.last_frame is None or not 0<=world.game_clock-self.last_frame<=2.):
            self.clear()

    def accept(self, world, clock, packets, lag):
        if (not 0 <= lag <= MAX_VIEW_AGE or not math.isfinite(clock) or not 0<=world.age_seconds<=.75
                or not world.native_unit_km or not abs(world.native_unit_km-.03)<1e-6):
            self.clear()
            raise ValueError('unverified time or coordinate scale')
        own, = (s for s in world.ships if s.own and s.alive)
        if (own.entity_id!=world.own_id or not own.replicated_entity_id or not own.native_xz
                or not all(math.isfinite(x) for x in own.native_xz)):
            self.clear()
            raise ValueError('observer identity changed')
        identity = (*scope_of(world),own.replicated_entity_id,own.parameter_id,world.map_name)
        if self.identity != identity:
            self.clear()
            hull = hull_for(own.parameter_id,self.catalog)
            self.field = TerrainColumns(self.root,client_profile.build())
            self.ledger = FireLedger(own.replicated_entity_id,field=self.field,hull=hull)
            self.identity = identity
        self.last_frame = world.game_clock
        try:
            self.field.bind(world)
        except (OSError,ValueError,KeyError,TypeError,ArithmeticError):
            self.field.grid = None
            self.field.reason = 'terrain_unavailable'
        contacts = [Contact(str(s.entity_id),s.replicated_entity_id,s.parameter_id,s.kind,
                            s.team_id!=own.team_id,s.alive)
                    for s in world.ships if s.replicated_entity_id and s.parameter_id
                    and s.team_id is not None and s.kind and (s.map_xy or s.native_xz)]
        tracker = self.ledger
        tracker.bind(contacts,clock)
        tracker.update(packets,clock)
        view = tracker.view(clock)
        # Reference position for display only. Never infer the orientation
        # or map dimensions from a track's direction of travel.
        view.update(schema=1,source_frame=world.sequence,game_clock=world.game_clock,
                    lag_s=round(lag,4),terrain=self.field.reason or 'bound',
                    own_native_m=[round(30*x,4) for x in own.native_xz])
        if own.map_xy and world.map_width_km and world.map_height_km:
            east,north,method = own_navigation_position(world,own,world.map_width_km,world.map_height_km)
            view['own_map']=[east/world.map_width_km,1.-north/world.map_height_km]
            view['projection']=method
        return view,tracker.drain()


class FireWatch:
    """Keep the telemetry consumer bounded. A dropped batch marks a gap."""
    def __init__(self,root,catalog):
        self.session = ObservationSession(root,catalog)
        self.queue = queue.Queue(maxsize=3)
        self.lock = threading.Lock()
        self.pending = deque(maxlen=1024)
        self.latest = None
        self.dropped = self.event_drops = 0
        self.last_submit = 0
        self.epoch = 0
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run,name='sandbox-fire-review',daemon=True)
        self.thread.start()

    def submit(self,world,evidence,delivery):
        if self.stopping.is_set():
            return
        self.last_submit += 1
        good = evidence.get('state')=='observed' and delivery is not None
        if not good:
            self.epoch += 1
        try:
            self.queue.put_nowait((self.last_submit,self.epoch,world,delivery if good else None,
                                    evidence.get('state','unavailable')))
        except queue.Full:
            # Do not let a downstream delay invalidate input ownership or
            # accept a timer on the opposite side of a missing heartbeat.
            self.dropped += 1
            self.epoch += 1

    def _run(self):
        previous = None
        while True:
            try:
                row = self.queue.get(timeout=.1)
            except queue.Empty:
                if self.stopping.is_set():
                    return
                continue
            if row is None:
                return
            number,epoch,world,delivery,state = row
            if previous is not None and number != previous+1:
                self.session.clear()
            previous = number
            stamp = time.perf_counter()
            receipt = []
            try:
                if delivery is None:
                    self.session.pause(world,state)
                    view = dict(state=state)
                else:
                    view,receipt = self.session.accept(world,*delivery)
            except Exception as exc:
                # An observation cannot fail the combat loop. Make failure
                # visible in the same frame's diagnostic record.
                self.session.clear()
                view = dict(state='unavailable',reason=type(exc).__name__)
            view['processing_ms'] = round(1000*(time.perf_counter()-stamp),3)
            scope = scope_of(world)
            with self.lock:
                if self.latest and self.latest[0]!=scope:
                    self.pending.clear()
                self.latest = (scope,epoch,world.sequence,world.game_clock,view)
                self.event_drops += max(0,len(self.pending)+len(receipt)-self.pending.maxlen)
                self.pending.extend(receipt)

    def take(self,world):
        """One-shot delivery of audit events. UI views alone can repeat."""
        if not self.lock.acquire(False):
            return {'state':'pending'}
        try:
            record = self.latest
            if not record or record[0]!=scope_of(world) or record[2]>world.sequence:
                return {'state':'pending'}
            _,epoch,seq,clock,view = record
            events = list(self.pending)
            self.pending.clear()
        finally:
            self.lock.release()
        if epoch!=self.epoch or not 0 <= world.game_clock-clock <= MAX_VIEW_AGE:
            view = dict(state='stale',source_frame=seq)
        return dict(view,events=events,dropped_batches=self.dropped,dropped_events=self.event_drops)

    def close(self):
        if self.stopping.is_set():
            return
        self.stopping.set()
        try:
            self.queue.put_nowait(None)
        except queue.Full:
            pass
        self.thread.join(timeout=.8)
