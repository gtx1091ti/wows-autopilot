"""Search hints from visible minimap squadron tracks. No synthetic ship observations."""
from collections import deque
from math import hypot, isfinite


def finite(x):
    return type(x) in (float, int) and isfinite(x)


# Empirical search assumptions in game seconds. Not a measured ship position.
MAX_AGE = 180
FRESH_SPOT = 45
FIT_SECONDS = 5


def search_hint(rays, width, height):
    """Select a plausible area behind first sightings, with bounded influence per flight."""
    scale = min(width, height)
    now = rays[-1]['at']
    weights = [2 ** ((r['at']-now)/75) for r in rays]
    # With one sighting or parallel courses, distance is weakly constrained.
    # Use a broad depth prior rather than intersecting almost parallel lines.
    def loss(x, n, r):
        dx, dn = r['x']-x, r['n']-n
        depth = dx*r['dx']+dn*r['dn']
        lateral = abs(dx*r['dn']-dn*r['dx'])
        if depth < 0:
            return 4.
        spread = scale*.035 + depth*.16
        return min(4., (lateral/spread)**2 + .15*(depth/(scale*.22)-1)**2)
    def cost(x, n):
        return sum(w*loss(x, n, r) for w, r in zip(weights, rays))
    candidates = []
    for r in rays:
        for i in range(1, 33):
            depth = scale*i/40
            x, n = r['x']-depth*r['dx'], r['n']-depth*r['dn']
            if abs(x) <= width/2-scale*.035 and abs(n) <= height/2-scale*.035:
                candidates.append((cost(x, n), x, n))
    if not candidates:
        return None
    _, x, n = min(candidates)
    agree = [r for r in rays if loss(x, n, r) < 1.]
    if not agree or rays[-1] not in agree:
        return None
    spread = max(abs(r['dx']*q['dn']-r['dn']*q['dx']) for r in agree for q in agree)
    return dict(owner=str(rays[-1]['owner']), x=x, n=n, at=now, waves=len(agree),
                radiusKm=scale*(.09 if spread>.35 else .18), source='visible_flight_origins',
                searchOnly=True, firstSightings=agree)


class CarrierSearch:
    def __init__(self):
        self.context = None
        self.clock = -1.
        self.flights = {}
        self.history = {}
        self.hints = {}
        self.last_seen = {}
        self.sunk = set()

    def observe(self, world, frame, catalog):
        now = world.game_clock
        w, h = world.map_width_km, world.map_height_km
        if not all(finite(v) for v in (now,w,h)) or min(w,h)<=0:
            return None
        key = (world.source_session,world.battle_serial,world.map_name,w,h)
        if key != self.context or now < self.clock:
            self.__init__()
            self.context = key
        self.clock = now
        own = next((s for s in world.ships if s.own),None)
        if own is None:
            return None
        carriers = set()
        for row in frame.get('roster_parameters') or ():
            if not isinstance(row,dict) or type(row.get('ui_id')) is not int or type(row.get('team_id')) is not int:
                continue
            binding = row.get('binding')
            if not isinstance(binding,dict) or type(binding.get('parameter_id')) is not int:
                continue
            fact = catalog.get(str(binding['parameter_id'])) or {}
            if row['team_id'] != own.team_id and fact.get('kind') == 'AirCarrier':
                carriers.add(row['ui_id'])
        if not carriers:
            return None
        for ship in world.ships:
            ident = ship.entity_id
            if ident not in carriers:
                continue
            if ship.alive is False or ship.hp == 0:
                self.sunk.add(ident)
            elif ship.map_xy is None:
                continue
            self.last_seen[ident] = now
            self.history.pop(ident,None)
            self.hints.pop(ident,None)
        self.flights = {k:v for k,v in self.flights.items() if now-v['last']<=MAX_AGE}
        for ident, rays in self.history.items():
            while rays and now-rays[0]['at']>MAX_AGE:
                rays.popleft()
                self.hints[ident] = search_hint(rays,w,h) if rays else None
        packet = frame.get('minimap_aircraft') or {}
        groups = packet.get('groups') if isinstance(packet,dict) and packet.get('state')=='observed' else None
        for row in groups[:64] if isinstance(groups,list) else ():
            if not isinstance(row,dict) or any(type(row.get(k)) is not int for k in ('owner','squadron','kind')):
                continue
            ident = row['owner']
            if ident not in carriers or ident in self.sunk or row['squadron']<0 or row['kind'] not in (1,2,3,4):
                continue
            x,y = row.get('x'),row.get('y')
            if not all(finite(v) and 0<=v<=1 for v in (x,y)):
                continue
            x,n = (x-.5)*w,(.5-y)*h
            group = (ident,row['squadron'])
            if group not in self.flights:
                if len(self.flights)<256:
                    self.flights[group]=dict(at=now,last=now,x=x,n=n,px=x,pn=n,length=0.,done=False)
                continue
            f = self.flights[group]
            if f['done']:
                f['last'] = now
                continue
            if now<=f['last']:
                continue
            delta = now-f['last']
            f['last']=now
            elapsed=now-f['at']
            step=hypot(x-f['px'],n-f['pn'])
            f.update(px=x,pn=n,length=f['length']+step)
            if elapsed>FIT_SECONDS or delta>2 or step>delta*2 or self.last_seen.get(ident,-1)>=f['at']:
                f['done']=True
                continue
            dx,dn=x-f['x'],n-f['n']
            length=hypot(dx,dn)
            if elapsed<1 or length<.25:
                continue
            f['done']=True
            if length<.9*f['length']:
                continue
            rays=self.history.setdefault(ident,deque(maxlen=6))
            rays.append(dict(owner=ident,at=f['at'],x=f['x'],n=f['n'],dx=dx/length,dn=dn/length))
            self.hints[ident]=search_hint(rays,w,h)
        available=[hint for ident,hint in self.hints.items() if hint and ident in carriers-self.sunk
                   and now-self.last_seen.get(ident,-1e9)>=FRESH_SPOT and 0<=now-hint['at']<=MAX_AGE]
        return max(available,key=lambda hint:hint['at'],default=None)
