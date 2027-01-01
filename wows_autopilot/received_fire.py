"""Own-ship receipt ledger. Diagnostic only, never a source of targeting or helm permissions.

onReceiveShellInfo reports projectile contacts (including zeroes). onReceiveDamagesOnShip
aggregates changes by attacker over a different time grid. They overlap; never add them.
"""
from __future__ import annotations
from .client_data import profile as client_profile

from collections import Counter, defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path

from .enemy_battery import BUILD, profiles

SHELL = 'onReceiveShellInfo'
LOSS = 'onReceiveDamagesOnShip'


def number(v):
    return type(v) in (float, int) and math.isfinite(v)


def positive_id(v):
    return type(v) is int and 0 < v <= 0xffffffff


@lru_cache(maxsize=1)
def index():
    doc = json.loads(client_profile.fleet_asset('impact-index.json').read_bytes())
    if (doc['build'] != BUILD or doc['schema'] != 1 or
            doc['source_sha256'] != profiles()['source_sha256']):
        raise ValueError('incompatible impact data')
    return doc['projectiles']


@lru_cache(maxsize=2048)
def projectile(parameter, ammo):
    kind, variant = index().get(str(ammo), ('unknown', 'unknown'))
    role = None
    if kind == 'Artillery' and parameter:
        ship = profiles()['ships'].get(str(parameter), {})
        possible = {g['role'] for g in ship.get('groups', ())
                    for mount in g['mounts'] if ammo in mount['ammo']}
        if len(possible) == 1:
            role = possible.pop()
    return kind, variant, role


def _contacts(frame, own_id):
    ident = frame.get('components', {}).get('visible_entities') or {}
    for s in frame.get('visible_ships') or ():
        ui = s.get('uiId')
        vehicle = (ident.get(str(ui), {}).get('vehicle') or {})
        attacker = vehicle.get('id')
        if not positive_id(attacker) or attacker == own_id:
            continue
        team = (frame.get('own_ship') or {}).get('teamId')
        other = s.get('teamId')
        if team is None or other is None or not positive_id(ui):
            continue
        binding = s.get('parameter_binding') or {}
        pid = binding.get('parameter_id') if binding.get('ui_id') == ui else None
        yield attacker, (str(ui), pid if positive_id(pid) else None, 'enemy' if other != team else 'ally')


class ReceivedFire:
    """One immutable battle scope. A late journal event keeps its original sequence and time."""
    def __init__(self, capture):
        self.capture = capture
        self.scope = self.own = None
        self.contacts = {}
        self.current = set()
        self.ambiguous = set()
        self.seen = set()
        self.last = self.dropped = self.truncated = self.rejected = 0
        self.shots, self.damage = [], []
        self.pending = []
        self.state = 'waiting'
        self.backfill = 'not_checked'
        self.backfilled = 0

    def _bind(self, frame):
        self.current.clear()
        for vehicle, info in _contacts(frame, self.own):
            old = self.contacts.get(vehicle)
            if vehicle in self.current or (old and (info[::2] != old[::2] or
                    (info[1] and old[1] and info[1] != old[1]))):
                self.ambiguous.add(vehicle)
            elif not old or info[1]:
                self.contacts[vehicle] = info
            self.current.add(vehicle)

    def _attacker(self, vehicle, *, final=False):
        if vehicle == self.own:
            return {'relation': 'self'}
        if not positive_id(vehicle) or vehicle in self.ambiguous:
            return {'relation': 'unknown'}
        if vehicle not in self.contacts:
            return {'relation': 'unknown'}
        ui, parameter, relation = self.contacts[vehicle]
        from .battle_status import ship_names
        return dict(source_id=ui, parameter_id=parameter, relation=relation,
                    source_name=ship_names().get(parameter),
                    binding='battle_review' if final else 'same_frame' if vehicle in self.current else 'earlier_vehicle_binding')

    def _consume(self, frame, e, archive):
        uid = e.get('sequence')
        if (not positive_id(uid) or uid in self.seen or e.get('capture_id') != self.capture or
                (e.get('session'), e.get('battle_serial')) != self.scope):
            return
        self.seen.add(uid)
        name = e.get('event')
        if name not in (SHELL, LOSS):
            return
        args = (e.get('payload') or {}).get('args', ())
        if not args or not positive_id(args[0]) or not number(e.get('game_clock')):
            self.rejected += 1
            return
        if args[0] != self.own:
            return
        info = dict(sequence=uid, clock=e['game_clock'], frame=frame.get('sequence'),
                    victim_vehicle=self.own, recovered=archive)
        if e.get('payload_truncated') is True:
            info['truncated'] = True
        if name == SHELL:
            # Keep the original unnamed result codes. Neither a zero nor a code
            # by itself proves a ricochet, a penetrating hit or a module break.
            if (len(args) < 7 or not all(type(v) is int for v in args[1:6]) or
                    not positive_id(args[2]) or not number(args[6]) or args[6] < 0):
                self.rejected += 1
                return
            source = self._attacker(args[1], final=archive)
            kind, ammo, role = projectile(source.get('parameter_id'), args[2])
            # This callback counter is not the per-vehicle fire_watch.sid.
            record = dict(**info, **source, event='impact', source_vehicle=args[1],
                          projectile_id=args[2], receipt_id=args[4], weapon=kind, ammo=ammo,
                          battery=role, result_raw=[args[3],args[5]], reported_damage=args[6])
            if len(args)>7 and isinstance(args[7],dict):
                point = [args[7].get(k) for k in 'xyz']
                if all(number(x) for x in point):
                    record['point_native_m'] = [round(x*30,3) for x in point]
            self.shots.append(record)
            self.pending.append(record)
        elif len(args)>1 and isinstance(args[1],dict):
            for k,item in enumerate(args[1].get('items') or ()):
                fields = item.get('fields') if isinstance(item,dict) else None
                if not fields or not number(fields.get('damage')) or fields['damage']<0:
                    self.rejected += 1
                    continue
                vehicle = fields.get('vehicleID')
                if type(vehicle) is not int:
                    vehicle = None
                record = dict(**info, **self._attacker(vehicle, final=archive), event='damage', item=k,
                              source_vehicle=vehicle, damage=fields['damage'])
                self.damage.append(record)
                self.pending.append(record)
        else:
            self.rejected += 1

    def observe(self, frame, *, archive=False):
        feed = frame.get('battle_feedback') or {}
        if feed.get('enabled') is not True:
            return
        capture = ((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id')
        if (capture != self.capture or str(frame.get('game_version','')).split(',')[-1].strip() != BUILD):
            return
        scope = frame.get('session'), frame.get('battle_serial')
        if not scope[0] or type(scope[1]) is not int:
            return
        own = ((frame.get('own_ship') or {}).get('status') or {}).get('vehicle_id')
        if self.scope is None and positive_id(own):
            self.scope, self.own = scope, own
        if scope != self.scope or (own is not None and own != self.own):
            return
        self._bind(frame)
        handlers = feed.get('handlers_available') or {}
        self.state = 'observed' if all(handlers.get(k) is True for k in (SHELL, LOSS)) else 'partial'
        for key, name in [('last_sequence','last'), ('dropped','dropped'), ('truncated','truncated')]:
            v = feed.get(key)
            if type(v) is int and v>getattr(self,name):
                setattr(self,name,v)
        for event in feed.get('events') or ():
            self._consume(frame, event, archive)

    def finish(self, path):
        """After releasing input, recover only gaps. No file scan on the live command path."""
        if self.backfill != 'not_checked':
            return
        if not self.scope:
            self.backfill = 'unbound'
            return
        start = len(self.pending)
        try:
            # This file may also contain late receipts not seen on the last live snapshot.
            with Path(path).open('rb') as stream:
                for line in stream:
                    if b'"event"' not in line or not (b'onReceiveShellInfo' in line or b'onReceiveDamagesOnShip' in line):
                        continue
                    row = json.loads(line)
                    self.observe(row, archive=True)
            self.backfill = 'checked'
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self.backfill = type(exc).__name__
        self.backfilled = len(self.pending)-start

    def summary(self):
        groups = defaultdict(list)
        for e in self.shots:
            veh = e['source_vehicle']
            contact = self._attacker(veh,final=True)
            role = projectile(contact.get('parameter_id'),e['projectile_id'])[2]
            groups[veh,e['weapon'],e['ammo'],role].append(e)
        by_source = Counter()
        for e in self.damage:
            by_source[e['source_vehicle']] += e['damage']
        return dict(impacts=[dict(source_vehicle=v,weapon=w,ammo=a,battery=b,
                                  **self._attacker(v,final=True),contacts=len(g),
                                  positive=sum(e['reported_damage']>0 for e in g),
                                  reported_damage=sum(e['reported_damage'] for e in g))
                             for (v,w,a,b),g in groups.items()],
                    losses=[dict(source_vehicle=k,damage=v,**self._attacker(k,final=True)) for k,v in by_source.items()],
                    contacts=len(self.shots),damage_items=len(self.damage),backfill=self.backfill,
                    recovered=self.backfilled,overlapping_reports=True)

    def take(self, final=False):
        rows, self.pending = self.pending,[]
        packet = dict(schema=1,state=self.state,events=rows,missing_sequences=max(0,self.last-len(self.seen)),
                      dropped=self.dropped,truncated=self.truncated,rejected=self.rejected)
        # Live status consumers can miss the single frame that carries
        # the events. Keep this display window separate from the journal.
        if self.shots and not final:
            packet['recent']=[{k:s.get(k) for k in ('sequence','clock','source_id','source_vehicle',
                'weapon','battery','ammo','reported_damage')} for s in self.shots[-8:]]
        if final:
            packet['summary'] = self.summary()
        return packet
