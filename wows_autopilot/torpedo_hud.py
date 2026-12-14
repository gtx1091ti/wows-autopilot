"""Read-only World of Warships launcher and selected-slot observations."""
from functools import lru_cache
import json
from math import cos, degrees, isfinite, sin
from pathlib import Path
from .ship_identity import profile_matches


@lru_cache(maxsize=1)
def gun_state_names():
    path = Path(__file__).resolve().parents[1] / 'assets/ui/13699633/weapon-ui-schema.json'
    schema = json.loads(path.read_bytes())
    return schema['build'], {value: name for name, value in schema['gun_states'].items()}


@lru_cache(maxsize=1)
def schlieffen_torpedo_mounts():
    path = Path(__file__).resolve().parents[1] / 'assets/parameters/13699633/PGSB210_Schlieffen.json'
    if not path.is_file():
        return None, None, {}
    parameters = json.loads(path.read_bytes())
    mounts = {}
    for name, mount in parameters['raw_ship']['A_Torpedoes'].items():
        if not name.startswith('HP_GGT_'):
            continue
        position = tuple(mount['position'])
        mounts[position] = None if position in mounts else {
            'hardpoint': name, 'horizontal_sector_deg': mount['horizSector'],
            'dead_zones_deg': mount['deadZone']}
    return str(parameters['build']), parameters['parameter_id'], mounts


def observed_reload_seconds(tube):
    """Schlieffen 13699633, same-entity progress validated during initial reload."""
    progress = tube.get('reload_progress')
    if (tube.get('state_name') != 'RELOAD' or not tube.get('mount')
            or not isinstance(progress, dict) or progress.get('binding') != 'same_torpedo_ui_entity'
            or progress.get('entity_id') != tube.get('entity_id') or progress.get('gun_id') != tube.get('id')
            or progress.get('state') != 'candidate_observation'):
        return None
    values = progress.get('progress')
    if not isinstance(values, dict):
        return None
    low, value, high = (values.get(key) for key in ('min', 'value', 'max'))
    if not all(type(v) in (int, float) and isfinite(v) for v in (low, value, high)):
        return None
    if low == 0 and high > 0 and low <= value <= high:
        return high - value
    return None


def launcher_position_candidates(frame):
    """Classify observed Schlieffen module centres using the current ship heading."""
    own = frame.get('own_ship') or {}
    centre = own.get('position') or {}
    entities = (frame.get('components') or {}).get('visible_entities') or {}
    marker = (entities.get(str(own.get('uiId'))) or {}).get('mapPosition') or {}
    yaw = marker.get('yaw')
    def numeric(v):
        return type(v) in (int, float) and isfinite(v)
    if not all(numeric(v) for v in (yaw, centre.get('x'), centre.get('z'))):
        return {}
    modules = own.get('torpedo_modules')
    if not isinstance(modules, list) or len(modules) != 4:
        return {}
    positions = {}
    for module in modules:
        position = module.get('position') if isinstance(module, dict) else None
        if not isinstance(position, dict) or not all(numeric(position.get(k)) for k in ('x', 'z')):
            return {}
        x, z = position['x'] - centre['x'], position['z'] - centre['z']
        right, ahead = x*cos(yaw)-z*sin(yaw), x*sin(yaw)+z*cos(yaw)
        quadrant = (right > 0, ahead > 0)
        if min(abs(right), abs(ahead)) < .01 or quadrant in positions:
            return {}
        positions[quadrant] = {'x': position['x'], 'z': position['z']}
    # Each quadrant is checked against an observed four-torpedo launch.
    return {0: positions[False, True], 1: positions[True, True], 2: positions[False, False], 3: positions[True, False]}


def view_range_observation(frame, target_id, launchers):
    """Keep the UI cursor distance and the ship marker distance independently attributable."""
    components = frame.get('components') or {}
    entities = components.get('visible_entities') or {}
    target = entities.get(str(target_id)) or {}
    def single(name):
        rows = (components.get('global') or {}).get(name) or []
        return (rows[0].get('data') or {}) if len(rows) == 1 and isinstance(rows[0], dict) else {}
    def distance(value):
        return value if type(value) in (int,float) and isfinite(value) and value > 0 else None
    camera = single('camera')
    marker = distance((target.get('distance') or {}).get('distanceToShip'))
    raw_cursor = single('aimAssist').get('distance')
    cursor = distance(raw_cursor)
    own = frame.get('own_ship') or {}
    ranges = own.get('weapon_ranges') or {}
    limits = [distance(r.get('current_value')) for r in ranges.get('rows') or []
              if r.get('parameter_id') == 'torpedoMaxDist' and r.get('owner_id') == own.get('uiId')]
    limit = limits[0] if (len(limits) == 1 and ranges.get('collection_complete') is True
                          and ranges.get('session') == frame.get('session')) else None
    cursor_status = 'unknown'
    if raw_cursor == -1:
        cursor_status = 'no_distance'
    elif cursor is not None and limit is not None:
        cursor_status = 'beyond_range' if cursor > limit else 'within_range'
    unreachable = [(v.get('gun_marker') or {}).get('unreachable') for v in launchers]
    return dict(target_id=target_id, target_distance_km=marker, cursor_distance_km=cursor,
                cursor_status=cursor_status, hud_range_km=limit,
                camera_zoom=camera.get('isBinocular'), camera_animating=camera.get('isAnimating'),
                lock_flags=(target.get('target') or {}).get('flags'),
                unreachable_count=sum(v is True for v in unreachable),
                known_count=sum(type(v) is bool for v in unreachable))


def torpedo_ui_snapshot(frame, sequence, range_km):
    components = frame.get('components', {}).get('global', {})
    def entities(name):
        rows = components.get(name)
        return [r for r in rows if isinstance(r, dict) and type(r.get('entity_id')) is int
                and isinstance(r.get('data'), dict)] if isinstance(rows, list) else []

    markers = {}
    for entry in entities('gunTarget'):
        identity = entry['entity_id']
        markers[identity] = None if identity in markers else entry['data']
    build, names = gun_state_names()
    matches_build = str(frame.get('game_version', '')).split(',')[-1] == build
    mount_build, ship_id, mounts = schlieffen_torpedo_mounts()
    own_id = ((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
    mount_binding = matches_build and build == mount_build and profile_matches(own_id, ship_id, build)
    positions = launcher_position_candidates(frame) if mount_binding else {}
    module_health = {}
    for module in (frame.get('own_ship') or {}).get('torpedo_modules') or []:
        if isinstance(module, dict) and isinstance(module.get('position'), dict):
            for index, centre in positions.items():
                if all(module['position'].get(axis) == centre[axis] for axis in ('x','z')):
                    module_health[index] = module.get('currentHP')
    tubes = []
    for entry in entities('gun'):
        row = entry['data']
        if row.get('type') != 2 or row.get('shipDollIconName') != 'torp':
            continue
        identity = entry['entity_id']
        tube = {key: row.get(key) for key in
                ('index', 'id', 'location', 'yaw', 'state', 'status', 'reload_progress')}
        state = row.get('state')
        xy = (row.get('x'), row.get('y'))
        tube['mount'] = mounts.get(xy) if mount_binding and all(type(v) in (float, int) for v in xy) else None
        # Schlieffen 13699633 training captures B and C: each side had two
        # valid HUD markers. Follow-up captures D and E verified the second launchers.
        index = tube['index']
        tube['observed_side'] = ({0: 'port', 2: 'port', 1: 'starboard', 3: 'starboard'}.get(index)
                                 if mount_binding and tube['mount'] and type(index) is int
                                 and tube['id'] == (index << 8) + 2 else None)
        tube['module_centre_native'] = positions.get(index) if tube['observed_side'] else None
        # Game-native east/north bearing: radians are already world-aligned.
        # Validated on the four Schlieffen launchers during stationary launches.
        yaw = tube['yaw']
        tube['module_hp'] = module_health.get(index) if type(index) is int else None
        tube['map_bearing_deg'] = (degrees(yaw) % 360 if tube['observed_side']
                                   and type(yaw) in (int, float) and isfinite(yaw) else None)
        tube['state_name'] = names.get(state) if matches_build and type(state) is int else None
        marker = markers.get(identity)
        tube.update(entity_id=identity, gun_marker=None if marker is None else {
            key: marker.get(key) for key in ('azimuth', 'rotated', 'invalid', 'unreachable', 'offset')})
        tube['reload_remaining_s'] = observed_reload_seconds(tube)
        tubes.append(tube)
    owner = frame.get('own_ship') or {}
    vehicles = entities('selfVehicle')
    selected = None
    controller = None
    if (matches_build and len(vehicles) == 1 and vehicles[0]['entity_id'] == owner.get('uiId')):
        data = vehicles[0]['data']
        controller = data.get('weapon_controller')
        code = controller.get('selectedWeapon') if isinstance(controller, dict) else None
        if type(code) is int:
            selected = {'source': 'weaponController.selectedWeapon', 'code': code, 'name': {0: 'ARTILLERY', 2: 'TORPEDO'}.get(code),
                        'ammo': data.get('selectedAmmo'), 'next_ammo': data.get('selectedNextAmmo')}
    ready = []
    aligned = []
    indices = [tube['index'] for tube in tubes]
    bound = (mount_binding and type(owner.get('uiId')) is int and len(vehicles) == 1
             and vehicles[0]['entity_id'] == owner['uiId'] and owner.get('alive') == 1
             and len(indices) == 4 and all(type(i) is int for i in indices)
             and sorted(indices) == [0, 1, 2, 3]
             and len({tube['entity_id'] for tube in tubes}) == 4
             and all(tube['observed_side'] for tube in tubes))
    for tube in tubes:
        hp = tube.get('module_hp')
        if (bound and tube['state_name'] == 'READY' and type(hp) in (int,float)
                and isfinite(hp) and hp > 0):
            ready.append(tube['index'])
            marker = tube['gun_marker']
            if (selected and selected['name'] == 'TORPEDO' and marker
                    and marker['rotated'] is True and marker['invalid'] is False):
                # User rule 2026-12-12: torpedo launch is a pure 2-D yaw decision. After '3' the cursor
                # sits on the horizon beyond torpedo range so every launcher reads unreachable=True,
                # yet launches normally (training Q). ``unreachable`` is not a launch condition.
                aligned.append(tube['index'])
    return {'source_frame': sequence, 'launchers': tubes, 'range_km': range_km,
            'ready_launchers': ready, 'aligned_ready_launchers': aligned,
            'selected_weapon': selected, 'weapon_controller': controller}


def current_torpedo_options(frame, proposal, now_game):
    """Read-only execution review at the currently observed game frame."""
    strategy = (proposal or {}).get('strategy') or {}
    candidates = strategy.get('torpedoAttackCandidates') or []
    if not candidates:
        return None
    result = {'sequence': frame.get('sequence'), 'options': [], 'release_authorized': False}
    context = str(frame.get('session')) + '/' + str(frame.get('battle_serial'))
    if (proposal.get('battleId') != context or proposal.get('sourceSequence') != frame.get('sequence')
            or not proposal['issuedAt'] <= now_game <= proposal['expiresAt']
            or not 0 <= now_game-frame['game_clock'] <= .75):
        return dict(result, state='await_current_proposal')
    own = frame.get('own_ship') or {}
    if not own.get('alive') or type(own.get('teamId')) is not int:
        return dict(result, state='own_ship_unavailable')
    visible = {str(e['uiId']) for e in frame.get('visible_ships', []) if e.get('alive')
               and type(e.get('uiId')) is int and type(e.get('teamId')) is int
               and e['teamId'] != own['teamId'] and e.get('subtype') == 'Battleship'}
    hud = torpedo_ui_snapshot(frame, frame['sequence'], None)
    for review in strategy.get('torpedoTerrainReview') or []:
        target = review.get('id')
        if target not in candidates or target not in visible or review.get('currentCentreLine') != 'water':
            continue
        entities = (frame.get('components') or {}).get('visible_entities') or {}
        measured = ((entities.get(target) or {}).get('distance') or {}).get('distanceToShip')
        if type(measured) not in (int, float) or not 0 < measured <= 4:
            continue
        for path in review.get('launcherPaths') or []:
            track = path.get('track') or {}
            index = path.get('index')
            spread = path.get('spread') or {}
            clear = spread.get('clearCount')
            if (index not in hud['ready_launchers'] or track.get('waterPath') != 'water'
                    or type(clear) is not int or not 1 <= clear <= 4):
                continue
            tube = next(t for t in hud['launchers'] if t['index'] == index)
            yaw, desired = tube['map_bearing_deg'], track.get('mapBearingDeg')
            if yaw is None or type(desired) not in (float, int) or not isfinite(desired):
                continue
            result['options'].append(dict(target=target, launcher=index, clear_lanes=clear,
                bearing_error_deg=(desired-yaw+180)%360-180,
                hud_aligned=index in hud['aligned_ready_launchers']))
    result['state'] = 'options_observed' if result['options'] else 'no_current_option'
    return result
