# -*- coding: utf-8 -*-
"""One-match UI diagnostic only. Not part of the installed solver."""
API_VERSION = 'API_v1.0'
MOD_NAME = 'MarkerReview'


def number(v):
    return type(v) in (int, long, float) and -1000000 < v < 1000000


def flag(v):
    if type(v) in (int, long, bool) and v in (0, 1):
        return bool(v)
    return None


def collection(name):
    try:
        rows = dataHub.getEntityCollections(name)
        if rows is not None and len(rows) <= 256:
            return rows
    except Exception:
        pass
    return None


def component(entity, name):
    try:
        return entity[getattr(constants.UiComponents, name)]
    except Exception:
        return None


def single(name):
    rows = collection(name)
    if rows is not None and len(rows) == 1:
        return component(rows[0], name)
    return None


def prop(obj, key):
    try:
        return getattr(obj, key)
    except Exception:
        return None


def visible_ids():
    # The documented getAllShips() list is limited to currently visible ships.
    ships = battle.getAllShips()
    if ships is None or len(ships) > 64:
        return set()
    return set(s.uiId for s in ships if type(s.uiId) in (int, long) and s.uiId > 0 and s.isAlive())


def inspect_ui(mouse):
    visible = visible_ids()
    stage = single('stage')
    w, h = prop(stage, 'width'), prop(stage, 'height')
    x, y = prop(mouse, 'x'), prop(mouse, 'y')
    result = dict(over_gui=flag(prop(mouse, 'overGUI')), nearest=[])
    if number(w) and number(h):
        result['stage'] = [w, h]
    for name in ('selectedMouseHandler', 'closestMouseHandler', 'lookMouseHandler'):
        rows = collection(name)
        # None means unavailable. [] is a readable collection with no visible match.
        result[name] = None if rows is None else [e.id for e in rows if e.id in visible][:4]
    if not all(number(v) for v in (x, y, w, h)) or not (0 <= x < w and 0 <= y < h):
        result['geometry'] = 'unavailable'
        return result
    positions = collection('screenPosition')
    if positions is None:
        result['geometry'] = 'unavailable'
        return result
    candidates = []
    for entity in positions:
        if entity.id not in visible:
            continue
        screen = component(entity, 'screenPosition')
        if flag(prop(screen, 'behindCamera')) is not False or flag(prop(screen, 'extended')) is not False:
            continue
        point = prop(screen, 'position')
        u, v = prop(point, 'x'), prop(point, 'y')
        if not (number(u) and number(v) and 0 <= u < w and 0 <= v < h):
            continue
        d2 = (x-u)**2 + (y-v)**2
        if d2 <= 160**2:
            candidates.append((d2, entity.id, entity, u, v))
    result['geometry'] = 'observed'
    for _, ident, entity, u, v in sorted(candidates, key=lambda row: row[0])[:3]:
        handler = component(entity, 'mouseHandler')
        size = prop(handler, 'markerSize')
        result['nearest'].append(dict(id=ident, dx=round(x-u, 2), dy=round(y-v, 2),
            radius=size if number(size) and 0 < size <= 512 else None,
            centered=flag(prop(handler, 'isCentered'))))
    return result


class Review(object):
    def __init__(self):
        self.root = utils.getModDir().replace('\\', '/').rstrip('/') + '/'
        self.handle = None
        self.active = False
        self.done = False
        self.rows = []
        self.episode = None
        self.start = None
        self.next_tick = 0.
        self.live_id = None
        self.serial = 0
        self.counters = dict(errors=0, unavailable=0, idle=0, active=0)
        if not utils.isFile(self.root+'enabled') or utils.isFile(self.root+'marker-summary.json'):
            return
        if utils.isFile(self.root+'live-id'):
            source = open(self.root+'live-id', 'r')
            try:
                token = source.read(34).strip()
            finally:
                source.close()
            if len(token) == 32 and all(c in '0123456789abcdef' for c in token):
                self.live_id = token
                self.publish(None, None)
        events.onBattleShown(self.enter)
        events.onBattleQuit(self.finish)
        events.onBattleEnd(self.finish)
        self.save('ready')

    def publish(self, now, ui):
        if self.live_id is None:
            return
        self.serial += 1
        data = utils.jsonEncode(dict(schema=1, run=self.live_id, seq=self.serial,
                                    start=self.episode, t=now, ui=ui))
        if len(data) > 2048:
            return
        handle = open(self.root+'marker-live.json', 'w')
        try:
            handle.write(data)
        finally:
            handle.close()

    def save(self, state):
        payload = dict(state=state, schema=1, read_only=True, counters=self.counters,
                       clock='game_seconds', rows=self.rows)
        data = utils.jsonEncode(payload)
        if len(data) > 512*1024:
            data = utils.jsonEncode(dict(state='overflow', schema=1, counters=self.counters))
        handle = open(self.root+'marker-summary.json', 'w')
        try:
            handle.write(data)
        finally:
            handle.close()

    def enter(self, *args):
        if self.active or self.done:
            return
        self.active = True
        self.handle = callbacks.perTick(self.tick)

    def tick(self, *args):
        if not self.active:
            return
        try:
            now = utils.getTimeFromGameStart()
            if self.start is None:
                self.start = now
            if now < self.start or now-self.start > 1800 or len(self.rows) >= 768:
                self.finish()
                return
            if now < self.next_tick:
                return
            self.next_tick = now + .009
            mouse = single('mouse')
            active = flag(prop(mouse, 'active'))
            if active is None:
                self.counters['unavailable'] += 1
                self.next_tick = now + .5
                return
            if not active:
                self.counters['idle'] += 1
                if self.episode is not None:
                    self.rows.append(dict(t=now, active=False))
                    self.episode = None
                    self.publish(now, None)
                return
            self.counters['active'] += 1
            if self.episode is None:
                self.episode = now
            if now-self.episode <= .36:
                ui = inspect_ui(mouse)
                self.rows.append(dict(t=now, active=True, ui=ui))
                self.publish(now, ui)
        except Exception:
            self.counters['errors'] += 1
            self.next_tick = utils.getTimeFromGameStart() + 1.
            if self.counters['errors'] >= 5:
                self.finish()

    def finish(self, *args):
        if not self.active:
            return
        self.active = False
        self.done = True
        if self.handle is not None:
            callbacks.cancel(self.handle)
            self.handle = None
        self.save('finished')
        self.publish(None, None)


instance = Review()


def onDel(_instance=instance):
    _instance.finish()
