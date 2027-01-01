"""A bounded live-training permission, separate from replay and combat validity.

This helper sends no input and does not waive lock, projection, mount, ammunition
or path checks. The host must retain its durable fire ledger. Reservations here
are process-local, consumed before input, and never refunded after partial IO.
"""
from .client_data import profile as client_profile
from dataclasses import dataclass
import hashlib
import json
from math import isfinite

from .world_state import component_rows
from .duty_plan import ASYM, COOP, COOP_SOURCE, check_mode, dock_matches
from .observation_expiry import ObservationExpired
from .training_profile import resolve_training_profile, validate_profile_capture, consumable_profile_limits, FULL, RAPID, ASYMMETRIC
from .map_catalog import canonical_space
from .island_training_binding import VerifiedShoreMap


_ASYMMETRIC_MODES = {4273843120: ('PCVE020_EV23AsymCoop', 'AsymBattles'),
                     4266503088: ('PCVE027_EV27AsymCoop', 'AsymCoopBattles')}
_BATTLE_FIELDS = ('battleType', 'battleTypeGameParamsId', 'mapName', 'scenario', 'isReplayPlaying')


def validate_asymmetric_battle_binding(binding, *, build, map_name, catalog=None, duty_mode=None):
    """Bind an explicitly observed battle to local mode/map/scenario facts.

    The provider strings are local GameParams facts, not guessed UI battleType
    constants. No constructor defaults can convert a training scope into this.
    """
    if not isinstance(binding, dict) or any(key not in binding for key in _BATTLE_FIELDS):
        raise ValueError('explicit asymmetric battle binding required')
    if (not isinstance(binding['battleType'], str) or not binding['battleType'].strip() or
            not isinstance(binding['scenario'], str) or not binding['scenario'].strip() or
            binding['mapName'] != map_name or binding['isReplayPlaying'] is not False):
        raise ValueError('bound non-replay asymmetric battle/map/scenario required')
    mode = binding['battleTypeGameParamsId']
    # Generic readers re-verify an already bound record. A fresh, unmarked
    # frame may opt into ordinary Co-op only through an explicit duty step.
    if duty_mode is None:
        duty_mode = COOP if binding.get('source') == COOP_SOURCE else ASYM
    check_mode(duty_mode)
    if duty_mode == COOP:
        if not dock_matches(binding['battleType'], mode, COOP):
            raise ValueError('unsupported cooperative mode type or parameter')
    elif type(mode) is not int or mode not in _ASYMMETRIC_MODES or binding['battleType']=='CooperativeBattle':
        raise ValueError('unsupported asymmetric mode parameter')
    if catalog is None:
        payload = (client_profile.data_root()/'output/map-catalog.json').read_bytes()
        catalog = json.loads(payload)
    else:
        payload = json.dumps(catalog, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if not isinstance(catalog, dict) or catalog.get('build') != str(build):
        raise ValueError('asymmetric mode catalog build mismatch')
    if duty_mode == COOP:
        # Ordinary Co-op is a built-in client mode, not an event in GameParams.
        # Never borrow event scenarios to make it pass. Require the exact local
        # map and pin the live scenario for every subsequent HUD and input check.
        if not isinstance(map_name,str) or str(build)!=client_profile.build():
            raise ValueError('unsupported co-op map/build')
        key=canonical_space(map_name)
        entry=(catalog.get('maps') or {}).get(key) or {}
        terrain=entry.get('terrain') or {}
        scenario=binding['scenario'].strip()
        def is_digest(value):
            return isinstance(value,str) and len(value)==64 and all(c in '0123456789abcdef' for c in value)
        if (not entry.get('resource_space') or canonical_space(entry['resource_space'])!=key or
                not is_digest(terrain.get('sha256')) or not is_digest(catalog.get('gameparams_sha256')) or
                scenario.lower().startswith(('asymm','st_test','training')) or
                len(scenario)>128 or scenario!=binding['scenario']):
            raise ValueError('co-op map/scenario not bound to local terrain')
        return {**{key: binding[key] for key in _BATTLE_FIELDS}, 'build': str(build),
            'source': COOP_SOURCE, 'mode_parameter_name': 'CooperativeBattle',
            'mode_provider': 'CooperativeBattle', 'gameparams_sha256': catalog['gameparams_sha256'],
            'terrain_sha256':terrain['sha256'],'catalog_sha256':hashlib.sha256(payload).hexdigest()}
    expected_name, provider = _ASYMMETRIC_MODES[mode]
    definitions = [row for row in catalog.get('local_mode_definitions', []) if row.get('parameter_id') == mode]
    if (len(definitions) != 1 or definitions[0].get('parameter_name') != expected_name or
            type(definitions[0].get('maps_count')) is not int or definitions[0]['maps_count'] <= 0):
        raise ValueError('local asymmetric mode definition unavailable')
    if not isinstance(map_name, str):
        raise ValueError('local asymmetric map identity required')
    entry = (catalog.get('maps') or {}).get(canonical_space(map_name))
    variants = [] if entry is None else entry.get('variants') or []
    if not any(row.get('mode_parameter_id') == mode and row.get('mode_parameter_name') == expected_name and
               row.get('scenario') == binding['scenario'] for row in variants):
        raise ValueError('map/scenario not declared for this local asymmetric mode')
    digest = catalog.get('gameparams_sha256')
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        raise ValueError('local asymmetric parameter source hash required')
    return {**{key: binding[key] for key in _BATTLE_FIELDS}, 'build': str(build),
        'source': 'local_GameParams_asymmetric_mode_map_scenario', 'mode_parameter_name': expected_name,
        'mode_provider': provider, 'gameparams_sha256': digest,
        'catalog_sha256': hashlib.sha256(payload).hexdigest()}


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError('finite '+name+' required')
    return float(value)


def _integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError('bounded '+name+' required')
    return value


@dataclass(frozen=True)
class TrainingLease:
    capture_id: str
    battle_id: str
    source_sequence: int
    source_game_clock: float
    issued_at: float
    expires_at: float
    effective_expires_at: float
    deadline_monotonic: float
    proposal_sha256: str
    target_id: str | None
    side: int | None
    integration_vetoes: tuple[str, ...]


def proposal_fingerprint(proposal):
    payload=json.dumps(proposal,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


class BoundedTrainingScope:
    """Camera, navigation, declared main fire and bounded secondary priority.

    Call ``observe`` for each accepted source frame, including frames used by a
    slow planner. ``lease`` keeps the proposal's original source and expiry even
    when consumed alongside newer frames. ``check`` belongs immediately before
    each physical input; ``reserve`` additionally consumes a whole navigation
    pulse or firing event before the first pulse/mouse-down.
    """
    def __init__(self, *, capture_id, session, battle_serial, build,
                 own_parameter_id, own_entity_id, map_name, start_monotonic,
                 duration_seconds, allowed_actions=(), fire_modes=(),
                 max_navigation_inputs=0, max_fire_events=0, max_clicks=0,
                 max_secondary_locks=0, max_main_mode_keys=0,
                 consumable_limits=None, profile=None, capture_purpose=None, battle_binding=None,
                 max_source_age=.75, max_proposal_age=1.5, island_training_scenario=None,shore_map=None):
        caps=resolve_training_profile(profile,capture_purpose=capture_purpose)
        self._training_scenario = 'ST_Test'
        if shore_map is not None and (not isinstance(shore_map,VerifiedShoreMap) or shore_map.name!=map_name
                or island_training_scenario is None or caps.name==ASYMMETRIC):
            raise ValueError('verified navigation-only shore map binding required')
        self._shore_map=shore_map
        if island_training_scenario is not None:
            if (caps.name == ASYMMETRIC or (shore_map is None and map_name != 'IDS_SPACES/22_TIERRA_DEL_FUEGO')
                    or island_training_scenario != 'domination_3point' or not set(allowed_actions) <= {'navigation'}):
                raise ValueError('island route requires a navigation-only bound training scenario')
            self._training_scenario = island_training_scenario
        from .ship_identity import GUNBOATS, KNIFE_SHIPS
        if caps.name == ASYMMETRIC:
            bound_battle = validate_asymmetric_battle_binding(battle_binding, build=build, map_name=map_name)
            from .duty_plan import COOP, dock_matches
            if own_parameter_id in KNIFE_SHIPS and not dock_matches(
                    bound_battle['battleType'], bound_battle['battleTypeGameParamsId'], COOP):
                raise ValueError('Kleber requires a verified cooperative battle')
        elif battle_binding is not None:
            raise ValueError('explicit battle binding belongs only to asymmetric profile')
        else:
            bound_battle = None
        for name, value in [('capture', capture_id), ('session', session), ('build', build), ('map', map_name)]:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(name+' identity required')
        _integer(battle_serial, 'battle serial', 1, 2**31-1)
        _integer(own_parameter_id, 'own ship parameter', 1, 2**63-1)
        _integer(own_entity_id, 'own entity', 1, 2**63-1)
        start = _number(start_monotonic, 'monotonic start')
        duration = _number(duration_seconds, 'duration')
        if not 0 < duration <= caps.max_duration_seconds:
            raise ValueError('training duration exceeds declared profile')
        source_age = _number(max_source_age, 'source age')
        proposal_age = _number(max_proposal_age, 'proposal age')
        if not 0 < source_age <= 1 or not 0 < proposal_age <= 2:
            raise ValueError('bounded source/proposal age required')
        actions, modes = frozenset(allowed_actions), frozenset(fire_modes)
        if not actions <= {'camera', 'navigation', 'fire', 'secondary_lock', 'consumable', 'weapon_selection', 'torpedo_trial','main_he','depth_charge','main_fire_mode'} or not modes <= {'single', 'salvo'}:
            raise ValueError('unsupported training action or fire mode')
        if caps.name == RAPID and (modes != {'salvo'} or 'fire' not in actions or
                                   not actions <= {'camera','navigation','fire','main_fire_mode'}):
            raise ValueError('rapid private training permits only main battery, camera and navigation')
        nav = _integer(max_navigation_inputs, 'navigation inputs', 0, caps.max_navigation_inputs)
        open_water=caps.name==ASYMMETRIC and own_parameter_id in GUNBOATS
        limit=caps.max_fire_events
        if open_water:
            from .training_profile import gunboat_budget
            limit=max(limit,gunboat_budget(duration))
            from .ship_roles import role_for
            cqc={'weapon_selection','torpedo_trial'}
            if (actions & {'secondary_lock','depth_charge'}
                    or actions & cqc and not cqc|{'camera','navigation','fire','main_he'}<=actions
                    or 'fire' in actions and role_for(own_parameter_id).main_ammunition=='HE' and 'main_he' not in actions
                    or type(max_fire_events) is not int
                    or max_fire_events>caps.max_fire_events and modes!={'salvo'}):
                raise ValueError('unsupported open water weapon action')
        events = _integer(max_fire_events, 'fire events', 0, limit)
        clicks = _integer(max_clicks, 'physical clicks', 0, 2*limit if open_water else caps.max_physical_clicks)
        secondary = _integer(max_secondary_locks, 'secondary locks', 0, 60 if caps.name==ASYMMETRIC else 12)
        if ('navigation' in actions) != (nav > 0):
            raise ValueError('navigation permission and budget must agree')
        if ('secondary_lock' in actions) != (secondary > 0):
            raise ValueError('secondary priority permission and budget must agree')
        consumable_caps=consumable_profile_limits(caps.name,own_parameter_id)
        consumables=dict.fromkeys(consumable_caps,0)
        if consumable_limits is not None:
            if not isinstance(consumable_limits,dict) or not set(consumable_limits)<=set(consumables):
                raise ValueError('named consumable budgets required')
            consumables.update(consumable_limits)
        for name,value in consumables.items():
            _integer(value,name+' uses',0,consumable_caps[name])
        if ('consumable' in actions)!=any(consumables.values()):
            raise ValueError('consumable permission and per-name budget must agree')
        if 'fire' in actions:
            if not modes or events == 0 or clicks < min(2 if m == 'salvo' else 1 for m in modes):
                raise ValueError('fire permission needs explicit modes and budgets')
        elif modes or events or clicks:
            raise ValueError('fire budgets without fire permission')
        self._binding = (capture_id, session, battle_serial, build, own_parameter_id, own_entity_id, map_name)
        self._profile=caps.name
        self._battle_binding=bound_battle
        self._start, self._deadline = start, start+duration
        self._source_age, self._proposal_age = source_age, proposal_age
        self._actions, self._modes = actions, modes
        self._limits = {'navigation_inputs': nav, 'fire_events': events, 'physical_clicks': clicks,
                        'secondary_locks': secondary}
        if caps.name==ASYMMETRIC and own_parameter_id in KNIFE_SHIPS:
            if 'secondary_lock' in actions or ('fire' in actions and
                    not {'camera','navigation','weapon_selection','torpedo_trial','main_he'}<=actions):
                raise ValueError('knife support fire requires the complete torpedo and navigation scope')
        switches=_integer(max_main_mode_keys,'main mode keys',0,events)
        if ('main_fire_mode' in actions)!=(switches>0):
            raise ValueError('main mode permission and budget must agree')
        if switches:
            from .fixed_ammo import sap_pair
            if ((caps.name!=RAPID and not open_water) or modes!={'salvo'}
                    or not {'camera','fire'}<=actions or build!=client_profile.build()
                    or not sap_pair(own_parameter_id)):
                raise ValueError('explicit switchable SAP training battery required')
            self._limits['main_mode_keys']=switches
        if 'main_he' in actions:
            from .ship_roles import role_for
            if (caps.name!=ASYMMETRIC or 'fire' not in actions or
                    role_for(own_parameter_id).main_ammunition!='HE'):
                raise ValueError('HE control outside the registered duty role')
            self._limits['main_he_keys']=6
        if caps.name==ASYMMETRIC and actions & {'weapon_selection','torpedo_trial'}:
            from .fleet_weapons import battery
            if not battery(own_parameter_id)['torpedo']:
                raise ValueError('no torpedo battery on bound hull')
        if 'torpedo_trial' in actions:
            if not {'camera','weapon_selection'}<=actions:
                raise ValueError('torpedo mode requires view and weapon-selection ownership')
            # One click releases one launcher: two per side, so a second salvo from the other side
            # (after the first is confirmed unable to hit, user 2026-12-13) stays within the scope.
            # User 2026-12-13: the torpedo mode as tested in training runs in formal battles too;
            # about 160 s per reload over a 20 min battle bounds it at 40 launcher releases.
            self._limits['torpedo_clicks']=40 if caps.name==ASYMMETRIC else 4
        if 'depth_charge' in actions:
            from .knife_depth import equipped_for_coop
            depth=equipped_for_coop(own_parameter_id,bound_battle)
            if (not depth or caps.name!=ASYMMETRIC or
                    not {'navigation','torpedo_trial'}<=actions):
                raise ValueError('ship depth charges require verified co-op knife duty')
            self._limits['depth_charge_keys']=depth.budget(duration)
        self._used = dict.fromkeys(self._limits, 0)
        self._consumable_limits=consumables
        self._consumable_used=dict.fromkeys(consumables,0)
        self._sources, self._leases, self._requests = {}, {}, set()
        self._last_sequence = -1
        self._last_monotonic = start
        self._last_game_clock = None
        self._revoked = None

    @property
    def rapid_binding(self):
        if self._profile!=RAPID or self.revoked or not {'camera','fire'}<=self._actions:
            raise ValueError('active private main training scope required')
        return self._binding

    @property
    def battle_binding(self):
        return dict(self._battle_binding) if self._battle_binding is not None else None

    @property
    def max_source_age(self):
        return self._source_age

    @property
    def budget(self):
        return {'limits': dict(self._limits), 'reserved': dict(self._used),
                'consumable_limits':dict(self._consumable_limits),'consumable_reserved':dict(self._consumable_used)}

    @property
    def allowed_consumables(self):
        return frozenset(name for name,value in self._consumable_limits.items() if value>0)

    @property
    def allowed_actions(self):
        return self._actions

    @property
    def fire_modes(self):
        return self._modes

    @property
    def revoked(self):
        return self._revoked is not None

    def revoke(self, reason):
        self._revoked = str(reason) or 'revoked'

    def observe(self, world, frame, *, now_game, now_monotonic):
        """Check a fresh, matching training observation; no input is authorized."""
        if self._revoked is not None:
            raise ValueError('training scope revoked: '+self._revoked)
        if self._shore_map is not None:self._shore_map.check(world,frame)
        mono, game = _number(now_monotonic, 'monotonic time'), _number(now_game, 'game time')
        if not self._start <= mono <= self._deadline or mono < self._last_monotonic:
            raise ValueError('training monotonic deadline or order invalid')
        capture, session, serial, build, parameter, entity, map_name = self._binding
        limits=frame.get('probe_sampling',{}).get('capture_limits') or {}
        if self._profile in (FULL, RAPID, ASYMMETRIC):validate_profile_capture(self._profile,limits)
        else:resolve_training_profile(self._profile,capture_purpose=limits.get('purpose'))
        info = component_rows(frame, 'battleInfo')
        own = frame.get('own_ship') or {}
        if self._profile == ASYMMETRIC:
            if (frame.get('schema') != 2 or frame.get('battle_started') is not True or len(info) != 1 or
                    any(info[0].get(key) != self._battle_binding[key] for key in _BATTLE_FIELDS) or
                    type(info[0].get('battleTypeGameParamsId')) is not int or info[0].get('isReplayPlaying') is not False):
                raise ValueError('bound active asymmetric mode/map/scenario required')
        elif (frame.get('schema') != 2 or frame.get('battle_started') is not True or len(info) != 1 or
                  info[0].get('battleType') != 'TrainingBattle' or info[0].get('scenario') != self._training_scenario or
                  info[0].get('isReplayPlaying') is not False or info[0].get('mapName') != map_name):
            raise ValueError('bound active armor training/map required')
        if ((frame.get('probe_sampling', {}).get('capture_limits') or {}).get('id') != capture or
                frame.get('session') != session or type(frame.get('battle_serial')) is not int or frame.get('battle_serial') != serial or
                str(frame.get('game_version', '')).split(',')[-1].strip() != build or
                own.get('uiId') != entity or (own.get('parameter_binding') or {}).get('parameter_id') != parameter):
            raise ValueError('training capture/battle/build/own ship mismatch')
        typed_own = [s for s in world.ships if s.own]
        health = own.get('health') or {}
        hp, maximum = _number(health.get('health'), 'own health'), _number(health.get('maxHealth'), 'own maximum health')
        if (type(own.get('alive')) not in (int, bool) or own.get('alive') != 1 or not 0 < hp <= maximum or
                len(typed_own) != 1 or typed_own[0].entity_id != entity or typed_own[0].alive is not True or
                typed_own[0].hp != hp or typed_own[0].max_hp != maximum):
            raise ValueError('matching living own ship with positive health required')
        sequence = _integer(frame.get('sequence'), 'source sequence', 0, 2**63-1)
        clock = _number(frame.get('game_clock'), 'source game clock')
        age = _number(world.age_seconds, 'world age')
        if ((world.source_session, world.battle_serial, world.sequence, world.game_clock, world.own_id, world.map_name) !=
                (session, serial, sequence, clock, entity, map_name)):
            raise ValueError('world/frame identity mismatch')
        if sequence < self._last_sequence or self._last_game_clock is not None and clock < self._last_game_clock:
            raise ValueError('training source regressed')
        if not 0 <= age <= self._source_age or not 0 <= game-clock <= self._source_age:
            raise ObservationExpired('training source expired or future')
        source = self._sources.get(sequence)
        if source is not None:
            if source['clock'] != clock:
                raise ValueError('source sequence changed game clock')
            if mono-source['received']+source['age'] > self._source_age:
                raise ObservationExpired('training source expired on monotonic clock')
        else:
            if sequence == self._last_sequence or self._last_game_clock is not None and clock <= self._last_game_clock:
                raise ValueError('new source must advance game clock')
            source = {'clock': clock, 'received': mono, 'age': max(age, game-clock)}
            self._sources[sequence] = source
        self._last_sequence, self._last_game_clock, self._last_monotonic = sequence, clock, mono
        return {'capture_id': capture, 'source_sequence': sequence, 'source_game_clock': clock}

    def lease(self, proposal, world, frame, *, now_game, now_monotonic):
        """Retain an original proposal; a new observation cannot renew it."""
        self.observe(world, frame, now_game=now_game, now_monotonic=now_monotonic)
        capture, session, serial, *_ = self._binding
        battle_id = session+'/'+str(serial)
        if not isinstance(proposal, dict) or proposal.get('status') != 'planning_proposal' or proposal.get('battleId') != battle_id:
            raise ValueError('matching foundation proposal required')
        sequence = _integer(proposal.get('sourceSequence'), 'proposal source sequence', 0, 2**63-1)
        source = self._sources.get(sequence)
        if source is None or sequence > world.sequence:
            raise ValueError('proposal source was not observed in this scope')
        issued = _number(proposal.get('issuedAt'), 'proposal issue time')
        expires = _number(proposal.get('expiresAt'), 'proposal expiry')
        if not source['clock'] <= issued <= source['clock']+self._source_age or not issued < expires <= issued+2:
            raise ValueError('proposal source/issue/expiry invalid')
        fingerprint = proposal_fingerprint(proposal)
        old = self._leases.get(sequence)
        if old is not None:
            if fingerprint != old.proposal_sha256:
                raise ValueError('cached proposal was mutated or renewed')
            lease = old
        else:
            target = (proposal.get('execution') or {}).get('fireTarget')
            if target is not None and (not isinstance(target, str) or not target):
                raise ValueError('proposal target must be an explicit string or null')
            side = (proposal.get('tactical') or {}).get('side')
            if side is not None and (type(side) is not int or side not in (-1, 1)):
                raise ValueError('invalid committed firing side')
            vetoes = proposal.get('integrationVetoes')
            if not isinstance(vetoes, list) or any(not isinstance(v, str) for v in vetoes):
                raise ValueError('explicit integration vetoes required')
            effective_expiry = min(expires, source['clock']+self._proposal_age)
            deadline = min(self._deadline, source['received']+effective_expiry-source['clock']-source['age'])
            lease = TrainingLease(capture, battle_id, sequence, source['clock'], issued, expires,
                                  effective_expiry, deadline, fingerprint, target, side, tuple(vetoes))
            self._leases[sequence] = lease
        self._check_lease(lease, now_game, now_monotonic)
        return lease

    def _check_lease(self, lease, now_game, now_monotonic):
        if not isinstance(lease, TrainingLease) or self._leases.get(lease.source_sequence) is not lease:
            raise ValueError('lease does not belong to this training scope')
        if not now_game>=lease.issued_at:
            raise ValueError('original foundation proposal expired or future')
        if now_game>lease.effective_expires_at or now_monotonic>lease.deadline_monotonic:
            # The deadline can pass between current() and an actuator tick.
            # Reject the input, then use the normal fresh-observation path.
            raise ObservationExpired('original foundation proposal expired or future')

    def check(self, lease, world, frame, *, action, now_game, now_monotonic, fire_mode=None,consumable_name=None):
        self.observe(world, frame, now_game=now_game, now_monotonic=now_monotonic)
        self._check_lease(lease, now_game, now_monotonic)
        if action not in self._actions:
            raise ValueError('action outside training scope')
        if action == 'fire':
            if fire_mode not in self._modes:
                raise ValueError('fire mode outside training scope')
            if lease.target_id is None:
                raise ValueError('foundation main-fire hold cannot authorize fire')
        elif fire_mode is not None:
            raise ValueError('fire mode on non-fire action')
        elif action=='main_fire_mode' and lease.target_id is None:
            raise ValueError('main mode requires an active target')
        if action=='consumable':
            if consumable_name not in self.allowed_consumables:
                raise ValueError('consumable name outside training scope')
        elif consumable_name is not None:raise ValueError('consumable name on another input action')
        return lease

    def reserve(self, request_id, lease, world, frame, *, action, now_game, now_monotonic, fire_mode=None,consumable_name=None):
        """Reserve before IO; duplicate attempts and partial outcomes consume it."""
        self.check(lease, world, frame, action=action, now_game=now_game,
                   now_monotonic=now_monotonic, fire_mode=fire_mode,consumable_name=consumable_name)
        if action not in ('navigation', 'fire', 'secondary_lock', 'consumable', 'torpedo_trial','main_he','depth_charge','main_fire_mode'):
            raise ValueError('only navigation/fire/secondary priority actions consume this budget')
        if not isinstance(request_id, str) or not request_id or request_id in self._requests:
            raise ValueError('unique training input request required')
        charge = {'navigation_inputs': int(action == 'navigation'), 'fire_events': int(action == 'fire'),
                  'physical_clicks': (2 if fire_mode == 'salvo' else 1) if action == 'fire' else 0,
                  'secondary_locks': int(action == 'secondary_lock')}
        if action=='torpedo_trial':
            charge['torpedo_clicks']=1
        if action=='depth_charge':
            charge['depth_charge_keys']=1
        if action=='main_he':
            charge['main_he_keys']=1
        if action=='main_fire_mode':
            charge['main_mode_keys']=1
        if any(self._used[k]+charge[k] > self._limits[k] for k in charge):
            raise ValueError('training input budget exhausted')
        if action=='consumable' and self._consumable_used[consumable_name]>=self._consumable_limits[consumable_name]:
            raise ValueError('named consumable budget exhausted')
        self._requests.add(request_id)
        for key, value in charge.items():
            self._used[key] += value
        if action=='consumable':self._consumable_used[consumable_name]+=1
        return {'request_id': request_id, 'action': action, 'fire_mode': fire_mode,
                'source_sequence': lease.source_sequence, 'observed_sequence': world.sequence,
                'charged': charge, 'consumable_name':consumable_name,
                'charged_consumable':{consumable_name:1} if action=='consumable' else {},'input_confirmed': False}
