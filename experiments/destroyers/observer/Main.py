# -*- coding: utf-8 -*-
"""Temporary, read-only ModsAPI observer for one armed 1v1 Ocean run at a time."""
import time
API_VERSION = 'API_v1.0'
MOD_NAME = 'StarboardLab'
ROOT = utils.getModDir().replace('\\', '/').rstrip('/')
SESSION = str(utils.timeNowUTC())
CLOCK = getattr(time, 'perf_counter', None) or getattr(time, 'clock', None)
C = constants.UiComponents
RUN = [None]
H = [None]
RIBBONS = []


def write(name, data, mode='w'):
    f = open(ROOT + '/' + name, mode)
    if f is None:
        raise ValueError('mod file unavailable: ' + name + ' ' + mode)
    try:
        f.write(utils.jsonEncode(data) + '\n')
    finally:
        f.close()


def read_plan():
    if not utils.isFile(ROOT + '/plan.json'):
        return None
    f = open(ROOT + '/plan.json', 'r')
    try:
        plan = utils.jsonDecode(f.read(1024))
    finally:
        f.close()
    ident = plan.get('run', '')
    if (not ident or len(ident) > 36 or
            any(ch not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for ch in ident) or
            utils.isFile(ROOT + '/' + ident + '.jsonl')):
        return None
    if plan.get('own') not in (4179507024, 4074649424):
        return None
    return plan


def batch(name):
    return list(dataHub.getEntityCollections(name) or [])[:64]


def single(name):
    rows = batch(name)
    if len(rows) != 1:
        raise ValueError('no single ' + name)
    return rows[0][getattr(C, name)]


def attrs(obj, names):
    result = {}
    for key in names.split():
        try:
            value = getattr(obj, key)
            if value is None or isinstance(value, (int, long, float, str, unicode, bool)):
                result[key] = value
        except Exception:
            pass
    return result


def position(pos):
    return [float(pos.x), float(pos.z)]


def finish(why):
    run = RUN[0]
    RUN[0] = None
    if H[0] is not None:
        try:
            callbacks.cancel(H[0])
        except Exception:
            pass
        H[0] = None
    if run is not None:
        write('status.json', dict(state='stopped', reason=why, run=run['run'],
              frames=run['seq'], inputs=0, session=SESSION, events=RIBBONS,
              first_error=run.get('first_error'), last_error=run.get('last_error')))


def ribbon(*args, **kwargs):
    if RUN[0] is not None and RUN[0]['verified'] and len(RIBBONS) < 128:
        if args and isinstance(args[0], (int, long)):
            RIBBONS.append([utils.getTimeFromGameStart(), int(args[0])])


def tick(*args):
    run = RUN[0]
    if run is None:
        return
    try:
        wall = CLOCK()
        run['part'] = 'identity'
        if wall - run['start'] > 810 or run['seq'] >= 40000 or utils.isFile(ROOT + '/stop.json'):
            return finish('bounded_end')
        if wall < run['due']:
            return
        run['due'] = wall + .014
        info = attrs(single('battleInfo'), 'mapName battleType scenario isReplayPlaying')
        if not info.get('battleType') or not info.get('mapName'):
            return
        if (info['battleType'] != 'TrainingBattle' or info['mapName'] != 'IDS_SPACES/00_CO_OCEAN'
                or info.get('isReplayPlaying') is not False):
            return finish('outside_ocean_training')
        own = battle.getSelfPlayerShip()
        if own is None:
            return
        uid = own.uiId
        # Only the two consenting players. No account IDs, names or hidden positions.
        ids = {}
        for e in batch('avatar'):
            avatar = e[C.avatar]
            ids[e.id] = [int(avatar.ship.ref[C.ship].id), int(avatar.teamId)]
        if len(ids) > 2:
            return finish('not_duel')
        if len(ids) != 2 or uid not in ids:
            return
        if ids[uid][0] != run['own'] or len(set(p[1] for p in ids.values())) != 2:
            return finish('wrong_ship_or_team')
        opponent = [k for k in ids if k != uid][0]
        if ids[opponent][0] != run['other']:
            return finish('wrong_opponent')
        started = battle.isBattleStarted()
        now = utils.getTimeFromGameStart()
        run['verified'] = True
        if not started:
            run['due'] = wall + .2
        if not own.isAlive():
            return finish('own_sunk')
        own_ui = batch('selfVehicle')
        if len(own_ui) != 1 or own_ui[0].id != uid:
            return
        slot = own_ui[0][C.weaponController].selectedWeapon
        run['part'] = 'map_hud'
        # In the 1v1 build Ship.getHealthData() can be empty and opponents
        # need not expose raw positions, even with a current HUD marker.
        entities = dict((e.id, e) for e in batch('vehicle') if e.id in ids)
        here = entities[uid]
        home = here[C.mapPosition]
        raw = position(own.getPosition())
        poses = {str(uid): dict(pos=raw, yaw=home.yaw, hp=here[C.health].value,
                                  parameter=ids[uid][0])}
        lock = None
        visible = False
        for ship in list(battle.getAllShips() or [])[:4]:
            if ship.uiId == opponent and ship.isAlive():
                visible = True
        if visible and opponent in entities:
            e = entities[opponent]
            v = e[C.vehicle]
            health = e[C.health]
            if v.visibilityFlags and health.isAlive and not v.appearing:
                marker = e[C.mapPosition]
                d = e[C.distance]
                dx = (marker.position.x - home.position.x) * 1200.
                dz = (home.position.y - marker.position.y) * 1200.
                # Measured 36 km Ocean transform. Validate the HUD distance
                # independently every frame. Never continue from a lost mark.
                if (abs((dx*dx + dz*dz)**.5 - d.distanceToShipBW) < 1.5 and
                        abs(.03*d.distanceToShipBW - d.distanceToShip) < .02):
                    poses[str(opponent)] = dict(pos=[(marker.position.x-.5)*1200., (.5-marker.position.y)*1200.], yaw=marker.yaw,
                         hp=health.value, distance=d.distanceToShip, visible=v.visibilityFlags,
                         parameter=ids[opponent][0])
                    lock = e[C.target].flags
        run['part'] = 'mounts'
        guns = {}
        for e in batch('gun'):
            gun = e[C.gun]
            if gun.type == 2:
                guns[e.id] = attrs(gun, 'id index state yaw location status x y type')
        for e in batch('gunTarget'):
            if e.id in guns:
                guns[e.id]['marker'] = attrs(e[C.gunTarget], 'rotated invalid unreachable azimuth offset')
        run['part'] = 'tube_health'
        modules = []
        for m in list(own.getTorpedoesModulesState() or [])[:8]:
            modules.append(dict(pos=position(m.position), hp=m.currentHP, state=m.state))
        torps = []
        run['part'] = 'torpedoes'
        for item in list(battle.getAllTorpedoes() or [])[:48]:
            if item.ownerTeamId != own.teamId:
                continue
            torps.append(dict(shot=item.shotId, pos=position(item.position), ui=item.uiId))
        run['part'] = 'kit'
        if not run['seq'] or wall >= run['slow_due']:
            run['slow_due'] = wall + .25
            panel = {}
            for item in batch('parameter'):
                p = item[C.parameter]
                if p.ownerID == uid and p.id in ('maxSpeed', 'rudderTime'):
                    panel[p.id] = p.currentValue
            run['panel'] = panel
            run['equipment'] = [[attrs(v, 'id iconPath') for v in list(own.getModernizations() or [])[:12] if v is not None],
                                [attrs(v, 'id iconPath') for v in list(own.getSignals() or [])[:18] if v is not None]]
            try:
                def prop(x, key):
                    return x.get(key) if isinstance(x, dict) else getattr(x, key, None)
                active = [prop(s, 'name') for row in list(own.getCommanderSkills() or []) for s in (row or []) if isinstance(row, (list, tuple))
                          if prop(s, 'isLearned') and prop(s, 'name')]
                run['swift'] = any(n in active for n in ('trigger_speed', 'TriggerSpeed'))
                run['torpedo_speed'] = any(n in active for n in ('torpedo_speed', 'TorpedoSpeed'))
                run['torpedo_reload'] = any(n in active for n in ('torpedo_reload', 'TorpedoReload'))
            except Exception:
                run['swift'] = None
            run['abilities'] = [attrs(v, 'icon currentState') for v in list(own.getConsumablesState() or [])[:12]]
        run['part'] = 'encode'
        row = dict(session=SESSION, run=run['run'], seq=run['seq'] + 1, time=now, utc=str(utils.timeNowUTC()),
                   info=info, active=bool(started), self=uid, opponent=opponent, poses=poses,
                   camera=attrs(single('camera'), 'yaw frustumAngle isBinocular isAnimating isTactical observing observedShipId'),
                   slot=slot, ammo=battle.getSelectedAmmoId(2), lock=lock, tubes=list(guns.values()),
                   modules=modules, torps=torps, controls=[attrs(e[C.cruise], 'type state value jammed') for e in batch('cruise')],
                   panel=run['panel'], equipment=run['equipment'], abilities=run['abilities'],
                   swift=run.get('swift'), torpedo_speed=run.get('torpedo_speed'),
                   torpedo_reload=run.get('torpedo_reload'), ribbons=RIBBONS, read_ms=round((CLOCK() - wall) * 1000, 3))
        # In ModsAPI 'a' only works for an existing file. Check again before
        # creating a new one so that a late observation cannot overwrite data.
        path = run['run'] + '.jsonl'
        if run['seq'] == 0 and utils.isFile(ROOT + '/' + path):
            return finish('output_exists')
        write(path, row, 'a' if run['seq'] else 'w')
        run['seq'] += 1
        if run['seq'] == 1 or run['seq'] % 50 == 0:
            write('status.json', dict(session=SESSION, state='observing', seq=run['seq'], inputs=0,
                                      run=run['run'], active=bool(started), info=info, own=run['own']))
        run['errors'] = 0
    except Exception as error:
        run['errors'] += 1
        run['last_error'] = [run.get('part', 'identity'), type(error).__name__, str(error)[:180]]
        if 'first_error' not in run:
            run['first_error'] = run['last_error']
        run['due'] = CLOCK() + .15
        if run['errors'] in (1, 5, 20, 50):
            write('status.json', dict(state='error', detail=str(error)[:184], run=run['run'],
                                      seq=run['seq'], session=SESSION, inputs=0))
        if run['errors'] >= 100:
            finish('too_many_errors')


def begin(*args):
    if RUN[0] is not None:
        finish('changed_session')
    if not CLOCK or utils.isFile(ROOT + '/stop.json'):
        return
    try:
        plan = read_plan()
        if plan is None or not str(utils.getGameVersion()).endswith('13699633'):
            return
        del RIBBONS[:]
        RUN[0] = dict(run=plan['run'], own=plan['own'], other=plan['other'], start=CLOCK(),
                      seq=0, due=0, slow_due=0, errors=0, verified=False)
        write('status.json', dict(session=SESSION, state='waiting', run=plan['run'], inputs=0))
        H[0] = callbacks.perTick(tick)
    except Exception as error:
        write('status.json', dict(state='init_error', detail=str(error)[:160], inputs=0))


def end(*args):
    finish('quit')


def onDel():
    finish('unload')
    for event in [begin, end, ribbon]:
        try:
            events.cancel(event)
        except Exception:
            pass


events.onBattleShown(begin)
events.onBattleQuit(end)
events.onGotRibbon(ribbon)
write('status.json', dict(state='loaded', session=SESSION, version=str(utils.getGameVersion()), inputs=0))
