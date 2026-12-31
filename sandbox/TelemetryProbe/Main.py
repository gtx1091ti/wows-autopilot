# -*- coding: utf-8 -*-
"""ModsAPI telemetry; optional owned UI projection entities, no gameplay inputs."""
import time
API_VERSION = 'API_v1.0'
MOD_NAME = 'TelemetryProbe'

ROOT = utils.getModDir().replace('\\', '/').rstrip('/')
ALIVE = [True]
LAST_TICK = [-1.0]
HELM_SAMPLING = [None]
SEQUENCE = [0]
PHASE = ['loaded']
ERRORS = []
TRACE_LIMIT = 0
DIAGNOSTICS = [False]
PORT_PROGRESS_ENABLED = [False]
MOTION_PROBE_ENABLED = [False]
MOTION_PROBE_HISTORY = {}
PROJECTION_ENABLED = [False]
FAST_PROJECTION_ENABLED = [False]
MARKER_FEEDBACK = [None]
OWN_MOTION_ENABLED = [False]
OWN_MOTION = {'next':None, 'last':None, 'rows':[], 'ticks':0, 'missed':0, 'errors':0}
PROJECTION_MAP_POSITIONS_ENABLED = [False]
PROJECTION_MAP_COMPONENTS = {}
LAST_PROJECTION_TICK = [-1.0]
PROJECTION_TICKS = [0]
KNIFE_SOURCE = [None]
LAST_PROJECTION_RESULT = [None]
# Recycle at most two sets of six owned IDs across handovers.
PROJECTION_BANKS = ([], [])
ACTIVE_PROJECTION = [None]
NEXT_PROJECTION = [None]
FRAME_COLLECTIONS = {}
FRAME_COLLECTION_ERRORS = {}
FRAME_BINDINGS = {}
FRAME_BINDINGS_READY = [False]
FRAME_SHIP_DATA = {}
CAPTURE_LIMITS = [None]
CAPTURE_STARTED = [None]
CAPTURE_LAST_CLOCK = [None]
CAPTURE_SAMPLES = [0]
CAPTURE_WAIT_STARTED = [None]
JOURNAL_ENABLED = [False]
JOURNAL_INITIALIZED = [False]
JOURNAL_BINDING = [None]
JOURNAL_FILES = {}
JOURNAL_CLOSED = [False]
JOURNAL_CLOSE_REASON = [None]
JOURNAL_FAILURE = [None]
# At most one already published projection can await a *first* write.
# No file handle survives a tick. The sandbox may deny append while a
# reader holds the file, and does not expose IOError on all builds.
JOURNAL_REOPEN = [None]
JOURNAL_STREAMS = dict((name, {'published_count': 0, 'appended_count': 0,
    'first_published_index': None, 'last_published_index': None,
    'first_appended_index': None, 'last_appended_index': None}) for name in ('full', 'projection'))
# This probe targets the Windows client. Its restricted import list excludes
# sys; Python 2 Windows time.clock is QPC-backed, not Unix CPU time.
CAPTURE_CLOCK = (getattr(time, 'monotonic', None) or getattr(time, 'perf_counter', None) or
                 getattr(time, 'clock', None))
SESSION = str(utils.timeNowUTC())
BATTLE_SERIAL = [0]
WAIT_FOR_BATTLE_SHOWN = [False]
RIBBON_EVENTS = []
RIBBON_EVENT_SEQUENCE = [0]
RIBBON_EVENT_REGISTERED = [False]
FEEDBACK_CONFIG = [None]
FEEDBACK_EVENTS = []
FEEDBACK_COUNTS = {'received': 0, 'dropped': 0, 'truncated': 0}
FEEDBACK_HANDLERS = {}
TERMINAL_STARTED = [None]
TERMINAL_LAST_TICK = [None]
TERMINAL_FRAMES = [0]
TERMINAL_REASON = [None]
TERMINAL_FILE = [None]
EVENT_ONLY_STARTED = [None]
DAMAGE_ITEM_SHAPES = {}
# Only these public scalar fields are eligible for value reads; names sampled
# on first encounter must corroborate them. Unknown rows retain discovery data.
DAMAGE_SCALARS = ('damage', 'amount', 'damageAmount', 'damageType', 'type',
                  'attackerId', 'shooterId', 'sourceId', 'vehicleId', 'weaponId',
                  'ammoId', 'damageKind', 'isCritical')
MAPPING_DAMAGE_KEYS = ('damage', 'vehicleID')
GLOBAL_COMPONENTS = {
    'battleInfo': ['mapId', 'mapPath', 'mapName', 'battleType', 'gameMode', 'duration', 'isReplayPlaying'],
    'collisionDanger': ['state'],
    'battleTimer': ['battleTime'],
    'battleState': ['battleState', 'readyToBattle', 'finishReasonId', 'resultId', 'winnerTeamId'],
    'minimap': ['rotationAngleDeg', 'centerPoint', 'displayRadius'],
    'mapInfo': [], 'mapBorder': [],
    'cruise': ['type', 'states', 'state', 'min', 'max', 'value', 'jammed'],
    'selfVehicle': ['selectedWeapon', 'selectedAmmo', 'selectedNextAmmo'],
    'shipATBA': ['enabled'],
    'aimAssist': ['distance', 'collisionTime', 'shootVisibilityDistance'],
    'aimLock': ['cameraDiffYaw', 'lockRelativeShipYaw', 'angleLock', 'sectorLock', 'observeLock'],
    'camera': ['yaw', 'directionLineAngle', 'isBinocular', 'isTactical', 'observedShipId'],
    'weapon': ['type', 'state', 'groupsCount'],
    'gun': ['id', 'index', 'state', 'type', 'yaw', 'status'],
    'gunTarget': ['azimuth', 'offset', 'invalid', 'unreachable', 'rotated'],
    'gunsCount': ['countGuns', 'countAliveGuns', 'countReloadedGuns', 'countActiveGuns'],
    'battleConsumable': [], 'capturePoint': [],
    'stage': ['width', 'height', 'scale', 'widthNotScaled', 'heightNotScaled']
}
ENTITY_COMPONENTS = {
    'avatar': ['id', 'teamId'],
    'vehicle': ['id', 'isObserved', 'appearing', 'visibilityFlags'],
    'mapPosition': ['position', 'yaw'],
    'screenPosition': ['position', 'behindCamera'],
    'distance': ['distanceToShip', 'distanceToShipBW'],
    'target': ['selected', 'atbaPriorityTarget'],
    'health': ['value', 'max', 'isAlive'],
    'worldPosition': []
}
# Event-only between staged battles. The stage must explicitly bind a new ID
# to this process and the last stopped capture before removing pause.json.
EVENT_REARM = [False]
RETURNED_TO_PORT = [False]
DEFAULT_GLOBAL_FIELDS = dict((k, list(v)) for k, v in GLOBAL_COMPONENTS.items())
DEFAULT_ENTITY_FIELDS = dict((k, list(v)) for k, v in ENTITY_COMPONENTS.items())
CONFIG_REVISION = [None]


def checked_probe_open(name, mode, stage):
    # ModsAPI may return None instead of raising when a path/mode is denied.
    # Report the actual open stage before read/write/close masks that failure.
    handle = open(ROOT + '/' + name, mode)
    if handle is None:
        error = Exception('probe open returned None at ' + stage + ': ' + name + ' (mode=' + mode + ')')
        error.probe_open_stage = stage
        raise error
    return handle


def probe_sha256(data):
    # ModsAPI exposes struct, but not hashlib. Only hash the bounded startup source.
    import struct
    constants = (
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2)
    state = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]
    mask = 0xffffffff
    def rotate(x,n):
        return (x >> n) | ((x << (32-n)) & mask)
    size = len(data)
    data += b'\x80' + b'\x00' * ((55-size) % 64) + struct.pack('>Q', size*8)
    for start in range(0,len(data),64):
        words = list(struct.unpack('>16I',data[start:start+64]))
        for i in range(16,64):
            x,y=words[i-15],words[i-2]
            s0=rotate(x,7)^rotate(x,18)^(x>>3)
            s1=rotate(y,17)^rotate(y,19)^(y>>10)
            words.append((words[i-16]+s0+words[i-7]+s1)&mask)
        a,b,c,d,e,f,g,h=state
        for i in range(64):
            t1=h+(rotate(e,6)^rotate(e,11)^rotate(e,25))+((e&f)^((~e)&g))+constants[i]+words[i]
            t2=(rotate(a,2)^rotate(a,13)^rotate(a,22))+((a&b)^(a&c)^(b&c))
            a,b,c,d,e,f,g,h=(t1+t2)&mask,a,b,c,(d+t1)&mask,e,f,g
        state=[(x+y)&mask for x,y in zip(state,(a,b,c,d,e,f,g,h))]
    return ''.join('%08x'%word for word in state)


def startup_source_digest():
    # Retain a single load-time sample; a later on-disk update must not relabel this session.
    try:
        handle = checked_probe_open('Main.py', 'rb', 'load_time_source_digest')
        try:
            data = handle.read(512 * 1024 + 1)
        finally:
            handle.close()
        if not data or len(data) > 512 * 1024:
            return None
        return probe_sha256(data)
    except Exception:
        return None


LOADED_SOURCE_SHA256 = startup_source_digest()


def refresh_field_config():
    # A bounded data-only field allowlist can be extended without client restarts.
    # No code, command strings, filesystem paths or method invocation accepted.
    try:
        handle = checked_probe_open('fields.json', 'r', 'field_config_read')
        try:
            raw = handle.read(32769)
        finally:
            handle.close()
    except Exception as error:
        if getattr(error, 'probe_open_stage', None):
            note('field_config_read', error)
            stop_sampling('field_config_open_failed')
        return
    if len(raw) > 32768:
        stop_sampling('oversized_field_config')
        return
    config = utils.jsonDecode(raw)
    if not isinstance(config, dict):
        stop_sampling('invalid_field_config')
        return
    if 'capture_limits' in config:
        configure_capture(config['capture_limits'])
        if not ALIVE[0]:
            return
    configure_feedback(config)
    if not ALIVE[0]:return
    EVENT_REARM[0] = (config.get('enable_event_rearm') is True and CAPTURE_LIMITS[0] is not None)
    configure_battle_journal(config)
    if not ALIVE[0]:
        return
    revision = config.get('revision')
    if revision == CONFIG_REVISION[0]:
        return
    # Discovery is an explicit offline/preflight choice, not normal sampling.
    # Neither option overrides pause.json or enables/resumes the probe.
    DIAGNOSTICS[0] = config.get('include_diagnostics') is True
    WAIT_FOR_BATTLE_SHOWN[0] = config.get('wait_for_battle_shown') is True
    PORT_PROGRESS_ENABLED[0] = config.get('include_port_progress') is True
    MOTION_PROBE_ENABLED[0] = config.get('inspect_ship_motion') is True
    PROJECTION_ENABLED[0] = config.get('enable_projection_queries') is True
    FAST_PROJECTION_ENABLED[0] = config.get('enable_fast_projection') is True and PROJECTION_ENABLED[0]
    configure_helm_samples(config)
    if (config.get('enable_marker_feedback') is True and FAST_PROJECTION_ENABLED[0]
            and (CAPTURE_LIMITS[0] or {}).get('purpose') == 'asymmetric_battle'):
        MARKER_FEEDBACK[0] = dict(run=CAPTURE_LIMITS[0]['id'], seq=0, start=None, next=0., errors=0)
    else:
        MARKER_FEEDBACK[0] = None
    OWN_MOTION_ENABLED[0] = (config.get('sample_own_positions_60hz') is True and
        (CAPTURE_LIMITS[0] or {}).get('purpose') in ('asymmetric_battle','full_battle_training'))
    map_positions = config.get('include_projection_map_positions') is True and PROJECTION_ENABLED[0]
    if PROJECTION_MAP_POSITIONS_ENABLED[0] and not map_positions:
        clear_projection()
    PROJECTION_MAP_POSITIONS_ENABLED[0] = map_positions
    trace_limit = config.get('trace_limit', 0)
    global TRACE_LIMIT
    TRACE_LIMIT = trace_limit if type(trace_limit) in (int, long) and 0 <= trace_limit <= 240 else 0
    for section, destination in [('global', GLOBAL_COMPONENTS), ('entity', ENTITY_COMPONENTS)]:
        for component_name, names in config.get(section, {}).items():
            if component_name not in destination or not isinstance(names, list):
                continue
            if section == 'global' and component_name == 'collisionDanger':
                destination[component_name] = ['state']
                continue
            destination[component_name] = [name for name in names[:64]
                if isinstance(name, (str, unicode)) and not name.startswith('_') and
                name not in ('source', 'entity', 'getData', 'getProperties')]
    CONFIG_REVISION[0] = revision

METHODS = ['getSelfPlayerShip', 'getAllShips', 'getAllTorpedoes',
           'isBattleStarted', 'getConsumableState', 'getConsumableNumber',
           'getDistanceInMeters', 'getBattleStatistics', 'getSelfPlayerInfo',
           'getPlayerShipInfo', 'isVehicleBurning', 'isVehicleFlooding']
HEALTH_FIELDS = ['health', 'maxHealth', 'regenerationHealth', 'regenPerUsage',
                 'regenNum', 'regenWorkTime', 'regenWorkTimeLeft']
CONSUMABLE_FIELDS = ['icon', 'num', 'currentState', 'endTime']
MODULE_FIELDS = ['type', 'currentHP', 'maxHP', 'state', 'critTimer', 'position']


def note(where, error):
    value = where + ': ' + str(error)[:240]
    if value not in ERRORS:
        ERRORS.append(value)
    if len(ERRORS) > 40:
        del ERRORS[0]


def configure_battle_journal(config):
    requested = config.get('record_battle_journal', False)
    if type(requested) is not bool:
        stop_sampling('invalid_battle_journal_option')
        return
    if requested != JOURNAL_ENABLED[0] and (CAPTURE_STARTED[0] is not None or CAPTURE_WAIT_STARTED[0] is not None):
        stop_sampling('battle_journal_configuration_changed')
        return
    if requested:
        identity = (CAPTURE_LIMITS[0] or {}).get('id')
        alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-'
        if (not isinstance(identity, (str, unicode)) or not 1 <= len(identity) <= 80 or
                any(character not in alphabet for character in identity)):
            stop_sampling('battle_journal_requires_safe_bounded_capture_id')
            return
        names = {'full': 'journal-' + identity + '-full.jsonl',
                 'projection': 'journal-' + identity + '-projection.jsonl',
                 'status': 'journal-' + identity + '-status.json'}
        if not JOURNAL_INITIALIZED[0] and any(utils.isFile(ROOT + '/' + name) for name in names.values()):
            stop_sampling('battle_journal_capture_already_exists')
            return
        JOURNAL_FILES.update(names)
    JOURNAL_ENABLED[0] = requested


def battle_journal_status():
    streams = dict((name, dict(value, file=JOURNAL_FILES.get(name))) for name, value in JOURNAL_STREAMS.items())
    complete = (JOURNAL_ENABLED[0] and JOURNAL_INITIALIZED[0] and JOURNAL_CLOSED[0] and
        JOURNAL_FAILURE[0] is None and streams['full']['published_count'] > 0 and
        streams['full']['published_count'] == CAPTURE_SAMPLES[0] and
        streams['projection']['published_count'] == PROJECTION_TICKS[0] and
        all(v['published_count'] == v['appended_count'] and v['last_published_index'] == v['last_appended_index'] for v in streams.values()))
    return {'schema': 1, 'enabled': JOURNAL_ENABLED[0], 'initialized': JOURNAL_INITIALIZED[0],
        'binding': JOURNAL_BINDING[0], 'status_file': JOURNAL_FILES.get('status'),
        'state': 'failed' if JOURNAL_FAILURE[0] else 'closed' if JOURNAL_CLOSED[0] else 'recording' if JOURNAL_INITIALIZED[0] else 'not_started',
        'close_reason': JOURNAL_CLOSE_REASON[0], 'write_failure': JOURNAL_FAILURE[0],
        'captured_samples': CAPTURE_SAMPLES[0], 'published_projection_ticks': PROJECTION_TICKS[0],
        'streams': streams, 'published_sample_coverage_complete': bool(complete),
        'terminal_feedback':terminal_status() if (FEEDBACK_CONFIG[0] or (False,))[0] else None,
        'whole_battle_coverage_claimed': False,
        'coverage_scope': 'Successfully published full and fast packets inside the original bounded capture; not server frames or pre-capture history.',
        'reuses_original_encoded_payload': True, 'additional_game_queries': False}


def write_journal_status():
    if JOURNAL_INITIALIZED[0]:
        write_probe_json(JOURNAL_FILES['status'], battle_journal_status())


def close_battle_journal(reason):
    if not JOURNAL_INITIALIZED[0] or JOURNAL_CLOSED[0]:
        return
    if JOURNAL_REOPEN[0] is not None:
        JOURNAL_FAILURE[0] = JOURNAL_FAILURE[0] or {'stage': 'projection_append',
            'error': JOURNAL_REOPEN[0][2], 'pending_index': JOURNAL_REOPEN[0][1]}
        JOURNAL_REOPEN[0] = None
    JOURNAL_CLOSED[0] = True
    JOURNAL_CLOSE_REASON[0] = reason
    try:
        write_journal_status()
    except Exception as error:
        JOURNAL_FAILURE[0] = JOURNAL_FAILURE[0] or {'stage': 'status_write', 'error': str(error)[:180]}
        note('battle_journal_status', error)


def fail_battle_journal(stage, error):
    stage = getattr(error, 'probe_open_stage', None) or stage
    JOURNAL_FAILURE[0] = JOURNAL_FAILURE[0] or {'stage': stage, 'error': str(error)[:180]}
    note('battle_journal', error)
    try:
        stop_sampling('battle_journal_write_failed')
    except Exception as stop_error:
        ALIVE[0] = False
        note('battle_journal_stop', stop_error)
    return False


def start_battle_journal():
    if not JOURNAL_ENABLED[0]:
        return True
    stage = 'initialization'
    try:
        if JOURNAL_INITIALIZED[0] or any(utils.isFile(ROOT + '/' + name) for name in JOURNAL_FILES.values()):
            raise ValueError('journal already initialized or capture files already exist')
        JOURNAL_BINDING[0] = {'capture_id': CAPTURE_LIMITS[0]['id'], 'session': SESSION,
            'battle_serial': BATTLE_SERIAL[0], 'initial_capture_limits': dict(CAPTURE_LIMITS[0])}
        # Existing journals are never opened for writing. The same capture cannot resume
        # across a mod/client load, even if capture-used.json later names another
        # capture. No filesystem paths are accepted from fields.json.
        for stream in ('full', 'projection'):
            stage = 'initialize_' + stream + '_create'
            name = JOURNAL_FILES[stream]
            if utils.isFile(ROOT + '/' + name):
                raise ValueError('journal capture file already exists before creation')
            # This sandbox does not create missing paths in append mode. Create
            # once after the existence guards, then use append for every packet.
            handle = checked_probe_open(name, 'w', stage)
            handle.close()
        JOURNAL_INITIALIZED[0] = True
        stage = 'initial_status_write'
        write_journal_status()
        return True
    except Exception as error:
        return fail_battle_journal(stage, error)


def journal_can_publish():
    if not JOURNAL_ENABLED[0]:
        return True
    binding = JOURNAL_BINDING[0] or {}
    if (not JOURNAL_INITIALIZED[0] or JOURNAL_CLOSED[0] or
            (binding.get('capture_id'), binding.get('session'), binding.get('battle_serial')) !=
            ((CAPTURE_LIMITS[0] or {}).get('id'), SESSION, BATTLE_SERIAL[0])):
        return fail_battle_journal('binding', 'journal capture/session/battle changed')
    if JOURNAL_REOPEN[0] is not None:
        # Do not sleep on the render thread. Recover before publishing the
        # next packet, in the same battle, under the original time limits.
        encoded, index, error = JOURNAL_REOPEN[0]
        return append_published('projection', encoded, index, True)
    return True


def publish_encoded_snapshot(name, encoded):
    try:
        handle = checked_probe_open(name, 'w', 'snapshot_publication')
        try:
            written = handle.write(encoded)
            if type(written) in (int, long) and written != len(encoded):
                raise Exception('short snapshot write')
        finally:
            handle.close()
        return True
    except Exception as error:
        if JOURNAL_ENABLED[0]:
            return fail_battle_journal('snapshot_publication', error)
        raise


def journal_published(stream, encoded, index):
    if not JOURNAL_ENABLED[0]:
        return True
    counts = JOURNAL_STREAMS[stream]
    counts['published_count'] += 1
    if counts['first_published_index'] is None: counts['first_published_index'] = index
    counts['last_published_index'] = index
    return append_published(stream, encoded, index, False)


def append_published(stream, encoded, index, reopening):
    counts = JOURNAL_STREAMS[stream]
    # An already published last sample may hit the sample count exactly. This
    # append copies that sample; it is not another sample or a renewed quota.
    if not ALIVE[0] or utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested')
        return False
    try:
        expired = capture_now() - CAPTURE_STARTED[0] >= CAPTURE_LIMITS[0]['wall_seconds']
    except Exception as error:
        return fail_battle_journal('capture_clock_after_publication', error)
    if expired:
        stop_sampling('capture_limit_reached')
        return False
    try:
        try:
            handle = checked_probe_open(JOURNAL_FILES[stream], 'a', stream + '_append')
        except Exception as error:
            # Only a failed OPEN can be retried. A write/close error may
            # mean part or all of the line has already reached the file.
            if (stream == 'projection' and not reopening and JOURNAL_REOPEN[0] is None and
                    (getattr(error, 'probe_open_stage', None) == 'projection_append' or
                     getattr(error, 'winerror', None) in (32, 33))):
                JOURNAL_REOPEN[0] = (encoded, index, str(error)[:180])
                return True
            raise
        if reopening:
            JOURNAL_REOPEN[0] = None
        try:
            line = encoded + '\n'
            written = handle.write(line)
            if type(written) in (int, long) and written != len(line):
                raise Exception('short journal append')
        finally:
            handle.close()
        counts['appended_count'] += 1
        if counts['first_appended_index'] is None: counts['first_appended_index'] = index
        counts['last_appended_index'] = index
        # Full frames checkpoint live counts at the existing half-second rate.
        # Fast packets do not create an extra 20 Hz status-write stream.
        if stream == 'full': write_journal_status()
        return True
    except Exception as error:
        return fail_battle_journal(stream + '_append', error)


def primitive(value):
    if value is None or isinstance(value, (bool, int, float, str, unicode, long)):
        return value
    if isinstance(value, (list, tuple)):
        return [primitive(item) for item in value[:64]]
    # Vector objects exposed by the API, not arbitrary object traversal.
    try:
        return {'x': float(value.x), 'y': float(value.y), 'z': float(value.z)}
    except:
        try:
            return {'x': float(value.x), 'y': float(value.y)}
        except:
            return {'type': type(value).__name__}


def fields(obj, names):
    result = {}
    if obj is None:
        return result
    for name in names:
        try:
            result[name] = primitive(getattr(obj, name))
        except Exception as error:
            result[name] = {'unavailable': str(error)[:160]}
    return result


def call(obj, name):
    method = getattr(obj, name, None)
    if method is None:
        return None
    try:
        return method()
    except Exception as error:
        note(name, error)
        return None


def loadout_data(value, depth=0):
    # Public data returned for our own ship only; never invoke item methods.
    if depth > 3:
        return None
    if value is None or isinstance(value, (bool, int, float, str, unicode, long)):
        return value
    if isinstance(value, (list, tuple)):
        return [loadout_data(item, depth + 1) for item in value[:64]]
    if isinstance(value, dict):
        return dict((str(key), loadout_data(item, depth + 1)) for key, item in list(value.items())[:64])
    names = [name for name in dir(value) if not name.startswith('_')][:64]
    result = {'public_fields': names} if DIAGNOSTICS[0] else {}
    for name in names:
        item = getattr(value, name)
        if not callable(item):
            result[name] = primitive(item)
    return result


def fire_control_snapshot():
    # Own-ship read-only methods documented by wgmods/Mods-API-Documentation.
    # UI weapon categories 0 (main) and 2 (torpedoes) were observed in the probe.
    result = {'source': 'own public battle fire-control API', 'selected_ammo_ids': {}, 'ammo_parameters': {}}
    for name, weapon_type in [('main', 0), ('torpedoes', 2)]:
        try:
            identity = battle.getSelectedAmmoId(weapon_type)
            if not isinstance(identity, (int, long)) or identity <= 0:
                raise ValueError('no positive ammunition ID')
            result['selected_ammo_ids'][name] = int(identity)
            result['ammo_parameters'][name] = fields(battle.getAmmoParams(identity),
                ['id', 'ammoType', 'bulletSpeed', 'bulletMass', 'bulletDiametr', 'bulletAirDrag', 'speed', 'maxDist'])
        except Exception as error:
            result['selected_ammo_ids'][name] = None
            result['ammo_parameters'][name] = {'unavailable': str(error)[:180]}
    hoop = call(battle, 'getSelfHoopRanging')
    result['hoop_available'] = hoop is not None
    result['hoop'] = fields(hoop, ['isReady', 'gunPos', 'gunDir', 'hitPos', 'hitDir', 'pitch', 'hoopH', 'hoopV'])
    modifiers = call(battle, 'getAmmoModifiers')
    result['ammo_modifiers'] = fields(modifiers, ['artilleryKruppMultiplier', 'GMPenetrationCoeffHE'])
    # Older builds do not expose this optional scalar. Missing never
    # overrides a verified installed aiming-system modifier.
    try:
        spread = getattr(modifiers, 'GMIdealRadius', None)
    except Exception:
        spread = None
    if type(spread) in (int, float) and .25 <= spread <= 2.:
        result['ammo_modifiers']['GMIdealRadius'] = spread
    result['reload_readiness_verified'] = False
    return result


def minimap_length_snapshot():
    result = {'source': 'ui.getLengthOnMiniMap', 'samples': [], 'output_units_verified': False}
    for length in [50.0, 100.0, 200.0]:
        try:
            value = primitive(ui.getLengthOnMiniMap(length))
        except Exception as error:
            result['unavailable'] = str(error)[:180]
            return result
        result['samples'].append({'world_length_native': length, 'minimap_length': value})
    return result


def own_weapon_ranges_snapshot(own_id, parameter_id):
    """Only read values after the range entity proves its own-ship owner/key."""
    result = {'schema': 1, 'state': 'unavailable', 'capture_id': (CAPTURE_LIMITS[0] or {}).get('id'),
        'session': SESSION, 'battle_serial': BATTLE_SERIAL[0], 'source_frame': SEQUENCE[0],
        'game_version': str(utils.getGameVersion()), 'own_ui_id': own_id, 'own_parameter_id': parameter_id,
        'read_started_game_clock': utils.getTimeFromGameStart(), 'rows': [],
        'source': 'own minimapRange entity parameter.currentValue and circle.radius',
        'source_update_times_available': False, 'collection_complete': False, 'maximum_collection_rows': 512}
    try:
        if type(own_id) not in (int, long) or own_id <= 0:
            raise ValueError('own UI identity required')
        entries = dataHub.getEntityCollections('minimapRange') or []
        if len(entries) > 512:
            raise ValueError('minimapRange collection exceeds bounded own-range scan')
        for entity in entries:
            parameter = entity[constants.UiComponents.parameter]
            owner = getattr(parameter, 'ownerID', None)
            if type(owner) not in (int, long) or owner != own_id:
                continue
            range_component = entity[constants.UiComponents.minimapRange]
            key = getattr(range_component, 'parameterKey', None)
            if key not in ('artilleryMaxDist', 'atbaMaxDist', 'torpedoMaxDist'):
                continue
            # No non-own or non-whitelisted parameter value/circle is accessed.
            result['rows'].append({'ui_entity_id': primitive(entity.id), 'owner_id': owner,
                'parameter_key': primitive(key), 'parameter_id': primitive(getattr(parameter, 'id', None)),
                'current_value': primitive(getattr(parameter, 'currentValue', None)),
                'circle_radius': primitive(getattr(entity[constants.UiComponents.circle], 'radius', None))})
            if len(result['rows']) > 16:
                raise ValueError('too many own weapon range rows')
        result.update(state='observed', collection_complete=True)
    except Exception as error:
        result.update(state='unavailable', reason=str(error)[:180])
    result['read_finished_game_clock'] = utils.getTimeFromGameStart()
    return result


def inspect_motion_interface(obj, public_names=None):
    replicated_fields = ('serverSpeedRaw', 'maxServerSpeedRaw', 'speedSignDir',
                         'engineDir', 'enginePower', 'ruddersAngle', 'isOnForsage')
    if public_names is None:
        public_names = [name for name in dir(obj) if not name.startswith('_') and
            any(word in name.lower() for word in ('speed', 'veloc', 'accel', 'yaw', 'turn', 'rudder', 'direction', 'position', 'heading', 'engine', 'forsage'))][:80]
    names = ('speed', 'velocity', 'acceleration', 'angularVelocity', 'yawRate', 'turnRate', 'heading',
        'getSpeed', 'getCurrentSpeed', 'getVelocity', 'getLinearVelocity', 'getAcceleration',
        'getAngularVelocity', 'getYawRate', 'getTurnRate', 'getRotationSpeed', 'getPosition', 'getYaw', 'getDirection') + replicated_fields
    values = {};missing = object()
    for name in names:
        try:
            value = getattr(obj, name, missing)
            if value is missing:
                values[name] = {'state': 'not_exposed'}
                continue
            getter = callable(value)
            if getter and name in replicated_fields:
                values[name] = {'state': 'unexpected_callable_not_invoked', 'unit_verified': False}
                continue
            if getter:
                value = value()
            values[name] = {'state': 'returned_none' if value is None else 'value_unvalidated',
                            'kind': 'getter' if getter else 'attribute', 'value': primitive(value), 'unit_verified': False}
        except Exception as error:
            values[name] = {'state': 'read_failed', 'error': str(error)[:160]}
    return {'wrapper_type': type(obj).__name__, 'public_motion_member_names': public_names,
            'requested_fields': list(names), 'replicated_schema_candidates': list(replicated_fields),
            'values': values, 'scope': 'this public interface only; absence does not prove absence in every client interface'}


def inspect_ship_motion(ship):
    # Visible/self wrappers only; no private traversal or setter calls.
    now = utils.getTimeFromGameStart()
    if ship.uiId not in MOTION_PROBE_HISTORY and len(MOTION_PROBE_HISTORY) >= 32:
        return {'state': 'ship_inspection_budget_complete'}
    history = MOTION_PROBE_HISTORY.setdefault(ship.uiId, {'samples': 0, 'last_clock': None, 'members': None})
    if history['samples'] >= 12 or (history['last_clock'] is not None and now - history['last_clock'] < 2.):
        return {'state': 'not_due_or_budget_complete', 'samples': history['samples'], 'last_sample_game_clock': history['last_clock']}
    history['samples'] += 1;history['last_clock'] = now
    result = inspect_motion_interface(ship, history['members'])
    history['members'] = result['public_motion_member_names']
    result.update(state='sampled', game_clock=now, sample_number=history['samples'])
    return result


def visible_air_groups(own, roster):
    """Current public minimap markers only. Never read the owner's coordinates."""
    out = {'state': 'unavailable', 'groups': [], 'skipped': 0}
    if not own or type(own.get('teamId')) not in (int, long):
        return out
    try:
        cc = constants.UiComponents
        enemies = set(row['ui_id'] for row in roster if type(row.get('team_id')) in (int, long)
                      and row['team_id'] != own['teamId'] and type(row.get('ui_id')) in (int, long))
        groups = entity_collection('squadron')
    except Exception:
        return out
    out['state'] = 'observed'
    for entity in groups[:64]:
        try:
            if entity[cc.visibility].mapVisible not in (1, True):
                continue
            group = entity[cc.squadron]
            owner = group.owner.ref.id
            if owner not in enemies or group.isFighter not in (0, False):
                continue
            plane = entity[cc.plane]
            if (plane.isConsumable not in (0, False) or plane.isAirSupport not in (0, False)
                    or plane.planeType not in (1, 2, 3, 4)):
                continue
            identity = int(group.id)
            if identity != group.id or identity < 0:
                continue
            point = entity[cc.mapPosition].position
            x, y = float(point.x), float(point.y)
            if not (0 <= x <= 1 and 0 <= y <= 1):
                continue
            out['groups'].append(dict(owner=owner, squadron=identity, marker=entity.id,
                                      kind=int(plane.planeType), x=x, y=y))
        except Exception:
            out['skipped'] += 1
    return out


def own_mobility_parameters(own_id):
    # The native ship parameters panel uses parameter(ownerID, id). Read only
    # own attributes in this half-second pass. Do not touch the fast channels.
    result = {}
    try:
        for entry in entity_collection('parameter'):
            parameter = entry[constants.UiComponents.parameter]
            if parameter.ownerID != own_id:
                continue
            key = parameter.id
            if key not in ('maxSpeed', 'rudderTime', 'artilleryReloadTime',
                            'atbaReloadTime', 'atbaMaxDist', 'artilleryMaxDist',
                            'torpedoReloadTime', 'torpedoMaxDist', 'torpedoSpeed',
                            'torpedoDamage', 'damageAP', 'damageHE','alphaPiercingHE'):
                continue
            if key in result:
                result[key] = {'unavailable': 'duplicate'}
                continue
            result[key] = dict(fields(parameter, ['currentValue', 'baseValue']), owner=own_id, entity=entry.id)
    except Exception as error:
        result['unavailable'] = str(error)[:128]
    return result


def own_installed_modules(own_id, parameter_id):
    # ModuleLayout is optional in the battle scene. Never use a selected
    # tech-tree preview. Only accept numeric identifiers on the bound ship.
    try:
        cc = constants.UiComponents
        rows = [e[cc.moduleLayout] for e in entity_collection('moduleLayout')
                if e[cc.moduleLayout].shipId == parameter_id]
        if len(rows) != 1:
            return None
        units = []
        for entry in rows[0].installedModules:
            if len(units) >= 32:
                return None
            value = entry.get('id') if isinstance(entry, dict) else getattr(entry, 'id', entry)
            if type(value) in (int, long, float) and 0 < value <= 4294967295 and value == int(value):
                units.append(int(value))
        if units:
            return dict(owner=own_id, ship_id=parameter_id, ids=units)
    except Exception:
        pass
    return None


def consumable_state(item):
    result = fields(item, CONSUMABLE_FIELDS)
    # Ship.getConsumablesState uses +Infinity while the UI and GameParams
    # use -1. Keep JSON finite for both the JS director and replay readers.
    amount = result.get('num')
    if isinstance(amount, float) and amount == float('inf'):
        result['num'] = -1
        result['amount_source'] = 'api_positive_infinity'
    return result


def describe_ship(ship, own=False):
    if ship.uiId not in FRAME_SHIP_DATA:
        base = fields(ship, ['uiId', 'teamId', 'isPlayer', 'subtype', 'isBot'])
        base['alive'] = primitive(call(ship, 'isAlive'))
        base['health'] = fields(call(ship, 'getHealthData'), HEALTH_FIELDS)
        base['position'] = primitive(call(ship, 'getPosition'))
        base['parameter_binding'] = ship_parameter_binding(ship.uiId)
        if MOTION_PROBE_ENABLED[0]:
            try:
                base['direct_motion_probe'] = inspect_ship_motion(ship)
            except Exception as error:
                base['direct_motion_probe'] = {'state': 'inspection_failed', 'error': str(error)[:160]}
        FRAME_SHIP_DATA[ship.uiId] = base
    result = dict(FRAME_SHIP_DATA[ship.uiId])
    # Export no player/account names, chat, hidden positions, or opponent skills.
    if own:
        result['fire_control'] = fire_control_snapshot()
        result['weapon_ranges'] = own_weapon_ranges_snapshot(ship.uiId, result['parameter_binding'].get('parameter_id'))
        result['loadout'] = {
            'modernizations': loadout_data(call(ship, 'getModernizations')),
            'signals': loadout_data(call(ship, 'getSignals')),
            'commander_skills': loadout_data(call(ship, 'getCommanderSkills'))}
        if OWN_MOTION_ENABLED[0]:
            result['mobility'] = own_mobility_parameters(ship.uiId)
            modules = own_installed_modules(ship.uiId, result['parameter_binding'].get('parameter_id'))
            if modules:
                result['loadout']['installed_modules'] = modules
        result['consumables'] = [consumable_state(item)
                                 for item in (call(ship, 'getConsumablesState') or [])][:16]
        result['artillery_modules'] = [fields(item, MODULE_FIELDS)
                                      for item in (call(ship, 'getArtilleryModulesState') or [])][:16]
        result['torpedo_modules'] = [fields(item, MODULE_FIELDS)
                                    for item in (call(ship, 'getTorpedoesModulesState') or [])][:16]
        if DIAGNOSTICS[0]:
            try:
                result['public_member_names'] = [name for name in dir(ship) if not name.startswith('_')][:100]
            except Exception as error:
                note('ship_shape', error)
    return result


def entity_collection(name):
    # Cache only inside this snapshot. No visible state survives a new sample.
    if name in FRAME_COLLECTION_ERRORS:
        raise RuntimeError(FRAME_COLLECTION_ERRORS[name])
    if name not in FRAME_COLLECTIONS:
        try:
            FRAME_COLLECTIONS[name] = (dataHub.getEntityCollections(name) or [])[:512]
        except Exception as error:
            FRAME_COLLECTION_ERRORS[name] = str(error)[:180]
            raise
    return FRAME_COLLECTIONS[name]


def ship_parameter_binding(ui_id):
    # Same documented UI entity reference already used by Battle Intel.
    # No names, account statistics or health-based identity guesses.
    try:
        if not FRAME_BINDINGS_READY[0]:
            for entity in entity_collection('avatar')[:64]:
                try:
                    avatar = entity[constants.UiComponents.avatar]
                    linked_ship = avatar.ship.ref[constants.UiComponents.ship]
                    FRAME_BINDINGS[entity.id] = {'source': 'avatar.ship.ref.ship.id', 'parameter_id': int(linked_ship.id),
                                               'avatar_id': int(avatar.id), 'ui_id': entity.id}
                except Exception as error:
                    FRAME_BINDINGS[entity.id] = {'unavailable': str(error)[:180]}
            FRAME_BINDINGS_READY[0] = True
        if ui_id in FRAME_BINDINGS:
            return FRAME_BINDINGS[ui_id]
        return {'unavailable': 'no avatar on visible ship UI entity'}
    except Exception as error:
        return {'unavailable': str(error)[:180]}


def main_gun_progress(entity, gun_type=0):
    """Read only the progress attached to this own main-gun UI entity.

    Missing progress is optional evidence, never a failure of weapon readiness.
    No global Progress collection (which also contains unrelated timers) is read.
    """
    result = {'entity_id': entity.id, 'binding': 'same_main_gun_ui_entity' if gun_type == 0 else 'same_torpedo_ui_entity',
              'units_verified': False, 'live_binding_verified': False}
    try:
        gun = entity[constants.UiComponents.gun]
        if gun_type not in (0, 2) or getattr(gun, 'type', None) != gun_type:
            return dict(result, state='not_main_gun' if gun_type == 0 else 'not_torpedo_tube')
        result['gun_id'] = primitive(gun.id)
        result['progress'] = fields(entity[constants.UiComponents.progress], ['min', 'max', 'value'])
        result['state'] = 'candidate_observation'
    except Exception as error:
        result.update(state='unavailable', reason=str(error)[:160])
    return result


def visible_torpedo_records(torpedoes, battle_api):
    """Attribute only when the public API returns the very same player object."""
    if not torpedoes:
        return []
    own_player = call(battle_api, 'getSelfPlayer')
    owners = {}
    rows = []
    for torpedo in torpedoes[:128]:
        row = fields(torpedo, ['uiId', 'ownerId', 'ownerTeamId', 'ownerType', 'shotId', 'type', 'position'])
        owner_id = row.get('ownerId')
        row['own_player_confirmed'] = None
        if own_player is not None and type(owner_id) in (int, long):
            if owner_id not in owners:
                try:
                    owners[owner_id] = battle_api.getTorpedoOwnerById(owner_id) is own_player
                except Exception:
                    owners[owner_id] = False
            if owners[owner_id]:
                row['own_player_confirmed'] = True
        rows.append(row)
    return rows


def own_weapon_controller(entity):
    try:
        controller = entity[constants.UiComponents.weaponController]
        return fields(controller, ['selectedWeapon', 'activeIdWeapon'])
    except Exception as error:
        return {'unavailable': str(error)[:160]}


# Like the native hotkey renderer, follow the slot's current command to its
# primary or secondary key entity. Never export the entire keyboard configuration.
CONSUMABLE_KEY_NAMES = {}


# Shared read-only action schema. Export only the controls used by the solver.
SHIP_COMMANDS = (
    'CRUISE_SPEED_UP', 'CRUISE_SPEED_DOWN', 'CRUISE_ANGLE_LEFT',
    'CRUISE_ANGLE_RIGHT', 'CMD_ART_CAMERA', 'CMD_FIXING_TARGET_POSITION',
    'CMD_ZOOM_IN', 'CMD_ZOOM_OUT', 'CMD_SHOOT',
    'CMD_SHOOT_SALVO', 'CMD_FREE_CURSOR', 'CMD_ALIVE_POINTER_ACTION_CLICK_1',
    'CMD_SWITCH_ATBA_AIRDEFENSE', 'CMD_AMMO_SLOT_1', 'CMD_AMMO_SLOT_2',
    'CMD_AMMO_SLOT_3', 'CMD_AMMO_SLOT_4', 'CMD_ACTIVATE_RAGE_MODE',
    'CMD_TOGGLE_FIRE_MODE', 'CMD_AMMO_SLOT_G', 'CMD_CONSUMABLE_0',
    'CMD_CONSUMABLE_1', 'CMD_CONSUMABLE_2', 'CMD_CONSUMABLE_3',
    'CMD_CONSUMABLE_4', 'CMD_CONSUMABLE_5',
)
BATTLE_KEY_LABELS = (list('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789')
                     + ['F%d' % n for n in range(1, 13)]
                     + ['NUMPAD%d' % n for n in range(10)]
                     + 'LSHIFT RSHIFT LCONTROL RCONTROL SPACE TAB CAPITAL INSERT DELETE HOME END PGUP PGDN UPARROW DOWNARROW LEFTARROW RIGHTARROW MINUS EQUALS COMMA PERIOD SLASH BACKSLASH SEMICOLON APOSTROPHE LBRACKET RBRACKET GRAVE MULTIPLY ADD SUBTRACT DECIMAL DIVIDE LEFTMOUSE RIGHTMOUSE MIDDLEMOUSE MOUSE0 MOUSE1 MOUSE2 MOUSE3 MOUSE4'.split())


def control_labels(api):
    names = {}
    for label in BATTLE_KEY_LABELS:
        code = getattr(api, 'KEY_' + label, None)
        if code is not None and code not in names:
            names[code] = label.lower()
    return names


def consumable_key_names():
    if not CONSUMABLE_KEY_NAMES:
        import Keys
        CONSUMABLE_KEY_NAMES.update(control_labels(Keys))
    return CONSUMABLE_KEY_NAMES


def consumable_command(component):
    view = component.viewData
    return view.get('cmdName') if isinstance(view, dict) else view.cmdName


def bind_consumable_commands(rows):
    # Only a full battle snapshot needs these. Resolve anew so an in-battle
    # rebind, cleared key or an exchanged slot is effective on the next frame.
    if not rows:
        return
    cc = constants.UiComponents
    requested = set()
    for row in rows:
        data = row['data']
        name = data.get('cmd_name')
        data['command_binding'] = {'state': 'command_name_unavailable'}
        if isinstance(name, (str, unicode)) and name:
            requested.add(name)
    if not requested:
        return
    try:
        commands = {}
        for entity in entity_collection('commandMappingCommandName'):
            name = entity[cc.commandMappingCommandName].commandName
            if name in requested:
                commands.setdefault(name, []).append(entity)
        key_by_id = dict((item.id, item) for item in entity_collection('commandMappingKey'))
        labels = consumable_key_names()
    except Exception as error:
        for row in rows:
            row['data']['command_binding'] = {'state': 'key_table_unavailable', 'detail': str(error)[:128]}
        return
    for row in rows:
        data = row['data']
        try:
            group = commands.get(data.get('cmd_name'), [])
            if len(group) != 1:
                data['command_binding'] = {'state': 'command_not_unique', 'matches': len(group)}
                continue
            entity = group[0]
            keys = entity[cc.commandKeyList].list
            result = {'state': 'observed', 'command_id': entity[cc.commandMappingCommand].id, 'keys': []}
            for index, key_entity_id in enumerate(keys):
                if index >= 2:
                    break
                if key_entity_id in key_by_id:
                    key = key_by_id[key_entity_id][cc.commandMappingKey]
                    result['keys'].append(dict(index=index, entity_id=key_entity_id,
                        code=key.keyId, key=labels.get(key.keyId), mods=key.mods, context=key.context))
            data['command_binding'] = result
        except Exception as error:
            data['command_binding'] = {'state': 'command_unavailable', 'detail': str(error)[:128]}


def component_data(entity, name, selected):
    component_id = getattr(constants.UiComponents, name)
    component = entity[component_id]
    result = fields(component, selected)
    if name == 'battleConsumable':
        try:
            result['cmd_name'] = consumable_command(component)
        except Exception as error:
            result['cmd_error'] = str(error)[:128]
    if name == 'selfVehicle':
        result['weapon_controller'] = own_weapon_controller(entity)
    if name == 'gun' and result.get('type') in (0, 2):
        result['reload_progress'] = main_gun_progress(entity, result['type'])
    if (MOTION_PROBE_ENABLED[0] and name in ('vehicle', 'mapPosition', 'worldPosition') and
        FRAME_SHIP_DATA.get(entity.id, {}).get('direct_motion_probe', {}).get('state') == 'sampled'):
        result['motion_interface_check'] = inspect_motion_interface(component)
    if DIAGNOSTICS[0]:
        result['public_fields'] = [key for key in dir(component) if not key.startswith('_')][:160]
    if name == 'capturePoint':
        try:
            result['map_position'] = fields(entity[constants.UiComponents.mapPosition], ['position', 'yaw'])
        except Exception as error:
            result['map_position'] = {'unavailable': str(error)[:160]}
    if name == 'worldPosition':
        for getter in ['getPosition', 'getYaw', 'getPitch']:
            result[getter] = primitive(call(component, getter))
    return result


def own_combat_instruction(own_ship):
    # The native HUD joins rageMode and rageModeState on vehicle.id, not
    # the minimap/UI entity. These are separate from the consumable slots.
    vehicle = (own_ship.get('status') or {}).get('vehicle_id')
    if type(vehicle) not in (int, long) or vehicle <= 0:
        return None
    try:
        cc = constants.UiComponents
        slots = [e for e in entity_collection('rageMode') if e[cc.rageMode].ownerId == vehicle]
        if not slots:
            return None
        if len(slots) != 1:
            return {'error': 'ambiguous own combat instruction'}
        slot = slots[0][cc.rageMode]
        view = slot.slotData
        def item(key):
            return primitive(view.get(key) if isinstance(view, dict) else getattr(view, key, None))
        result = dict(owner_id=vehicle, slot_entity_id=slots[0].id, name=item('name'),
                      auto=item('isAutoUsage'), cmd_name='CMD_ACTIVATE_RAGE_MODE')
        states = [e for e in entity_collection('rageModeState') if e[cc.rageModeState].ownerId == vehicle]
        if len(states) == 1:
            state = states[0]
            result['state_entity_id'] = state.id
            result['meter'] = fields(state[cc.rageModeState],
                                      ['ownerId', 'name', 'state', 'currentProgress', 'minProgress'])
            try:
                result['countdown'] = fields(state[cc.countDown], ['duration', 'endTime'])
            except Exception:
                pass
        else:
            result['meter_error'] = 'expected one own state'
        return result
    except Exception as error:
        return {'error': str(error)[:160]}


def own_weapon_panel():
    """Read the same local HUD slots as ShipWeaponSlots, without any key or aim state."""
    try:
        cc = constants.UiComponents
        slots = entity_collection('weaponSlot')
        if not slots or len(slots) > 16:
            return None
        types, seen = [], set()
        tails = selectors = 0
        for entity in slots:
            slot = entity[cc.weaponSlot]
            if entity.id in seen or type(slot.type) not in (int, long) or slot.tail not in (True, False):
                return None
            seen.add(entity.id)
            types.append(int(slot.type))
            tails += int(slot.tail)
            if slot.type == 2:  # TORPEDO. SlotRenderer inserts the toggle only with multiple choices.
                try:
                    options = entity[cc.slotOptions]
                except (KeyError, IndexError):
                    options = None
                if (options is not None and options.type == 2 and options.showItemsSelector
                        and len(options.items) > 1):
                    selectors += 1
        result = dict(slot_types=types, group_ends=tails, angle_selectors=selectors)
        # Some builds expose the slots but not the auxiliary collections.
        for name, key in [('rageMode', 'rage_count'), ('fireModeSlot', 'fire_count')]:
            try:
                result[key] = len(entity_collection(name))
            except Exception:
                pass
        return result
    except Exception:
        # This observation is optional. Never interrupt a control sample.
        return None


def structured_components(visible_ids, instruction=None, depth_charges=False, fire_mode=None):
    result = {'global': {}, 'visible_entities': {}}
    for name, selected in GLOBAL_COMPONENTS.items():
        try:
            entities = entity_collection(name)
            result['global'][name] = [dict(entity_id=e.id, data=component_data(e, name, selected))
                                      for e in entities[:48]]
        except Exception as error:
            result['global'][name] = {'error': str(error)[:180]}
    # The ship-borne depth charge is an instant weapon command. The G in
    # the command name is not the current binding. Resolve the whole group
    # in one lookup after both collections, regardless of iteration order.
    commands = result['global'].get('battleConsumable')
    if isinstance(commands, list):
        commands = list(commands)
        if instruction and instruction.get('cmd_name'):
            commands.append({'data': instruction})
        if fire_mode is not None:
            commands.append({'data': fire_mode})
        weapons = result['global'].get('weapon')
        if depth_charges and isinstance(weapons, list):
            for row in weapons:
                if row['data'].get('type') == 5:
                    row['data']['cmd_name'] = 'CMD_AMMO_SLOT_G'
                    commands.append(row)
        extra = []
        if (CAPTURE_LIMITS[0] or {}).get('purpose') == 'asymmetric_battle':
            extra = [dict(data=dict(cmd_name=n)) for n in SHIP_COMMANDS]
        bind_consumable_commands(commands + extra)
        if extra:
            # Compact in-battle proof, not the player's entire keyboard
            # configuration. Identity is checked against the port snapshot.
            current = {}
            for row in extra:
                data = row['data']
                proof = data.get('command_binding') or {}
                if proof.get('state') == 'observed':
                    current[data['cmd_name']] = [[k['index'], k['code'], k['key'], k['mods'], k['context']]
                                                 for k in proof['keys']]
            result['battle_controls'] = dict(schema=1, state='observed', commands=current)
    # Only read per-ship state for IDs provided by the visible-ship API or own ship.
    for name, selected in ENTITY_COMPONENTS.items():
        try:
            for entity in entity_collection(name):
                if entity.id not in visible_ids:
                    continue
                key = str(entity.id)
                if key not in result['visible_entities']:
                    result['visible_entities'][key] = {}
                try:
                    result['visible_entities'][key][name] = component_data(entity, name, selected)
                except Exception as error:
                    result['visible_entities'][key][name] = {'error': str(error)[:180]}
        except Exception as error:
            note('collection:' + name, error)
    return result


def component_shapes():
    result = {}
    for name in ['battleState', 'playerAvatar', 'playerShip', 'ship', 'camera', 'stage']:
        try:
            entity = dataHub.getSingleEntity(name)
            if entity is None:
                result[name] = {'present': False}
                continue
            component_id = getattr(constants.UiComponents, name)
            component = entity[component_id]
            result[name] = {'present': True,
                            'public_fields': [key for key in dir(component) if not key.startswith('_')][:160]}
        except Exception as error:
            result[name] = {'error': str(error)[:180]}
    return result


def port_progress_snapshot():
    # Explicit opt-in, read-only account-self and daily-container fields only.
    # Storage and config are on the same entity in the local port UI resource.
    result = {'source': 'own port daily-container UI components', 'live_binding_verified': False}
    try:
        accounts = entity_collection('accountSelf')
        lootboxes = entity_collection('lootboxConfigComponent')
        if len(accounts) != 1 or len(lootboxes) != 1:
            raise ValueError('unique own account and lootbox entities required')
        account = accounts[0];lootbox = lootboxes[0]
        result['account'] = fields(account[constants.UiComponents.accountSimple], ['dbId', 'isSelfPlayer'])
        result['account'].update(fields(account[constants.UiComponents.accountStatus], ['inBattle', 'online']))
        result['account'].update(fields(account[constants.UiComponents.accountRealm], ['realm']))
        result['account_ui_entity_id'] = account.id
        result['lootbox_ui_entity_id'] = lootbox.id
        result['storage'] = fields(lootbox[constants.UiComponents.lootboxStorageComponent],
                                    ['lootExp', 'boughtToday', 'dropAt', 'inStorage'])
        result['config'] = fields(lootbox[constants.UiComponents.lootboxConfigComponent], ['prices', 'maxBought'])
    except Exception as error:
        result['unavailable'] = str(error)[:180]
    return result


def clear_projection_bank(slot):
    # Never clear a foreign UI entity or the other live calibration.
    for identity in PROJECTION_BANKS[slot]:
        for name in ['mapPosition', 'screenPosition', 'worldPosition']:
            try:
                component = getattr(constants.UiComponents, name)
                if ui.hasComponent(identity, component):
                    ui.deleteComponent(identity, component)
            except Exception:
                pass
        PROJECTION_MAP_COMPONENTS.pop(identity, None)


def clear_projection():
    clear_projection_bank(0)
    clear_projection_bank(1)
    ACTIVE_PROJECTION[0] = None
    NEXT_PROJECTION[0] = None
    PROJECTION_MAP_COMPONENTS.clear()


def owns_projection(identity):
    return identity in PROJECTION_BANKS[0] or identity in PROJECTION_BANKS[1]


def make_projection_bank(slot, request):
    import Math
    ids = PROJECTION_BANKS[slot]
    points = request['points']
    try:
        while len(ids) < len(points):
            ids.append(ui.createUiElement())
        for point, element_id in zip(points, ids):
            p = point['position']
            ui.addWorldPositionComponent(element_id, Math.Vector3(p['x'], p['y'], p['z']), 0.)
            ui.addScreenPositionComponent(element_id)
            if PROJECTION_MAP_POSITIONS_ENABLED[0]:
                ensure_owned_map_position(element_id)
    except Exception:
        clear_projection_bank(slot)
        raise
    return {'slot': slot, 'request': request, 'created_at': utils.getTimeFromGameStart(),
            'created_sequence': SEQUENCE[0], 'sampled': False}


def live_predecessor(bank, request, now):
    if bank is None or not bank['sampled']:
        return False
    prior = bank['request']
    return (request.get('handover_from') == prior['request_id'] and
            request.get('target_reference_ui_id') is not None and
            all(prior.get(k) == request.get(k) for k in
                ('session', 'battle_serial', 'capture_id', 'target_reference_ui_id')) and
            0 <= SEQUENCE[0] - prior['source_sequence'] <= 1 and
            prior['source_sequence'] <= request['source_sequence'] and
            prior.get('expires_at_game_clock') is not None and
            request.get('expires_at_game_clock') is not None and
            bank['created_at'] <= now <= prior['expires_at_game_clock'] < request['expires_at_game_clock'])


def waiting_for_bank(bank, fast, now):
    if fast:
        return now - bank['created_at'] < .02
    return SEQUENCE[0] == bank['created_sequence']


def projection_rows(bank, entities, fast):
    rows = []
    for point, element_id in zip(bank['request']['points'], PROJECTION_BANKS[bank['slot']]):
        entity = entities.get(element_id)
        try:
            screen = fields(entity[constants.UiComponents.screenPosition],
                            ['position', 'behindCamera', 'heightOffset', 'useRealPosition', 'extended'])
        except Exception:
            # A newly created UI entity can precede its screen component.
            rows.append({'name': point['name'], 'unavailable': 'projection component absent'})
            continue
        observation = {'name': point['name'], 'world_position_native': point['position'], 'screen': screen}
        if PROJECTION_MAP_POSITIONS_ENABLED[0]:
            observation['ui_entity_id'] = element_id
            observation['map_position'] = owned_map_position(entity, element_id, fast)
        rows.append(observation)
    return rows


def complete_projection(rows):
    for row in rows:
        screen = row.get('screen') or {}
        position = screen.get('position') or {}
        if (screen.get('behindCamera') is not False or screen.get('extended') is True or
                not isinstance(position, dict) or
                any(type(position.get(axis)) not in (int, long, float) or
                    not -float('inf') < position[axis] < float('inf') for axis in ('x', 'y'))):
            return False
    return True


def ensure_owned_map_position(identity):
    """Optional component on an already owned projection ID, never a ship ID."""
    if not owns_projection(identity) or identity in PROJECTION_MAP_COMPONENTS:
        return
    try:
        ui.addMapPositionComponent(identity)
        PROJECTION_MAP_COMPONENTS[identity] = {'added': True, 'created_sequence': SEQUENCE[0],
            'created_game_clock': utils.getTimeFromGameStart()}
    except Exception as error:
        PROJECTION_MAP_COMPONENTS[identity] = {'added': False, 'reason': str(error)[:180]}


def owned_map_position(entity, identity, fast):
    started = utils.getTimeFromGameStart()
    result = {'state': 'unavailable', 'ui_entity_id': identity, 'same_entity_as_screen': True,
        'read_started_game_clock': started, 'source_update_times_available': False,
        'minimap_visual_effect_live_verified': False}
    try:
        attached = PROJECTION_MAP_COMPONENTS.get(identity) or {}
        if not owns_projection(identity) or entity.id != identity:
            raise ValueError('map position does not belong to the owned projection entity')
        if attached.get('added') is not True:
            raise ValueError('map component not added: ' + attached.get('reason', 'unavailable'))
        pending = started - attached['created_game_clock'] < .02 if fast else SEQUENCE[0] <= attached['created_sequence']
        if pending:
            result.update(state='waiting_for_ui_map_position', reason='new owned map component has not crossed its observation boundary')
        else:
            data = fields(entity[constants.UiComponents.mapPosition], ['position', 'yaw'])
            position = data.get('position')
            if (not isinstance(position, dict) or any(type(position.get(axis)) not in (int, long, float) or
                    not -float('inf') < position[axis] < float('inf') for axis in ('x', 'y'))):
                raise ValueError('finite raw map position x/y unavailable')
            result.update(state='observed', position={'x': position['x'], 'y': position['y']}, yaw=data.get('yaw'),
                coordinate_semantics='raw MapPosition.position x/y; no aspect-ratio, width, height or origin assumption')
    except Exception as error:
        result['reason'] = str(error)[:180]
    result['read_finished_game_clock'] = utils.getTimeFromGameStart()
    return result


def projection_target_reference(target_id, screen_entities):
    """Optional same-callback reads; no claim that engine update times match."""
    started = utils.getTimeFromGameStart()
    try:
        visible = dict((ship.uiId, ship) for ship in (call(battle, 'getAllShips') or [])[:64])
        if target_id not in visible or call(visible[target_id], 'isAlive') not in (True, 1):
            return {'state': 'unavailable', 'reason': 'target not currently visible/alive'}
        entity = screen_entities.get(target_id)
        if entity is None:
            return {'state': 'unavailable', 'reason': 'target screen component absent'}
        result = {'state': 'observed', 'target_ui_id': target_id, 'read_started_game_clock': started,
            'screen': fields(entity[constants.UiComponents.screenPosition],
                ['position', 'behindCamera', 'heightOffset', 'useRealPosition', 'extended']),
            'distance': fields(entity[constants.UiComponents.distance],
                ['distanceToShip', 'distanceToShipBW', 'distanceToCamera']),
            'map_position': fields(entity[constants.UiComponents.mapPosition], ['position', 'yaw']),
            'source_update_times_available': False, 'gameplay_inputs': False}
        try:
            result['target'] = fields(entity[constants.UiComponents.target], ['flags', 'atbaPriorityTarget'])
        except Exception as error:
            result['target'] = {'unavailable': str(error)[:180]}
        for name, selected in [('camera', ['yaw', 'frustumAngle', 'isBinocular', 'isAnimating', 'isTactical', 'observing']),
                               ('stage', ['width', 'height', 'scale'])]:
            entries = dataHub.getEntityCollections(name) or []
            if len(entries) != 1:
                raise ValueError('ambiguous reference component: ' + name)
            result[name] = fields(entries[0][getattr(constants.UiComponents, name)], selected)
        own = call(battle, 'getSelfPlayerShip')
        result['own_position_native'] = primitive(call(own, 'getPosition'))
        result['read_finished_game_clock'] = utils.getTimeFromGameStart()
        return result
    except Exception as error:
        return {'state': 'unavailable', 'reason': str(error)[:180]}


def projection_snapshot(fast=False):
    if not utils.isFile(ROOT + '/projection-request.json'):
        clear_projection()
        return {'state': 'idle_no_projection_request'}
    try:
        handle = checked_probe_open('projection-request.json', 'r', 'projection_request_read')
        try:
            raw = handle.read(4097)
        finally:
            handle.close()
        if len(raw) > 4096:
            raise Exception('oversized projection request')
        request = utils.jsonDecode(raw)
        identity = request.get('request_id')
        source_sequence = request.get('source_sequence')
        points = request.get('points')
        expires = request.get('expires_at_game_clock')
        target_reference_id = request.get('target_reference_ui_id')
        if target_reference_id is not None and (type(target_reference_id) not in (int, long) or target_reference_id <= 0):
            raise Exception('invalid target reference identity')
        if expires is not None and (type(expires) not in (int, long, float) or
            not -float('inf') < expires < float('inf') or utils.getTimeFromGameStart() > expires):
            raise Exception('expired projection point deadline')
        if (request.get('session') != SESSION or request.get('battle_serial') != BATTLE_SERIAL[0] or
            CAPTURE_LIMITS[0] is None or request.get('capture_id') != CAPTURE_LIMITS[0]['id'] or
            type(source_sequence) not in (int, long) or not 0 <= SEQUENCE[0] - source_sequence <= 8 or
            not isinstance(identity, (str, unicode)) or not 1 <= len(identity) <= 100 or
            not isinstance(points, list) or not 1 <= len(points) <= 6):
            raise Exception('invalid or expired projection identity')
        names = []
        for point in points:
            name = point.get('name');position = point.get('position')
            if not isinstance(name, (str, unicode)) or not 1 <= len(name) <= 50 or name in names:
                raise Exception('invalid projection point name')
            names.append(name)
            if not isinstance(position, dict) or any(type(position.get(axis)) not in (int, long, float) or
                not -10000 < position[axis] < 10000 for axis in ['x', 'y', 'z']):
                raise Exception('invalid projection point')
        active = ACTIVE_PROJECTION[0]
        staged = NEXT_PROJECTION[0]
        latest = staged or active
        if staged is not None and identity == active['request']['request_id']:
            return {'state': 'unavailable', 'reason': 'superseded projection request'}
        if latest is not None and identity == latest['request']['request_id']:
            if request != latest['request']:
                raise Exception('projection request changed without new identity')
        elif fast and staged is None and live_predecessor(active, request, utils.getTimeFromGameStart()):
            if active['request']['points'] == points:
                # Rebind the identical physical points. No screen/camera
                # value survives a callback, including on a renewal.
                active['request'] = request
            else:
                try:
                    staged = make_projection_bank(1-active['slot'], request)
                    NEXT_PROJECTION[0] = staged
                except Exception:
                    # Retry the candidate next tick, only while the original
                    # read can still be made before its original deadline.
                    if not live_predecessor(active, request, utils.getTimeFromGameStart()):
                        raise
        else:
            clear_projection()
            active = make_projection_bank(0, request)
            ACTIVE_PROJECTION[0] = active
            staged = None

        now = utils.getTimeFromGameStart()
        valid_old = fast and live_predecessor(active, request, now)
        selected = staged or active
        if selected['request']['request_id'] != identity and not valid_old:
            raise Exception('expired projection handover')
        if PROJECTION_MAP_POSITIONS_ENABLED[0]:
            for point, element_id in zip(selected['request']['points'], PROJECTION_BANKS[selected['slot']]):
                ensure_owned_map_position(element_id)
        if staged is not None and valid_old and waiting_for_bank(staged, fast, now):
            selected = active
        waiting = waiting_for_bank(selected, fast, now)
        rows = []
        entities = None
        if not waiting:
            entities = dict((e.id, e) for e in (dataHub.getEntityCollections('screenPosition') or []))
            rows = projection_rows(selected, entities, fast)
            if selected is staged:
                if complete_projection(rows):
                    clear_projection_bank(active['slot'])
                    ACTIVE_PROJECTION[0] = staged
                    NEXT_PROJECTION[0] = None
                elif valid_old:
                    selected = active
                    rows = projection_rows(active, entities, fast)
                else:
                    waiting = True
                    rows = []

        bound = selected['request']
        result = {'request_id': bound['request_id'], 'source_sequence': bound['source_sequence'],
                  'projection_sequence': SEQUENCE[0], 'points': rows, 'owned_ui_only': True,
                  'projection_game_clock': now}
        if PROJECTION_MAP_POSITIONS_ENABLED[0]:
            result['map_projection'] = {'enabled': True, 'source': 'public ui.addMapPositionComponent on owned projection entities',
                'same_entities_as_screen': True, 'additional_global_collection_enumeration': False,
                'may_display_minimap_elements': True, 'minimap_visual_effect_live_verified': False,
                'cleanup_visual_effect_live_verified': False}
        if waiting:
            result['state'] = 'waiting_for_ui_projection'
            return result
        selected['sampled'] = True
        result['state'] = 'projected_observations'
        if bound.get('target_reference_ui_id') is not None:
            result['target_reference'] = projection_target_reference(bound['target_reference_ui_id'], entities)
            result['same_callback_read_finished_game_clock'] = utils.getTimeFromGameStart()
        if (bound.get('expires_at_game_clock') is not None and
                utils.getTimeFromGameStart() > bound['expires_at_game_clock']):
            return {'state': 'unavailable', 'reason': 'projection expired during callback'}
        return result
    except Exception as error:
        clear_projection()
        return {'state': 'unavailable', 'reason': str(error)[:180]}


def fast_own_weapon_snapshot(projection, projection_tick):
    """Fresh local weapon UI, independent of the half-second frame caches.

    Only current visible/alive hostile target flags accompany own weapon state.
    No enemy position, health, loadout, or hidden target component is read here.
    Read timestamps bound this callback's API reads, not engine update epochs.
    """
    if projection.get('state') != 'projected_observations':
        return {'schema': 1, 'state': 'not_requested', 'gameplay_inputs': False}
    started = utils.getTimeFromGameStart()
    result = {'schema': 1, 'state': 'unavailable', 'capture_id': (CAPTURE_LIMITS[0] or {}).get('id'),
        'session': SESSION, 'battle_serial': BATTLE_SERIAL[0], 'source_frame': SEQUENCE[0],
        'projection_tick': projection_tick, 'request_id': projection.get('request_id'),
        'request_source_sequence': projection.get('source_sequence'),
        'game_version': str(utils.getGameVersion()), 'read_started_game_clock': started,
        'source_update_times_available': False, 'target_snapshot_complete': False,
        'gameplay_inputs': False, 'weapon_release_authorized': False,
        'cache_scope': 'fresh_same_callback_reads_no_FRAME_COLLECTIONS'}
    try:
        # Deliberately no entity_collection/component_data/describe_ship calls:
        # those may contain data cached by the last .5-second full snapshot.
        def fresh(name, limit):
            entries = dataHub.getEntityCollections(name)
            if entries is None:
                entries = []
            if len(entries) > limit:
                raise Exception('fast component collection exceeds bound: ' + name)
            return entries
        def row(entity, name, selected):
            data = fields(entity[getattr(constants.UiComponents, name)], selected)
            if name == 'selfVehicle':
                data['weapon_controller'] = own_weapon_controller(entity)
            if name == 'gun' and data.get('type') in (0, 2):
                data['reload_progress'] = main_gun_progress(entity, data['type'])
            return {'entity_id': entity.id, 'data': data}
        own = battle.getSelfPlayerShip()
        own_id = getattr(own, 'uiId', None)
        team = getattr(own, 'teamId', None)
        alive = own.isAlive() if own is not None else None
        if (type(own_id) not in (int, long) or own_id <= 0 or type(team) not in (int, long) or
                type(alive) not in (bool, int, long) or alive not in (True, 1)):
            raise Exception('living own ship binding unavailable')
        self_entities = fresh('selfVehicle', 2)
        if len(self_entities) != 1 or self_entities[0].id != own_id:
            raise Exception('unique current own selfVehicle required')
        own_entity = self_entities[0]
        # The same own UI entity exposes the already-used public ship link.
        avatar = own_entity[constants.UiComponents.avatar]
        parameter = avatar.ship.ref[constants.UiComponents.ship].id
        vehicle = own_entity[constants.UiComponents.vehicle].id
        if type(parameter) not in (int, long) or parameter <= 0 or type(vehicle) not in (int, long) or vehicle <= 0:
            raise Exception('own parameter or vehicle identity unavailable')
        result.update(own_ui_id=own_id, own_parameter_id=parameter)
        global_rows = {'selfVehicle': [row(own_entity, 'selfVehicle',
                                        ['selectedWeapon', 'selectedAmmo', 'selectedNextAmmo'])]}
        for name, selected in [
            ('camera', ['yaw', 'frustumAngle', 'isBinocular', 'isAnimating', 'isTactical', 'observing', 'observedShipId']),
            ('stage', ['width', 'height', 'scale']),
            ('aimAssist', ['distance', 'collisionTime', 'shootVisibilityDistance']),
            ('aimLock', ['cameraDiffYaw', 'lockRelativeShipYaw', 'angleLock', 'sectorLock', 'observeLock'])]:
            entries = fresh(name, 2)
            if len(entries) != 1:
                raise Exception('unique fast own component required: ' + name)
            global_rows[name] = [row(entries[0], name, selected)]
        camera = global_rows['camera'][0]['data']
        if camera.get('observing') is not False or camera.get('observedShipId') != vehicle:
            raise Exception('fast weapon UI is not observing own ship')
        global_rows['gun'] = []
        for entity in fresh('gun', 64):
            component = entity[constants.UiComponents.gun]
            if getattr(component, 'type', None) == 0:
                global_rows['gun'].append(row(entity, 'gun', ['id', 'index', 'state', 'type', 'yaw', 'status']))
        gun_entities = [value['entity_id'] for value in global_rows['gun']]
        if not gun_entities or len(gun_entities) > 16 or len(set(gun_entities)) != len(gun_entities):
            raise Exception('bounded unique own main gun entities required')
        global_rows['gunTarget'] = [row(entity, 'gunTarget', ['azimuth', 'offset', 'invalid', 'unreachable', 'rotated'])
                                   for entity in fresh('gunTarget', 64) if entity.id in gun_entities]
        if sorted(value['entity_id'] for value in global_rows['gunTarget']) != sorted(gun_entities):
            raise Exception('complete same-entity main gun target observations required')
        global_rows['weapon'] = []
        for entity in fresh('weapon', 16):
            if getattr(entity[constants.UiComponents.weapon], 'type', None) == 0:
                global_rows['weapon'].append(row(entity, 'weapon', ['type', 'state', 'canForceReload']))
        if len(global_rows['weapon']) != 1:
            raise Exception('unique own main weapon component required')
        ammo_id = battle.getSelectedAmmoId(0)
        if type(ammo_id) not in (int, long) or ammo_id <= 0:
            raise Exception('current main ammo identity unavailable')
        ammo = fields(battle.getAmmoParams(ammo_id), ['id', 'ammoType', 'bulletSpeed', 'bulletMass', 'bulletDiametr', 'bulletAirDrag'])
        if ammo.get('id') != ammo_id or ammo.get('ammoType') not in ('AP', 'HE', 'CS'):
            raise Exception('current selected main ammo parameters disagree')
        hoop = battle.getSelfHoopRanging()
        result['own_ship'] = {'uiId': own_id, 'teamId': team, 'alive': alive,
            'parameter_binding': {'parameter_id': parameter, 'source': 'fresh own selfVehicle entity avatar.ship.ref.ship.id'},
            'status': {'vehicle_id': vehicle},
            'fire_control': {'source': 'fresh own public battle fire-control API',
                'selected_ammo_ids': {'main': ammo_id}, 'ammo_parameters': {'main': ammo},
                'hoop_available': hoop is not None,
                'hoop': fields(hoop, ['isReady', 'gunPos', 'gunDir', 'hitPos', 'hitDir', 'pitch', 'hoopH', 'hoopV'])}}
        # Fresh flags for all currently visible/alive enemies are needed to
        # check that the requested target is the unique main-lock candidate.
        ships = battle.getAllShips()
        if ships is None or len(ships) > 64:
            raise Exception('bounded current visible ship collection unavailable')
        visible = []
        for ship in ships:
            identity = getattr(ship, 'uiId', None)
            ship_team = getattr(ship, 'teamId', None)
            if identity == own_id or ship_team == team:
                continue
            ship_alive = ship.isAlive()
            if (type(identity) not in (int, long) or identity <= 0 or type(ship_team) not in (int, long) or
                    type(ship_alive) not in (bool, int, long) or ship_alive not in (False, True, 0, 1)):
                raise Exception('visible hostile identity or life state unavailable')
            if ship_alive in (True, 1):
                visible.append({'uiId': identity, 'teamId': ship_team, 'alive': ship_alive})
        visible_ids = [value['uiId'] for value in visible]
        if len(set(visible_ids)) != len(visible_ids):
            raise Exception('duplicate visible hostile identity')
        targets = {}
        for entity in fresh('target', 128):
            if entity.id not in visible_ids:
                continue
            if str(entity.id) in targets:
                raise Exception('duplicate current visible target component')
            data = fields(entity[constants.UiComponents.target], ['flags', 'atbaPriorityTarget'])
            if type(data.get('flags')) not in (int, long) or data['flags'] < 0:
                raise Exception('visible hostile target flags unavailable')
            targets[str(entity.id)] = {'target': data}
        if set(targets) != set(str(identity) for identity in visible_ids):
            raise Exception('incomplete current visible hostile target snapshot')
        result.update(state='observed', visible_ships=visible, visible_hostile_count=len(visible),
            target_snapshot_complete=True, components={'global': global_rows, 'visible_entities': targets})
    except Exception as error:
        result.update(state='unavailable', reason=str(error)[:180], target_snapshot_complete=False)
    result['read_finished_game_clock'] = utils.getTimeFromGameStart()
    result['callback_read_interval_s'] = result['read_finished_game_clock'] - started
    return result


def marker_ui(mouse):
    # Use only this callback's visible, living entities, never the full-frame cache.
    # Return a short reason on rejection, never partial or stale UI data.
    c = constants.UiComponents
    stages = dataHub.getEntityCollections('stage')
    if not stages or len(stages) != 1:return 'stage_missing'
    stage = stages[0][c.stage]
    x, y, w, h = mouse.x, mouse.y, stage.width, stage.height
    if mouse.overGUI not in (0, False):return 'over_gui' if mouse.overGUI in (1, True) else 'gui_unknown'
    if not (0 <= x < w and 0 <= y < h):return 'outside_stage'
    selected = dataHub.getEntityCollections('selectedMouseHandler')
    positions = dataHub.getEntityCollections('screenPosition')
    ships = battle.getAllShips()
    if selected is None:return 'handler_missing'
    if len(selected)>1:return 'handler_ambiguous'
    if not positions or len(positions)>256:return 'positions_unavailable'
    if not ships or len(ships)>64:return 'ships_unavailable'
    visible = set(s.uiId for s in ships if s.isAlive() and type(s.uiId) in (int,long) and s.uiId>0)
    if selected and selected[0].id not in visible:return 'handler_not_visible'
    near = []
    for entity in positions:
        if entity.id not in visible:continue
        screen = entity[c.screenPosition]
        if screen.behindCamera not in (0, False) or screen.extended not in (0, False):continue
        u, v = screen.position.x, screen.position.y
        if not (0<=u<w and 0<=v<h):continue
        dx, dy = x-u, y-v
        if abs(dx)<=6 and abs(dy+25)<=6:
            near.append(dict(id=entity.id,dx=round(dx,2),dy=round(dy,2)))
            if len(near)>3:return 'markers_ambiguous'
    return dict(stage=[w,h],over_gui=False,geometry='observed',nearest=near,
                selectedMouseHandler=[s.id for s in selected])


def marker_tick(now):
    state = MARKER_FEEDBACK[0]
    if (not state or not ALIVE[0] or CAPTURE_STARTED[0] is None or TERMINAL_STARTED[0] is not None
            or state['run'] != (CAPTURE_LIMITS[0] or {}).get('id') or now<state['next']):
        return
    try:
        # One status check per fast projection interval at rest. While the UI
        # cursor is active, observe at most 360 ms and overwrite a single slot.
        state['next'] = now+.05
        rows = dataHub.getEntityCollections('mouse')
        if not rows or len(rows)!=1:return
        mouse = rows[0][constants.UiComponents.mouse]
        if mouse.active not in (0,1,False,True):return
        ui = None
        if mouse.active:
            if state['start'] is None:state['start'] = now
            if now-state['start']>.36:return
            state['next'] = now+.009
            ui = marker_ui(mouse)
        elif state['start'] is None and state['seq']:
            return
        else:
            state['start'] = None
        state['seq'] += 1
        if state['seq']>1024:
            MARKER_FEEDBACK[0] = None
            return
        if capture_expired() or utils.isFile(ROOT+'/pause.json'):return
        write_probe_json('marker-live.json',dict(schema=1,run=state['run'],seq=state['seq'],
                         session=SESSION,battle_serial=BATTLE_SERIAL[0],start=state['start'],t=now,ui=ui))
    except Exception:
        # Optional UI evidence must never stop the main sampler.
        state['errors'] += 1
        state['next'] = now+.5
        if state['errors']>=3:MARKER_FEEDBACK[0] = None


KNIFE_DUTY_IDS = (4179507024, 3445503824, 3435018064)


def knife_source(frame):
    """Keep IDs only until the next full frame, never stale bearings or readiness."""
    own=frame.get('own_ship') or {}
    parameter=(own.get('parameter_binding') or {}).get('parameter_id')
    gunboat = parameter in (4074649424,4179506640,3864933840)
    if ((parameter not in KNIFE_DUTY_IDS and not gunboat) or not frame.get('battle_started')
            or (CAPTURE_LIMITS[0] or {}).get('purpose')!='asymmetric_battle'):
        return None
    components=frame.get('components') or {}
    rows=(components.get('global') or {}).get('battleInfo') or []
    info=rows[0].get('data', {}) if len(rows)==1 else {}
    mode=info.get('battleType')
    coop=mode=='CooperativeBattle' and info.get('battleTypeGameParamsId')==0
    asymmetric=mode=='EventBattle' and info.get('battleTypeGameParamsId')==4266503088
    if info.get('isReplayPlaying') is not False or not (coop or gunboat and asymmetric):
        return None
    ids=[]
    entities=components.get('visible_entities') or {}
    for item in frame.get('visible_ships', ()):
        identity=item.get('uiId')
        if identity==own.get('uiId') or item.get('teamId')==own.get('teamId') or not item.get('alive'):
            continue
        distance=((entities.get(str(identity)) or {}).get('distance') or {}).get('distanceToShip')
        if isinstance(distance,(float,int)) and 0<distance<=5.:
            ids.append(identity)
    if not ids:
        return None
    return (own['uiId'],parameter,frozenset(ids))


def knife_snapshot(source):
    """Sub-frame own launcher state and fresh markers for nearby visible contacts."""
    uid,parameter,allowed=source
    cc=constants.UiComponents
    def collection(name,limit=64):
        values=list(dataHub.getEntityCollections(name) or ())
        if len(values)>limit:
            raise ValueError('oversized knife collection')
        return values
    owner=battle.getSelfPlayerShip()
    controls=collection('selfVehicle',1)
    if (owner is None or not owner.isAlive() or owner.uiId!=uid or len(controls)!=1
            or controls[0].id!=uid):
        return None
    def pos(p):
        return dict(x=float(p.x),z=float(p.z))
    active=set(s.uiId for s in list(battle.getAllShips() or ())[:64]
               if s.uiId in allowed and s.teamId!=owner.teamId and s.isAlive())
    targets=[]
    home=None
    for e in collection('vehicle'):
        if e.id==uid:
            m=e[cc.mapPosition]
            home=[float(m.position.x),float(m.position.y),float(m.yaw)]
        elif e.id in active:
            v=e[cc.vehicle]
            if not v.visibilityFlags or v.appearing or not e[cc.health].isAlive:
                continue
            m=e[cc.mapPosition]
            targets.append(dict(id=e.id,x=float(m.position.x),y=float(m.position.y),
                heading=float(m.yaw),distance=e[cc.distance].distanceToShip,flags=e[cc.target].flags))
    cams=collection('camera',1)
    if home is None or len(cams)!=1:
        return None
    guns={}
    for e in collection('gun'):
        g=e[cc.gun]
        if g.type==2:
            guns[e.id]=fields(g, ['id','index','state','yaw','status','x','y','type'])
    for e in collection('gunTarget'):
        if e.id in guns:
            guns[e.id]['marker']=fields(e[cc.gunTarget],['rotated','invalid','unreachable'])
    modules=[dict(position=pos(m.position),currentHP=m.currentHP)
             for m in list(owner.getTorpedoesModulesState() or ())[:8]]
    return dict(owner=uid,parameter=parameter,targets=targets,home=home,
        position=pos(owner.getPosition()),slot=controls[0][cc.weaponController].selectedWeapon,
        ammo=battle.getSelectedAmmoId(2),modules=modules,guns=list(guns.values()),
        camera=fields(cams[0][cc.camera],['observing','observedShipId','isAnimating','isTactical','isBinocular','yaw']),
        controls=[fields(e[cc.cruise],['type','state','value','jammed']) for e in collection('cruise',8)])


def fast_projection_tick(now):
    if TERMINAL_STARTED[0] is not None:return
    if not FAST_PROJECTION_ENABLED[0] or CAPTURE_STARTED[0] is None:
        return
    interval = .014 if KNIFE_SOURCE[0] else .05
    if now >= LAST_PROJECTION_TICK[0] and now - LAST_PROJECTION_TICK[0] < interval:
        return
    LAST_PROJECTION_TICK[0] = now
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested')
        return
    if call(battle, 'isBattleStarted') not in (True, 1):
        if not begin_terminal_tail('battle_not_active') and ALIVE[0]:stop_sampling('battle_not_active')
        return
    result = projection_snapshot(fast=True)
    # Publish only inside the original bounded capture; this channel cannot
    # renew capture time/sample limits or sample in port.
    if capture_expired():
        return
    next_tick = PROJECTION_TICKS[0] + 1
    packet = {'capture_id': CAPTURE_LIMITS[0]['id'],
        'session': SESSION, 'battle_serial': BATTLE_SERIAL[0], 'source_frame': SEQUENCE[0],
        'projection_tick': next_tick, 'game_clock': now,
        'utc': str(utils.timeNowUTC()), 'projection': result, 'gameplay_inputs': False}
    if result.get('state') == 'projected_observations':
        packet['own_weapon'] = fast_own_weapon_snapshot(result, next_tick)
    if KNIFE_SOURCE[0]:
        try:
            packet['knife'] = knife_snapshot(KNIFE_SOURCE[0])
        except Exception as error:
            packet['knife_error'] = str(error)[:120]
    # A slow read or encoding cannot extend the original capture. Keep the
    # packet game_clock as callback entry; own_weapon has independent clocks.
    encoded = utils.jsonEncode(packet)
    if not ALIVE[0] or capture_expired():
        return
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested')
        return
    if not journal_can_publish():
        return
    PROJECTION_TICKS[0] = next_tick
    LAST_PROJECTION_RESULT[0] = result
    if not publish_encoded_snapshot('projection-snapshot.json', encoded):
        return
    journal_published('projection', encoded, next_tick)


def configure_helm_samples(config):
    # Extra samples count against the original full-frame allowance. A
    # configuration refresh must never reset the used count mid-battle.
    limits = CAPTURE_LIMITS[0] or {}
    budget = config.get('cruise_transition_samples')
    prior = HELM_SAMPLING[0]
    if (limits.get('purpose') != 'asymmetric_battle' or not FAST_PROJECTION_ENABLED[0] or
            type(budget) not in (int, long) or not 0 < budget <= 480):
        if prior is not None:
            prior['limit'] = 0
        return
    if prior is not None and prior['id'] == limits.get('id'):
        prior['limit'] = min(prior['limit'], budget)
    else:
        HELM_SAMPLING[0] = dict(id=limits['id'], limit=budget, used=0, prior=None, next=0.)


def cruise_pair(rows):
    values = {}
    for row in rows:
        kind, state = row.get('type'), row.get('state')
        if type(kind) not in (int, long) or kind not in (0, 1):
            continue
        if (kind in values or type(state) not in (int, long) or
                (kind == 0 and not -1 <= state <= 4) or (kind == 1 and not -2 <= state <= 2)):
            return None
        values[kind] = state
    return (values[0], values[1]) if len(values) == 2 else None


def changed_cruise(now):
    # This uncached read only wakes the sampler. The authoritative,
    # journalled full frame still supplies all controls and safety data.
    state = HELM_SAMPLING[0]
    if (not state or state['used'] >= state['limit'] or state['prior'] is None or
            CAPTURE_STARTED[0] is None or state['id'] != (CAPTURE_LIMITS[0] or {}).get('id') or
            now < state['next'] or now - LAST_TICK[0] < .25 or now - LAST_TICK[0] > .42):
        return False
    state['next'] = now + .05
    try:
        entities = dataHub.getEntityCollections('cruise') or []
        if not 2 <= len(entities) <= 8:
            return False
        value = cruise_pair(fields(e[constants.UiComponents.cruise], ('type','state')) for e in entities)
        return value is not None and value != state['prior']
    except Exception:
        return False


def snapshot(helm_transition=False):
    if not ALIVE[0]:
        return
    if TERMINAL_STARTED[0] is not None:
        terminal_tick()
        return
    FRAME_COLLECTIONS.clear()
    FRAME_COLLECTION_ERRORS.clear()
    FRAME_BINDINGS.clear()
    FRAME_BINDINGS_READY[0] = False
    FRAME_SHIP_DATA.clear()
    try:
        refresh_field_config()
    except Exception as error:
        note('field_config', error)
        stop_sampling('invalid_field_config')
        return
    if not ALIVE[0]:
        return
    active_battle = primitive(call(battle, 'isBattleStarted'))
    if CAPTURE_LIMITS[0] is not None:
        if capture_expired():
            return
        if active_battle not in (True, 1):
            if CAPTURE_STARTED[0] is not None or CAPTURE_WAIT_STARTED[0] is not None:
                if begin_terminal_tail('battle_not_active'):terminal_tick()
                elif ALIVE[0]:stop_sampling('battle_not_active')
            return
        if CAPTURE_STARTED[0] is None:
            if WAIT_FOR_BATTLE_SHOWN[0] and PHASE[0] != 'battle_shown':
                return
            if not capture_start_ready():
                return
            if not start_capture():
                return
    SEQUENCE[0] += 1
    result = {'schema': 2, 'session': SESSION, 'battle_serial': BATTLE_SERIAL[0],
              'field_config_revision': CONFIG_REVISION[0],
              'sequence': SEQUENCE[0], 'phase_event': PHASE[0],
              'game_version': str(utils.getGameVersion()),
              'game_clock': utils.getTimeFromGameStart(), 'utc': str(utils.timeNowUTC()),
              'read_only': not PROJECTION_ENABLED[0], 'read_only_gameplay': True, 'api_available': {}, 'own_ship': None,
              'visible_ships': [], 'visible_torpedoes': []}
    result['probe_sampling'] = {'interval_game_seconds': .5, 'diagnostics_enabled': DIAGNOSTICS[0],
                                'fast_projection_enabled': FAST_PROJECTION_ENABLED[0],
                                'projection_interval_game_seconds': .05 if FAST_PROJECTION_ENABLED[0] else None,
                                'trace_limit': TRACE_LIMIT, 'cache_scope': 'current_snapshot_only',
                                'capture_limits': CAPTURE_LIMITS[0], 'capture_samples_before_frame': CAPTURE_SAMPLES[0],
                                'capture_elapsed_wall_seconds': (CAPTURE_LAST_CLOCK[0] - CAPTURE_STARTED[0]) if CAPTURE_STARTED[0] is not None else None}
    if JOURNAL_ENABLED[0]: result['probe_sampling']['battle_journal'] = battle_journal_status()
    if OWN_MOTION_ENABLED[0] and CAPTURE_STARTED[0] is not None:
        result['own_motion_samples']=take_motion_batch()
    result['ribbon_capture'] = {'registered': RIBBON_EVENT_REGISTERED[0], 'events': RIBBON_EVENTS[:],
                                'maximum_buffered_events': 128, 'source': 'ModsAPI.events.onGotRibbon'}
    if (FEEDBACK_CONFIG[0] or (False,))[0]:result['battle_feedback'] = feedback_snapshot()
    for name in METHODS:
        try:
            result['api_available'][name] = callable(getattr(battle, name, None))
        except:
            result['api_available'][name] = False
    result['battle_started'] = active_battle
    if PORT_PROGRESS_ENABLED[0] and active_battle in (False, 0):
        result['port_progress'] = port_progress_snapshot()
    # Public team roster supplies ship types even before spotting. Never attach
    # positions/health to unspotted roster entries.
    result['roster_parameters'] = []
    try:
        for entity in entity_collection('avatar')[:64]:
            avatar = entity[constants.UiComponents.avatar]
            result['roster_parameters'].append({'ui_id': entity.id, 'team_id': int(avatar.teamId),
                                                'binding': ship_parameter_binding(entity.id)})
    except Exception as error:
        note('roster_parameters', error)
    own = call(battle, 'getSelfPlayerShip')
    if own is not None:
        result['own_ship'] = describe_ship(own, True)
        try:
            for entity in entity_collection('vehicle'):
                if entity.id == own.uiId:
                    vehicle_id = int(entity[constants.UiComponents.vehicle].id)
                    result['own_ship']['status'] = {
                        'vehicle_id': vehicle_id,
                        'burning': primitive(battle.isVehicleBurning(vehicle_id)),
                        'flooding': primitive(battle.isVehicleFlooding(vehicle_id))}
                    break
        except Exception as error:
            result['own_ship']['status'] = {'unavailable': str(error)[:180]}
        try:
            result['battle_statistics'] = loadout_data(call(battle, 'getBattleStatistics'))
        except Exception as error:
            result['battle_statistics'] = {'unavailable': str(error)[:180]}
    for ship in (call(battle, 'getAllShips') or [])[:64]:
        result['visible_ships'].append(describe_ship(ship))
    if active_battle and (CAPTURE_LIMITS[0] or {}).get('purpose') in ('asymmetric_battle', 'full_battle_training'):
        result['minimap_aircraft'] = visible_air_groups(result.get('own_ship'), result['roster_parameters'])
    result['visible_torpedoes'] = visible_torpedo_records(call(battle, 'getAllTorpedoes') or [], battle)
    if DIAGNOSTICS[0]:
        result['component_shapes'] = component_shapes()
    visible_ids = [s['uiId'] for s in result['visible_ships'] if isinstance(s.get('uiId'), (int, long))]
    if own is not None and own.uiId not in visible_ids:
        visible_ids.append(own.uiId)
    instruction = own_combat_instruction(result.get('own_ship') or {}) if active_battle else None
    if instruction is not None:
        result['own_ship']['combat_instruction'] = instruction
    own_parameter = ((result.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
    fire_mode = None
    control = (result.get('own_ship') or {}).get('fire_control') or {}
    projectile = (control.get('ammo_parameters') or {}).get('main') or {}
    if active_battle and projectile.get('ammoType') == 'CS':
        # This is only the binding. Selected ammunition supplies the
        # observed mode and must still match the fast weapon observation.
        fire_mode = {'cmd_name': 'CMD_TOGGLE_FIRE_MODE', 'own_parameter_id': own_parameter,
                     'ammo_id': projectile.get('id')}
        result['own_ship']['main_fire_mode'] = fire_mode
    result['components'] = structured_components(visible_ids, instruction,
            active_battle and own_parameter in KNIFE_DUTY_IDS, fire_mode)
    KNIFE_SOURCE[0] = knife_source(result)
    if KNIFE_SOURCE[0] and FAST_PROJECTION_ENABLED[0]:
        result['probe_sampling']['projection_interval_game_seconds'] = .014
    if active_battle and result.get('own_ship'):
        panel = own_weapon_panel()
        if panel is not None:
            result['own_ship']['weapon_panel'] = panel
    helm = HELM_SAMPLING[0]
    if helm is not None:
        result['probe_sampling']['cruise_transition_enabled'] = helm['used'] < helm['limit'] or helm_transition
        rows = result['components']['global'].get('cruise', [])
        captured = cruise_pair(r['data'] for r in rows if isinstance(r, dict) and isinstance(r.get('data'), dict))
        if helm_transition:
            helm['used'] += 1
            result['probe_sampling']['cruise_transition'] = dict(
                previous=helm['prior'], current=captured, number=helm['used'])
        helm['prior'] = captured
    if PROJECTION_ENABLED[0] and result['battle_started']:
        result['point_projection'] = (LAST_PROJECTION_RESULT[0] or {'state': 'fast_projection_pending'}) if FAST_PROJECTION_ENABLED[0] else projection_snapshot()
    try:
        position = call(own, 'getPosition') if own is not None else None
        if position is not None:
            native_length = (float(position.x)**2 + float(position.z)**2)**.5
            if native_length > .001:
                meters = battle.getDistanceInMeters(position * 0.0, position)
                result['world_units'] = {'native_unit_meters': meters / native_length,
                                        'source': 'getDistanceInMeters with native Vector3 values',
                                        'native_baseline': native_length, 'baseline_meters': meters}
            else:
                result['world_units'] = {'unavailable': 'own ship at coordinate origin'}
        else:
            result['world_units'] = {'unavailable': 'no own position'}
    except Exception as error:
        result['world_units'] = {'error': str(error)[:180]}
    if result.get('battle_started') and own is not None:
        result['minimap_length_conversion'] = minimap_length_snapshot()
    result['errors'] = ERRORS[:]
    encoded = utils.jsonEncode(result)
    # A slow API/serialization call may cross the deadline. Discard that frame.
    if not ALIVE[0] or capture_expired():
        return
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested')
        return
    if not journal_can_publish() or not publish_encoded_snapshot('snapshot.json', encoded):
        return
    if CAPTURE_LIMITS[0] is not None:
        CAPTURE_SAMPLES[0] += 1
    if not journal_published('full', encoded, SEQUENCE[0]):
        return
    if 'battle_feedback' in result:feedback_published(result['battle_feedback']['last_sequence'])
    if SEQUENCE[0] <= TRACE_LIMIT:
        output = checked_probe_open('trace.jsonl', 'a', 'legacy_trace_append')
        try:
            output.write(encoded + '\n')
        finally:
            output.close()
    if CAPTURE_LIMITS[0] is not None: capture_expired()


def write_probe_json(name, value):
    handle = checked_probe_open(name, 'w', 'json_write_' + name)
    try:
        handle.write(utils.jsonEncode(value))
    finally:
        handle.close()


def stop_sampling(reason):
    ALIVE[0] = False
    clear_projection()
    cancelled = False
    try:
        callbacks.cancel(HANDLE)
        cancelled = True
    except:
        pass
    RETURNED_TO_PORT[0] = (reason in ('battle_not_active', 'battle_quit_during_capture') or PHASE[0] == 'battle_quit' or
                          TERMINAL_REASON[0] in ('battle_not_active', 'battle_quit'))
    handlers = ([ribbon_received] if EVENT_REARM[0] else [battle_shown, battle_quit, ribbon_received]) + feedback_handlers()
    for handler in handlers:
        try:
            events.cancel(handler)
        except:
            pass
    close_battle_journal(reason)
    state = {'state': 'paused', 'reason': reason, 'session': SESSION,
             'feedback_capture_protocol': 1, 'loaded_source_sha256': LOADED_SOURCE_SHA256,
             'utc': str(utils.timeNowUTC()), 'sampling_active': False,
             'callback_cancel_requested_without_error': cancelled,
             'capture_limits': CAPTURE_LIMITS[0], 'captured_samples': CAPTURE_SAMPLES[0],
             'capture_elapsed_wall_seconds': (CAPTURE_LAST_CLOCK[0] - CAPTURE_STARTED[0]) if CAPTURE_STARTED[0] is not None else None,
             'event_rearm_protocol': 1 if EVENT_REARM[0] else None,
             'resume_requires_user_confirmation': True}
    if (FEEDBACK_CONFIG[0] or (False,))[0]:
        state['battle_feedback'] = feedback_snapshot()
        state['terminal_feedback'] = terminal_status()
    if JOURNAL_ENABLED[0] or JOURNAL_INITIALIZED[0]: state['battle_journal'] = battle_journal_status()
    write_probe_json('pause.json', state)
    write_probe_json('paused-status.json', state)
    start_takeover_poll()


def configure_capture(value):
    if not isinstance(value, dict):
        stop_sampling('invalid_capture_limits')
        return
    identity = value.get('id');seconds = value.get('wall_seconds');samples = value.get('samples')
    purpose = value.get('purpose', 'field_capture')
    max_seconds, max_samples = (2100, 4200) if purpose == 'asymmetric_battle' else ((900, 1800) if purpose == 'full_battle_training' else ((300, 600) if purpose in ('static_aim_lab', 'moving_aim_lab') else (90, 180)))
    start_when = value.get('start_when', 'battle_active')
    wait_seconds = value.get('wait_wall_seconds', 300)
    if (not isinstance(identity, (str, unicode)) or not 1 <= len(identity) <= 80 or
        purpose not in ('field_capture', 'static_aim_lab', 'moving_aim_lab', 'full_battle_training', 'asymmetric_battle') or
        type(seconds) not in (int, long, float) or not 0 < seconds <= max_seconds or
        type(samples) not in (int, long) or not 1 <= samples <= max_samples or not callable(CAPTURE_CLOCK) or
        start_when not in ('battle_active', 'visible_enemy') or
        type(wait_seconds) not in (int, long, float) or not 0 < wait_seconds <= 300):
        stop_sampling('invalid_capture_limits_or_clock')
        return
    previous = CAPTURE_LIMITS[0]
    if previous is not None:
        if identity != previous['id']:
            stop_sampling('capture_id_changed')
            return
        if purpose != previous.get('purpose', 'field_capture'):
            stop_sampling('capture_purpose_changed')
            return
        if start_when != previous.get('start_when', 'battle_active'):
            stop_sampling('capture_start_condition_changed')
            return
        # Changing config can tighten a trial, never renew or extend it.
        CAPTURE_LIMITS[0] = {'id': identity, 'wall_seconds': min(seconds, previous['wall_seconds']),
                             'samples': min(samples, previous['samples'])}
        if purpose != 'field_capture':CAPTURE_LIMITS[0]['purpose'] = purpose
        if start_when == 'visible_enemy':
            CAPTURE_LIMITS[0].update(start_when=start_when,
                wait_wall_seconds=min(wait_seconds, previous['wait_wall_seconds']))
        return
    if utils.isFile(ROOT + '/capture-used.json'):
        handle = checked_probe_open('capture-used.json', 'r', 'capture_used_read')
        try:
            used = utils.jsonDecode(handle.read(4096))
        finally:
            handle.close()
        if (not isinstance(used, dict) or not isinstance(used.get('id'), (str, unicode)) or
            not used.get('id') or used.get('id') == identity):
            stop_sampling('capture_already_used_or_invalid')
            return
    CAPTURE_LIMITS[0] = {'id': identity, 'wall_seconds': seconds, 'samples': samples}
    if purpose != 'field_capture':CAPTURE_LIMITS[0]['purpose'] = purpose
    if start_when == 'visible_enemy':
        CAPTURE_LIMITS[0].update(start_when=start_when, wait_wall_seconds=wait_seconds)


def capture_start_ready():
    if CAPTURE_LIMITS[0].get('start_when') != 'visible_enemy':
        return True
    now = capture_now()
    if CAPTURE_WAIT_STARTED[0] is None:
        CAPTURE_WAIT_STARTED[0] = now
        # Waiting is part of this one-shot trial; reloading cannot renew it.
        write_probe_json('capture-used.json', {'id': CAPTURE_LIMITS[0]['id'], 'session': SESSION,
                                              'utc': str(utils.timeNowUTC())})
    if capture_expired():
        return False
    own = call(battle, 'getSelfPlayerShip')
    own_team = getattr(own, 'teamId', None)
    enemies = []
    if own_team is not None:
        for ship in (call(battle, 'getAllShips') or [])[:64]:
            team = getattr(ship, 'teamId', None)
            if team is not None and team != own_team and call(ship, 'isAlive') in (True, 1):
                enemies.append(primitive(getattr(ship, 'uiId', None)))
    if capture_expired():
        return False
    write_probe_json('waiting-status.json', {'session': SESSION, 'capture_id': CAPTURE_LIMITS[0]['id'],
        'utc': str(utils.timeNowUTC()), 'state': 'target_visible' if enemies else 'waiting_for_visible_enemy',
        'elapsed_wall_seconds': CAPTURE_LAST_CLOCK[0] - CAPTURE_WAIT_STARTED[0], 'visible_enemy_ids': enemies})
    return bool(enemies)


def capture_now():
    value = CAPTURE_CLOCK()
    if type(value) not in (int, long, float) or not -float('inf') < value < float('inf'):
        raise ValueError('invalid monotonic capture clock')
    if CAPTURE_LAST_CLOCK[0] is not None and value < CAPTURE_LAST_CLOCK[0]:
        raise ValueError('capture clock moved backwards')
    CAPTURE_LAST_CLOCK[0] = value
    return value


def start_capture():
    try:
        CAPTURE_STARTED[0] = capture_now()
        write_probe_json('capture-used.json', {'id': CAPTURE_LIMITS[0]['id'], 'session': SESSION,
                                              'utc': str(utils.timeNowUTC())})
        return start_battle_journal()
    except Exception as error:
        note('capture_start', error)
        stop_sampling('capture_start_failed')
        return False


def capture_expired():
    if CAPTURE_LIMITS[0] is None:
        return False
    if CAPTURE_STARTED[0] is None:
        if CAPTURE_WAIT_STARTED[0] is not None:
            try:
                if capture_now() - CAPTURE_WAIT_STARTED[0] >= CAPTURE_LIMITS[0]['wait_wall_seconds']:
                    stop_sampling('visible_enemy_wait_timeout')
                    return True
            except Exception as error:
                note('capture_clock', error)
                stop_sampling('capture_clock_failed')
                return True
        return False
    try:
        elapsed = capture_now() - CAPTURE_STARTED[0]
    except Exception as error:
        note('capture_clock', error)
        stop_sampling('capture_clock_failed')
        return True
    if elapsed >= CAPTURE_LIMITS[0]['wall_seconds'] or CAPTURE_SAMPLES[0] >= CAPTURE_LIMITS[0]['samples']:
        stop_sampling('capture_limit_reached')
        return True
    return False


def take_motion_batch():
    data=OWN_MOTION
    batch={'target_hz':60, 'clock':'game_seconds', 'columns':['t','native_x','native_z'],
           'ticks':data['ticks'], 'missed':data['missed'], 'errors':data['errors'], 'rows':data['rows']}
    data.update(rows=[],ticks=0,missed=0,errors=0)
    return batch


def sample_own_motion(now):
    # Read one position at most per actual callback. Never catch up with
    # synthetic samples, re-run the full snapshot, or write a file here.
    if not (OWN_MOTION_ENABLED[0] and ALIVE[0] and CAPTURE_STARTED[0] is not None):return
    data=OWN_MOTION
    if data['last'] is not None and now<data['last']:
        take_motion_batch()
        data['next']=None
    data['last']=now
    data['ticks']+=1
    due=data['next']
    if due is not None and now+1e-8<due:return
    if due is None:due=now
    missed=max(0,int((now-due+1e-8)*60))
    data['missed']+=missed
    data['next']=due+(missed+1)/60.
    if len(data['rows'])>=40:
        data['missed']+=1
        return
    try:
        ship=battle.getSelfPlayerShip()
        if ship is None:
            data['errors']+=1
            return
        position=ship.getPosition()
        x,z=float(position.x),float(position.z)
        if not (abs(x)<1e6 and abs(z)<1e6):
            data['errors']+=1
            return
        data['rows'].append([now,x,z])
    except Exception:
        data['errors']+=1


def tick(*args):
    if not ALIVE[0]:
        return
    try:
        # Check wall time before game-clock throttling, even if game time freezes.
        if capture_expired():
            return
        if utils.isFile(ROOT + '/pause.json'):
            stop_sampling('persistent_pause_requested')
            return
        if terminal_tick():return
        now = utils.getTimeFromGameStart()
        sample_own_motion(now)
        fast_projection_tick(now)
        if not ALIVE[0]:return
        if terminal_tick():return
        if MARKER_FEEDBACK[0] is not None:marker_tick(now)
        transition = now >= LAST_TICK[0] and now - LAST_TICK[0] < .5
        if transition and not changed_cruise(now):
            return
        LAST_TICK[0] = now
        if utils.isFile(ROOT + '/pause.json'):
            stop_sampling('persistent_pause_requested')
            return
        if utils.isFile(ROOT + '/maintenance.json'):
            handle = checked_probe_open('maintenance.json', 'r', 'maintenance_read')
            try:
                command = utils.jsonDecode(handle.read(1024))
            finally:
                handle.close()
            if command.get('action') == 'reload_self':
                if CAPTURE_STARTED[0] is not None or CAPTURE_WAIT_STARTED[0] is not None:
                    stop_sampling('reload_during_bounded_capture')
                    return
                handle = checked_probe_open('maintenance.json', 'w', 'maintenance_reset')
                try:
                    handle.write('{}')
                finally:
                    handle.close()
                # Official ModsAPI maintenance of this probe only; no arbitrary code/paths.
                flash.reloadMod(MOD_NAME, True)
                return
        snapshot(transition)
    except Exception as error:
        note('tick', error)
        utils.logInfo('[TelemetryProbe] ' + str(error))


def configure_feedback(config):
    enabled = config.get('capture_feedback_events') is True
    tail = config.get('terminal_tail') or {}
    seconds = tail.get('wall_seconds', 0) if isinstance(tail, dict) else None
    frames = tail.get('max_frames', 0) if isinstance(tail, dict) else None
    if (type(seconds) not in (int, long, float) or not 0 <= seconds <= 15 or
            type(frames) not in (int, long) or not 0 <= frames <= 30 or
            bool(seconds) != bool(frames) or (seconds and (not enabled or config.get('record_battle_journal') is not True))):
        stop_sampling('invalid_feedback_configuration');return
    post = config.get('post_battle_event_seconds', 0)
    if type(post) not in (int, long, float) or not 0 <= post <= 60 or (post and (not seconds or post < seconds)):
        stop_sampling('invalid_feedback_configuration');return
    value = (enabled, float(seconds), frames, float(post))
    if CAPTURE_STARTED[0] is not None and FEEDBACK_CONFIG[0] != value:
        stop_sampling('feedback_configuration_changed_during_capture');return
    FEEDBACK_CONFIG[0] = value


def feedback_handlers():
    return [feedback_battle_end, feedback_battle_stats, feedback_shell, feedback_damage]


def feedback_snapshot():
    return {'enabled': (FEEDBACK_CONFIG[0] or (False,))[0], 'handlers_available': dict(FEEDBACK_HANDLERS),
            'damage_item_shapes': dict(DAMAGE_ITEM_SHAPES),
            'events': FEEDBACK_EVENTS[:], 'last_sequence': FEEDBACK_COUNTS['received'],
            'received': FEEDBACK_COUNTS['received'], 'dropped': FEEDBACK_COUNTS['dropped'],
            'truncated': FEEDBACK_COUNTS['truncated'], 'maximum_buffered_events': 128,
            'payload_node_budget': 128, 'payload_depth_limit': 4, 'semantics_live_verified': False}


def feedback_published(sequence):
    FEEDBACK_EVENTS[:] = [event for event in FEEDBACK_EVENTS if event['sequence'] > sequence]


def bounded_event_value(value, budget, truncated, depth=0):
    if budget[0] <= 0 or depth > 4:
        truncated[0] = True;return {'truncated': True}
    budget[0] -= 1
    if value is None or type(value) in (bool, int, long):return value
    if type(value) is float:
        if -float('inf') < value < float('inf'):return value
        truncated[0] = True;return {'nonfinite': True}
    if isinstance(value, (str, unicode)):
        if len(value) > 256:truncated[0] = True
        return value[:256]
    kind = type(value).__name__
    if kind == 'Vector3':
        result = {}
        for axis in ('x','y','z'):
            if budget[0]<=0 or depth+1>4:
                truncated[0] = True;break
            budget[0] -= 1
            try:
                coordinate = float(getattr(value,axis))
                if not -float('inf') < coordinate < float('inf'):raise ValueError('nonfinite')
                result[axis] = coordinate
            except Exception:
                result[axis] = None;truncated[0] = True
        return result
    if kind == 'PyArrayDataInstance':
        try:size = len(value)
        except Exception:
            truncated[0] = True;return {'type':kind,'length_unavailable':True}
        rows = []
        for index in range(min(size,32)):
            if budget[0] <= 0:break
            budget[0] -= 1
            try:item = value[index]
            except Exception:
                truncated[0] = True;rows.append({'unavailable':True});continue
            if type(item) in (int,long,float,bool,str,unicode) or item is None:
                rows.append(bounded_event_value(item,budget,truncated,depth+1));continue
            tag = type(item).__name__[:80]
            try:
                mapping = False
                if isinstance(item,dict):
                    names = item
                elif callable(getattr(item,'keys',None)):
                    mapping = True
                    try:
                        keys = item.keys()
                        key_count = len(keys)
                        names = [k for k in keys[:64] if isinstance(k,(str,unicode))]
                    except Exception:
                        key_count = len(item)
                        names = []
                        for pos in range(min(key_count,64)):
                            k = item.getFieldNameForIndex(pos)
                            if isinstance(k,(str,unicode)):names.append(k)
                    if key_count>64 or len(names)!=key_count:truncated[0] = True
                else:
                    names = dir(item)
                allowed = MAPPING_DAMAGE_KEYS if mapping else DAMAGE_SCALARS
                present = [name for name in allowed if name in names]
            except Exception:
                truncated[0] = True
                rows.append({'item_type':tag,'unavailable':True});continue
            if tag not in DAMAGE_ITEM_SHAPES and len(DAMAGE_ITEM_SHAPES)<4:
                others = [];public_count = 0
                for name in names:
                    if not isinstance(name,(str,unicode)) or name.startswith('_'):continue
                    public_count += 1
                    if len(others)<32 and name not in allowed:others.append(name[:80])
                DAMAGE_ITEM_SHAPES[tag] = {'allowlisted_names':present,'other_names':others,
                                           'public_name_count':key_count if mapping else public_count}
            fields = {}
            if mapping:
                for name in present:
                    if budget[0]<=0 or depth+1>4:
                        truncated[0] = True;break
                    budget[0] -= 1
                    try:v = item[name]
                    except Exception:
                        fields[name] = {'unavailable':True};truncated[0] = True;continue
                    if v is None or type(v) in (bool,int,long):
                        fields[name] = v
                    elif type(v) is float and -float('inf') < v < float('inf'):
                        fields[name] = v
                    elif isinstance(v,(str,unicode)):
                        fields[name] = v[:80]
                        if len(v)>80:truncated[0] = True
                    else:
                        fields[name] = {'type':type(v).__name__[:80]};truncated[0] = True
                rows.append({'item_type':tag,'fields':fields})
                continue
            for name in present:
                if budget[0]<=0 or depth+1>4:
                    truncated[0] = True;break
                try:v = item[name] if isinstance(item,dict) else getattr(item,name)
                except Exception:continue
                if type(v) in (int,long,float,bool,str,unicode) or v is None:
                    fields[name] = bounded_event_value(v,budget,truncated,depth+1)
            if not fields:truncated[0] = True
            rows.append({'item_type':tag,'fields':fields})
        if len(rows)<size:truncated[0] = True
        return {'type':kind,'length':size,'items':rows}
    if isinstance(value, (list, tuple)):
        if len(value) > 32:truncated[0] = True
        return [bounded_event_value(v,budget,truncated,depth+1) for v in value[:32]]
    if isinstance(value, dict):
        result = {}
        for inspected,key in enumerate(value):
            if inspected >= 32 or budget[0] <= 0:truncated[0] = True;break
            if not isinstance(key, (str, unicode, int, long)):truncated[0] = True;continue
            name = str(key)[:128]
            if name in ('playerName', 'accountName', 'clanName'):continue
            result[name] = bounded_event_value(value[key],budget,truncated,depth+1)
        return result
    # Unknown API objects are not traversed and their repr is not serialized.
    truncated[0] = True
    return {'unsupported_type': type(value).__name__}


def queue_feedback(name, args, kwargs):
    if not ALIVE[0] or not (FEEDBACK_CONFIG[0] or (False,))[0] or CAPTURE_STARTED[0] is None:return False
    if capture_expired():return False
    if TERMINAL_STARTED[0] is not None and FEEDBACK_CONFIG[0][3] and capture_now()-TERMINAL_STARTED[0]>=FEEDBACK_CONFIG[0][3]:
        stop_sampling('post_battle_event_window_complete');return False
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested');return False
    try:
        budget = [128];truncated = [False]
        payload = bounded_event_value({'args':args,'kwargs':kwargs},budget,truncated)
        FEEDBACK_COUNTS['received'] += 1
        if truncated[0]:FEEDBACK_COUNTS['truncated'] += 1
        try:clock = utils.getTimeFromGameStart()
        except:clock = None
        event = {'event':name,'sequence':FEEDBACK_COUNTS['received'],'game_clock':clock,
                 'capture_id':CAPTURE_LIMITS[0]['id'],'session':SESSION,'battle_serial':BATTLE_SERIAL[0],
                 'payload':payload,'payload_truncated':truncated[0]}
        received_wall = capture_now()
        event['capture_elapsed_wall_seconds'] = received_wall-CAPTURE_STARTED[0]
        event['since_terminal_wall_seconds'] = received_wall-TERMINAL_STARTED[0] if TERMINAL_STARTED[0] is not None else None
        if TERMINAL_STARTED[0] is not None and FEEDBACK_CONFIG[0][3] and event['since_terminal_wall_seconds']>=FEEDBACK_CONFIG[0][3]:
            FEEDBACK_COUNTS['received'] -= 1
            if truncated[0]:FEEDBACK_COUNTS['truncated'] -= 1
            stop_sampling('post_battle_event_window_complete');return False
        if len(FEEDBACK_EVENTS) >= 128:
            del FEEDBACK_EVENTS[0];FEEDBACK_COUNTS['dropped'] += 1
        FEEDBACK_EVENTS.append(event);return True
    except Exception as error:
        note('feedback:'+name,error);return False


def feedback_battle_end(*args, **kwargs):
    if queue_feedback('onBattleEnd',args,kwargs):begin_terminal_tail('onBattleEnd')


def feedback_battle_stats(*args, **kwargs):queue_feedback('onBattleStatsReceived',args,kwargs)


def feedback_shell(*args, **kwargs):queue_feedback('onReceiveShellInfo',args,kwargs)


def feedback_damage(*args, **kwargs):queue_feedback('onReceiveDamagesOnShip',args,kwargs)


def terminal_status():
    return {'started_wall_clock':TERMINAL_STARTED[0],'reason':TERMINAL_REASON[0],
            'frames':TERMINAL_FRAMES[0],'file':TERMINAL_FILE[0],
            'limits':{'wall_seconds':(FEEDBACK_CONFIG[0] or (False,0,0))[1],
                      'max_frames':(FEEDBACK_CONFIG[0] or (False,0,0))[2]},
            'event_window_seconds': (FEEDBACK_CONFIG[0] or (False,0,0,0))[3],
            'event_only_started_wall_clock':EVENT_ONLY_STARTED[0],
            'uses_original_capture_wall_deadline':True,'gameplay_inputs':False}


def begin_terminal_tail(reason):
    if not ALIVE[0] or CAPTURE_STARTED[0] is None or not (FEEDBACK_CONFIG[0] or (False,0,0))[1]:return False
    if capture_expired():return False
    if TERMINAL_STARTED[0] is not None:return True
    try:
        TERMINAL_STARTED[0] = capture_now();TERMINAL_REASON[0] = reason
        name = 'terminal-journal-' + CAPTURE_LIMITS[0]['id'] + '.jsonl'
        if utils.isFile(ROOT + '/' + name):raise ValueError('terminal journal already exists')
        handle = checked_probe_open(name,'w','terminal_journal_create');handle.close()
        TERMINAL_FILE[0] = name
        clear_projection()
        return True
    except Exception as error:
        note('terminal_start',error);stop_sampling('terminal_start_failed');return False


def finish_terminal_frames():
    limit = FEEDBACK_CONFIG[0][3]
    now = capture_now()
    if not limit or now-TERMINAL_STARTED[0]>=limit:
        stop_sampling('post_battle_event_window_complete' if limit else 'terminal_tail_complete')
    elif EVENT_ONLY_STARTED[0] is None:
        EVENT_ONLY_STARTED[0] = now
    return True


def terminal_tick():
    if TERMINAL_STARTED[0] is None:return False
    if not ALIVE[0] or capture_expired():return True
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested');return True
    now = capture_now();limits = FEEDBACK_CONFIG[0]
    if EVENT_ONLY_STARTED[0] is not None or now-TERMINAL_STARTED[0] >= limits[1] or TERMINAL_FRAMES[0] >= limits[2]:
        return finish_terminal_frames()
    if TERMINAL_LAST_TICK[0] is not None and now-TERMINAL_LAST_TICK[0] < .5:return True
    TERMINAL_LAST_TICK[0] = now
    FRAME_COLLECTIONS.clear();FRAME_COLLECTION_ERRORS.clear()
    try:
        states = [dict(entity_id=e.id,data=component_data(e,'battleState',GLOBAL_COMPONENTS['battleState'])) for e in entity_collection('battleState')[:4]]
    except Exception as error:states = {'unavailable':str(error)[:180]}
    packet = {'schema':1,'record_kind':'terminal_feedback','capture_id':CAPTURE_LIMITS[0]['id'],
        'session':SESSION,'battle_serial':BATTLE_SERIAL[0],'terminal_frame':TERMINAL_FRAMES[0]+1,
        'utc':str(utils.timeNowUTC()),'elapsed_wall_seconds':now-TERMINAL_STARTED[0],
        'capture_elapsed_wall_seconds':now-CAPTURE_STARTED[0],
        'battle_state':states,'battle_feedback':feedback_snapshot(),'gameplay_inputs':False,'semantics_live_verified':False}
    encoded = utils.jsonEncode(packet)
    if capture_expired() or not ALIVE[0]:return True
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested');return True
    if capture_now()-TERMINAL_STARTED[0] >= limits[1]:
        return finish_terminal_frames()
    try:
        handle = checked_probe_open(TERMINAL_FILE[0],'a','terminal_journal_append')
        try:handle.write(encoded+'\n')
        finally:handle.close()
        TERMINAL_FRAMES[0] += 1;feedback_published(packet['battle_feedback']['last_sequence'])
        if not publish_encoded_snapshot('terminal-snapshot.json',encoded):return True
    except Exception as error:
        note('terminal_publish',error);stop_sampling('terminal_write_failed');return True
    if TERMINAL_FRAMES[0] >= limits[2]:return finish_terminal_frames()
    return True


def ribbon_received(*args, **kwargs):
    if EVENT_ONLY_STARTED[0] is not None:return
    # Event-only observation. No game queries beyond the clock, no file output,
    # and no continued recording outside the explicitly bounded capture.
    if not ALIVE[0] or CAPTURE_LIMITS[0] is None or CAPTURE_STARTED[0] is None:
        return
    if capture_expired():return
    if utils.isFile(ROOT + '/pause.json'):
        stop_sampling('persistent_pause_requested')
        return
    RIBBON_EVENT_SEQUENCE[0] += 1
    identity = args[0] if args and type(args[0]) in (int, long) and 0 <= args[0] < 256 else None
    RIBBON_EVENTS.append({'sequence': RIBBON_EVENT_SEQUENCE[0], 'game_clock': utils.getTimeFromGameStart(),
                         'ribbon_id': identity, 'raw_args': primitive(args[:4])})
    if len(RIBBON_EVENTS) > 128:del RIBBON_EVENTS[:-128]


def idle_fields():
    try:
        handle = checked_probe_open('fields.json', 'r', 'idle_fields_read')
        try:
            raw = handle.read(32769)
        finally:
            handle.close()
        config = utils.jsonDecode(raw) if len(raw) <= 32768 else None
        return config if isinstance(config, dict) else {}
    except Exception:
        return {}


def reset_capture_state():
    KNIFE_SOURCE[0] = None
    MARKER_FEEDBACK[0] = None
    HELM_SAMPLING[0] = None
    OWN_MOTION_ENABLED[0]=False
    take_motion_batch()
    OWN_MOTION.update(last=None,next=None)
    # All previous IO has stopped. Preserve the client session and battle
    # counter, but no samples, requests, ribbon records, or journal quotas.
    for slot in (CAPTURE_LIMITS, CAPTURE_STARTED, CAPTURE_LAST_CLOCK, CAPTURE_WAIT_STARTED,
                 CONFIG_REVISION, JOURNAL_BINDING, JOURNAL_CLOSE_REASON, JOURNAL_FAILURE, JOURNAL_REOPEN, LAST_PROJECTION_RESULT):
        slot[0] = None
    for slot in (CAPTURE_SAMPLES, PROJECTION_TICKS, RIBBON_EVENT_SEQUENCE):
        slot[0] = 0
    for slot in (JOURNAL_ENABLED, JOURNAL_INITIALIZED, JOURNAL_CLOSED, FRAME_BINDINGS_READY, RIBBON_EVENT_REGISTERED):
        slot[0] = False
    for table in (JOURNAL_FILES, FRAME_COLLECTIONS, FRAME_COLLECTION_ERRORS, FRAME_BINDINGS, FRAME_SHIP_DATA,
                  MOTION_PROBE_HISTORY, PROJECTION_MAP_COMPONENTS):
        table.clear()
    for stats in JOURNAL_STREAMS.values():
        for key in stats:
            stats[key] = 0 if key in ('published_count', 'appended_count') else None
    del ERRORS[:]
    del FEEDBACK_EVENTS[:]
    for key in FEEDBACK_COUNTS:FEEDBACK_COUNTS[key] = 0
    FEEDBACK_CONFIG[0] = None
    DAMAGE_ITEM_SHAPES.clear();EVENT_ONLY_STARTED[0] = None
    for slot in (TERMINAL_STARTED, TERMINAL_LAST_TICK, TERMINAL_REASON, TERMINAL_FILE):slot[0] = None
    TERMINAL_FRAMES[0] = 0
    GLOBAL_COMPONENTS.update((k, list(v)) for k, v in DEFAULT_GLOBAL_FIELDS.items())
    ENTITY_COMPONENTS.update((k, list(v)) for k, v in DEFAULT_ENTITY_FIELDS.items())
    LAST_PROJECTION_TICK[0] = -1.


def rearm_at_battle_shown():
    if not EVENT_REARM[0] or not RETURNED_TO_PORT[0] or utils.isFile(ROOT + '/pause.json'):
        return False
    config = idle_fields()
    limits = config.get('capture_limits') or {}
    marker = config.get('arm_next_battle') or {}
    previous = (CAPTURE_LIMITS[0] or {}).get('id')
    if (not isinstance(limits, dict) or not isinstance(marker, dict) or
            config.get('enable_event_rearm') is not True or not limits.get('id') or
            limits.get('id') == previous or config.get('revision') != limits.get('id') or
            marker != {'previous_session': SESSION, 'previous_capture_id': previous, 'capture_id': limits['id']}):
        return False
    if JOURNAL_INITIALIZED[0] and not JOURNAL_CLOSED[0]:
        return False
    reset_capture_state()
    RETURNED_TO_PORT[0] = False
    ALIVE[0] = True
    configure_capture(limits)
    return ALIVE[0]


TAKEOVER_HANDLE = [None]
TAKEOVER_NEXT = [0.]


def takeover_marker_matches(config, limits, previous):
    marker = config.get('arm_current_battle') or {}
    return (isinstance(limits, dict) and isinstance(marker, dict) and config.get('enable_event_rearm') is True and
            bool(limits.get('id')) and limits.get('id') != previous and config.get('revision') == limits.get('id') and
            marker == {'previous_session': SESSION, 'previous_capture_id': previous, 'capture_id': limits['id']})


def takeover_poll(*args):
    # feedback.md 33: the model takes over any mid-battle state. A paused install checks once per second for an
    # explicit marker naming this session and the closed previous capture, then starts a new capture in the
    # battle that is already running (no battle-shown event needed).
    # The Windows game embeds Python 2, which may supply only time.clock.
    # Use the same monotonic clock selected for bounded capture and its tests.
    if not callable(CAPTURE_CLOCK):return
    now = CAPTURE_CLOCK()
    if now < TAKEOVER_NEXT[0]:
        return
    TAKEOVER_NEXT[0] = now + 1.
    if ALIVE[0] or not EVENT_REARM[0] or utils.isFile(ROOT + '/pause.json'):
        return
    if call(battle, 'isBattleStarted') not in (True, 1):
        return
    config = idle_fields()
    limits = config.get('capture_limits') or {}
    if not takeover_marker_matches(config, limits, (CAPTURE_LIMITS[0] or {}).get('id')):
        return
    if JOURNAL_INITIALIZED[0] and not JOURNAL_CLOSED[0]:
        return
    stop_takeover_poll()
    reset_capture_state()
    PHASE[0] = 'battle_shown'
    LAST_TICK[0] = -1
    SEQUENCE[0] = 0
    if not BATTLE_SERIAL[0]:
        BATTLE_SERIAL[0] = 1
    MOTION_PROBE_HISTORY.clear()
    del RIBBON_EVENTS[:]
    RETURNED_TO_PORT[0] = False
    ALIVE[0] = True
    configure_capture(limits)
    if ALIVE[0]:
        start_sampling_callback()


def start_takeover_poll():
    if TAKEOVER_HANDLE[0] is not None or not EVENT_REARM[0]:
        return
    periodic = getattr(callbacks, 'perTime', None)
    TAKEOVER_HANDLE[0] = periodic(1.0, takeover_poll) if callable(periodic) else callbacks.perTick(takeover_poll)


def stop_takeover_poll():
    handle, TAKEOVER_HANDLE[0] = TAKEOVER_HANDLE[0], None
    if handle is not None:
        try:
            callbacks.cancel(handle)
        except:
            pass


def start_sampling_callback():
    global HANDLE
    stop_takeover_poll()
    ribbon_event = getattr(events, 'onGotRibbon', None)
    if callable(ribbon_event):
        ribbon_event(ribbon_received)
        RIBBON_EVENT_REGISTERED[0] = True
    for name, handler in zip(('onBattleEnd','onBattleStatsReceived','onReceiveShellInfo','onReceiveDamagesOnShip'),feedback_handlers()):
        event = getattr(events,name,None);FEEDBACK_HANDLERS[name] = callable(event)
        if callable(event):event(handler)
    HANDLE = callbacks.perTick(tick)
    tick()


def battle_shown(*args):
    restarting = not ALIVE[0]
    if restarting and not rearm_at_battle_shown():return
    if CAPTURE_STARTED[0] is not None or CAPTURE_WAIT_STARTED[0] is not None:
        stop_sampling('battle_changed_during_capture')
        return
    PHASE[0] = 'battle_shown'
    LAST_TICK[0] = -1
    SEQUENCE[0] = 0
    BATTLE_SERIAL[0] += 1
    MOTION_PROBE_HISTORY.clear()
    del RIBBON_EVENTS[:]
    RIBBON_EVENT_SEQUENCE[0] = 0
    if restarting:start_sampling_callback()


def battle_quit(*args):
    if not ALIVE[0]:
        RETURNED_TO_PORT[0] = True
        return
    if CAPTURE_STARTED[0] is not None or CAPTURE_WAIT_STARTED[0] is not None:
        PHASE[0] = 'battle_quit'
        if not begin_terminal_tail('battle_quit') and ALIVE[0]:stop_sampling('battle_quit_during_capture')
        return
    PHASE[0] = 'battle_quit'
    LAST_TICK[0] = -1


HANDLE = None
if utils.isFile(ROOT + '/pause.json'):
    # A paused install never samples. Opted-in installs only watch battle
    # lifecycle events and require a separately staged next-capture marker.
    ALIVE[0] = False
    idle_config = idle_fields()
    idle_limits = idle_config.get('capture_limits') or {}
    EVENT_REARM[0] = (idle_config.get('enable_event_rearm') is True or
        ('enable_event_rearm' not in idle_config and isinstance(idle_limits, dict) and
         idle_limits.get('purpose') in ('asymmetric_battle', 'full_battle_training')))
    if EVENT_REARM[0]:
        RETURNED_TO_PORT[0] = call(battle, 'isBattleStarted') not in (True, 1)
        events.onBattleShown(battle_shown)
        events.onBattleQuit(battle_quit)
        start_takeover_poll()
    output = checked_probe_open('paused-status.json', 'w', 'initial_paused_status_write')
    try:
        output.write(utils.jsonEncode({'state': 'paused', 'session': SESSION,
            'feedback_capture_protocol': 1, 'loaded_source_sha256': LOADED_SOURCE_SHA256,
            'utc': str(utils.timeNowUTC()), 'sampling_callback_registered': False,
            'event_rearm_protocol': 1 if EVENT_REARM[0] else None}))
    finally:
        output.close()
else:
    events.onBattleShown(battle_shown)
    events.onBattleQuit(battle_quit)
    start_sampling_callback()


def onDel():
    ALIVE[0] = False
    stop_takeover_poll()
    close_battle_journal('probe_unloaded')
    clear_projection()
    try:
        callbacks.cancel(HANDLE)
    except:
        pass
    for event in [battle_shown, battle_quit, ribbon_received] + feedback_handlers():
        try:
            events.cancel(event)
        except:
            pass
