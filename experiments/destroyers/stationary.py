"""Independent ST_Test stationary reference using production telemetry."""
from .training_input import point
from wows_autopilot.runtime_paths import probe_directory
import json


def reference(plan, name):
    q = json.loads((probe_directory() / 'snapshot.json').read_bytes())
    if (name != 'dd-static-' + plan['run'] or q['probe_sampling']['capture_limits']['id'] != name
            or not q['battle_started'] or q['session'] != plan['probe_session']):
        raise ValueError('wrong stationary reference')
    own = q['own_ship']
    uid = own['uiId']
    info = q['components']['global']
    actors = q['components']['visible_entities']
    enemy, = [e['ui_id'] for e in q['roster_parameters'] if e['ui_id'] != uid]
    if len(q['roster_parameters']) != 2:
        raise ValueError('not a duel')
    def component(key):
        x, = info[key]
        return x['data']
    observed = {v['uiId']: v for v in q['visible_ships']}
    p, o = actors[str(uid)], actors[str(enemy)]
    a, b = (v['mapPosition']['position'] for v in [p, o])
    x = (b['x'] - a['x']) * 1200
    z = (a['y'] - b['y']) * 1200
    if (not o['vehicle']['visibilityFlags'] or o['vehicle']['appearing'] or not o['health']['isAlive']
            or abs(.03 * (x*x + z*z)**.5 - o['distance']['distanceToShip']) > .025):
        raise ValueError('not visible and current')
    mx, mz = own['position']['x'], own['position']['z']
    poses = {str(i): dict(pos=[mx + dx, mz + dz], yaw=v['mapPosition']['yaw'],
                          hp=v['health']['value'], parameter=observed[i]['parameter_binding']['parameter_id'])
             for i, v, dx, dz in ((uid, p, 0., 0.), (enemy, o, (b['x'] - .5) * 1200 - mx, (.5 - b['y']) * 1200 - mz))}
    markers = {r['entity_id']:r['data'] for r in info['gunTarget']}
    tubes = [dict(r['data'], marker=markers[r['entity_id']]) for r in info['gun'] if r['data']['type'] == 2]
    kit = own['loadout']
    skills = {s['name'] for k in kit['commander_skills'] for s in k if s and s['isLearned']}
    return dict(session=plan['session'],run=plan['run'],seq=q['sequence'],info=component('battleInfo'),
                utc=q['utc'],time=q['game_clock'],self=uid,opponent=enemy,active=True,poses=poses,
                camera=component('camera'),slot=component('selfVehicle')['weapon_controller']['selectedWeapon'],
                ammo=own['fire_control']['selected_ammo_ids']['torpedoes'],lock=o['target']['flags'],tubes=tubes,
                modules=[dict(pos=[m['position']['x'], m['position']['z']],hp=m['currentHP'],state=m['state'])
                         for m in own['torpedo_modules']],
                torps=[dict(pos=[r['position']['x'],r['position']['z']],shot=r['shotId'])
                       for r in q['visible_torpedoes'] if r.get('ownerTeamId') == own['teamId'] and r.get('position')],
                controls=[v['data'] for v in info['cruise']], panel={k:v['currentValue'] for k,v in own['mobility'].items()},
                equipment=[kit['modernizations'],kit['signals']],abilities=own['consumables'],
                swift='trigger_speed' in skills, torpedo_speed='torpedo_speed' in skills,
                torpedo_reload='torpedo_reload' in skills,
                ribbons=[[v['game_clock'],v['ribbon_id']] for v in q['ribbon_capture']['events']],
                own_batch=q['own_motion_samples']['rows'])


def ingest(session, row):
    """Use only measured past samples. Never interpolate a missing gun or lock."""
    from dataclasses import replace
    import math
    now = row['time']
    heading = math.degrees(row['poses'][str(row['self'])]['yaw'])
    for t, x, z in row['own_batch']:
        if t >= now or (session.own and session.own[-1][0] >= t):
            continue
        session.own.append((t, point([x, z]), heading))
    previous = getattr(session, '_static_origin', None)
    result = session.read(row)
    location = result.target.body.point
    if previous is None:
        session._static_origin = now, location, result.target.heading
    elif ((location - previous[1]).norm() > .003 or
            abs(result.target.heading - previous[2]) > .05):
        raise ValueError('target no longer stationary')
    from .training_input import instantaneous
    return replace(result, settled=(previous is not None and now - previous[0] >= 1. and
                                    instantaneous(session.own) is not None))
