# -*- coding: utf-8 -*-
"""Read-only ModsAPI port state. No commands, screenshots or account data."""
API_VERSION = 'API_v1.0'
MOD_NAME = 'PortObserver'
import datetime


def stamp():
    return (utils.timeNowUTC() - datetime.datetime(1970, 1, 1)).total_seconds()


def scalar(value):
    if value is None or isinstance(value, (bool, int, long)):
        return value
    if isinstance(value, float) and -1000000000000.0 < value < 1000000000000.0:
        return value
    if isinstance(value, (str, unicode)) and len(value) <= 80:
        return value
    return {'unsupported': type(value).__name__}


def extract(component, keys):
    result = {}
    for key in keys:
        try:
            result[key] = scalar(getattr(component, key))
        except Exception:
            result[key] = {'unreadable': True}
    return result


def summary(component, key, top=False):
    try:
        seq = getattr(component, key)
        if seq is None:
            return {'absent': True}
        row = {'count': len(seq)}
        if top and len(seq):
            row['top'] = scalar(seq[len(seq)-1])
        return row
    except Exception:
        return {'unreadable': True}


def port_api():
    """Record public method names only. Never invoke a discovered method."""
    methods = {}
    for name, lookup in (('dock', lambda: dock), ('ui', lambda: ui), ('events', lambda: events),
                         ('flash', lambda: flash), ('dataHub', lambda: dataHub), ('battle', lambda: battle)):
        try:
            module = lookup()
            names = [k for k in dir(module) if not k.startswith('_') and len(k) < 96]
            methods[name] = sorted(k for k in names if callable(getattr(module, k, None)))[:128]
        except Exception:
            methods[name] = None
    return methods


def port_routes(hub, cc):
    """Only retain known screen flags, never the full navigation tree."""
    try:
        key = cc.route
        entities = hub.getEntityCollections('route')
        if entities is None:
            return {'state': 'unavailable'}
        if len(entities) > 512:
            return {'state': 'overflow'}
        flags = {}
        for entity in entities:
            route = entity[key]
            name = route.name
            if name not in ('balancer', 'port', 'main', 'ship_preview', 'default_ship_preview',
                            'collection_preview', 'custom_ship_preview', 'research', 'management',
                            'exterior', 'profile', 'barge', 'battle_type_chooser_show', 'battle_type_chooser_hide'):
                continue
            if name in flags:
                return {'state': 'ambiguous'}
            value = route.isActive
            flags[name] = value if type(value) is bool else None
        return {'state': 'observed' if flags else 'empty', 'flags': flags}
    except Exception:
        return {'state': 'unavailable'}


def port_inventory(hub, cc):
    # Read only the supported identities and the mode descriptors.
    out = {}
    try:
        entities = hub.getEntityCollections('ownShip')
        if entities is not None and 0 < len(entities) <= 4096:
            ships = []
            for entity in entities:
                ship = entity[cc.ship].id
                if ship in (4074714928, 3319740208, 4284429648, 3760109296, 3676223216, 3539908432,
                            4276041040, 4274992464, 4277057328, 4276008752, 4274960176, 4284397360,
                            4077860656, 4076812080, 4075763504, 4179507024, 3445503824, 3435018064,
                            4074649424, 3550361328, 4179506640, 3864933840,
                            4078909232, 4278105904):
                    ships.append(dict(id=ship, locked=scalar(entity[cc.ownShip].isLocked)))
            out['ships'] = ships
    except Exception:
        pass
    try:
        entities = hub.getEntityCollections('battleType')
        if entities is not None and 0 < len(entities) <= 32:
            modes = []
            for entity in entities:
                part = entity[cc.battleType]
                mode = extract(part, ('type','battleTypeGameParamId','status'))
                if mode.get('type') == 'EventBattle':
                    try:
                        mode['event'] = scalar(entity[cc.eventBattleState].name)
                    except Exception:
                        pass
                modes.append(mode)
            out['modes'] = modes
    except Exception:
        pass
    return out


def daily_boxes(hub, cc):
    # One entity owns the three cumulative XP thresholds and today's count.
    # An unopened inventory is not evidence of eligibility.
    try:
        entities = hub.getEntityCollections('lootboxConfigComponent')
        if entities is None or len(entities) != 1:
            return {'state': 'unavailable'}
        entity = entities[0]
        config = entity[cc.lootboxConfigComponent]
        storage = entity[cc.lootboxStorageComponent]
        row = extract(storage, ('lootExp', 'boughtToday', 'dropAt', 'inStorage', 'chosenBoxType'))
        prices = config.prices
        if not 0 < len(prices) <= 8:
            return {'state': 'invalid'}
        row.update(state='observed', prices=[scalar(v) for v in prices],
                   maxBought=scalar(config.maxBought))
    except Exception:
        return {'state': 'unavailable'}
    # Some builds instantiate the animation controller only on the barge.
    try:
        entries = hub.getEntityCollections('lootboxAnimationState')
        if entries is not None and len(entries) == 1:
            row['animation'] = extract(entries[0][cc.lootboxAnimationState], ('active', 'open'))
    except Exception:
        pass
    return row


def sample(hub, cc, terminal=False):
    out = {}
    # DefaultDock/ResultsScreen branch on division, the spectator dialog on
    # preBattle. Retain only empty/present, never members or player details.
    name = 'preBattle' if terminal else 'division'
    try:
        getattr(cc, name)
        group = hub.getEntityCollections(name)
        out[name] = 'unknown' if group is None else ('present' if len(group) else 'empty')
    except Exception:
        out[name] = 'unknown'
    if not terminal:
        out['port_routes'] = port_routes(hub, cc)
        out['inventory'] = port_inventory(hub, cc)
        out['daily_boxes'] = daily_boxes(hub, cc)
        # A positive preparing flag vetoes interpreting a route change as a
        # return to dock. Never collect player lists, counts, or queue times.
        try:
            rows = hub.getEntityCollections('balancerInfo')
            value = rows[0][cc.balancerInfo].isPreparingForBattle if rows and len(rows) == 1 else None
            out['preparing_for_battle'] = value if type(value) is bool else None
        except Exception:
            out['preparing_for_battle'] = None
    for name, keys in (
            ('loginProgress', ('isConnected', 'doneLoading')),
            ('shipSelection', ('currentShipId', 'isFitForBattleType')),
            ('battleType', ('selected', 'type', 'battleTypeGameParamId', 'status')),
            ('windowManager', ()), ('gamefaceGlobalState', ('gamefaceHasControl',)),
            ('webBrowserGlobalState', ('browserHasControl',)),
            ('surveyData', ('type', 'answered')), ('battleResultsStructured', ('shipId',)),
            ('continuousBattleEnter', ('warningReasons',)), ('stage', ('width', 'height', 'scale', 'widthNotScaled', 'heightNotScaled'))):
        if terminal and name not in ('windowManager', 'battleResultsStructured', 'continuousBattleEnter','stage',
                                     'surveyData', 'gamefaceGlobalState', 'webBrowserGlobalState'):
            continue
        entry = {}
        out[name] = entry
        try:
            key = getattr(cc, name)
        except Exception:
            entry['state'] = 'component_unavailable'
            continue
        try:
            entities = hub.getEntityCollections(name)
            if entities is None:
                entry['state'] = 'no_collection'
                continue
            count = len(entities)
            entry['count'] = count
            if not count:
                entry['state'] = 'empty'
                continue
            if count > (96 if name == 'battleType' else 8):
                entry['state'] = 'overflow'
                continue
            rows = []
            for entity in entities:
                part = entity[key]
                if name == 'battleType' and part.selected is False:
                    continue
                row = extract(part, keys)
                if name == 'surveyData':
                    # Match only the known post-battle dialog. Never persist
                    # its question text, possible answers or selected answer.
                    row['satisfaction_prompt'] = False
                    try:
                        question = part.question
                        if isinstance(question, str) and not isinstance(question, unicode):
                            question = question.decode('utf-8')
                        if isinstance(question, (str, unicode)) and len(question) <= 128:
                            row['satisfaction_prompt'] = (
                                u''.join(question.split()).rstrip(u'？?') == u'您对刚刚进行的这场战斗满意度如何')
                    except Exception:
                        pass
                if name == 'loginProgress':
                    # A numeric 0/1 compares equal to False/True in Python.
                    # Never suppress a later typed login change as a duplicate.
                    for key_name in keys:
                        if type(row[key_name]) is not bool:
                            row[key_name] = None
                if name == 'windowManager':
                    row['windows'] = summary(part, 'windowQueue', True)
                if name == 'battleType':
                    row['denials'] = summary(part, 'fightButtonReasons')
                rows.append(row)
            entry.update(state='observed', rows=rows)
        except Exception as error:
            entry['state'] = 'read_failed'
            entry['error_type'] = type(error).__name__
    return out


def own_lifecycle(hub, cc):
    # Only the current player. No visible entity list or position sampling.
    try:
        avatar = hub.getSingleEntity('playerAvatar')
        alive = scalar(avatar[cc.health].isAlive)
    except Exception:
        return {'alive': None, 'respawn': None}
    try:
        respawn = scalar(avatar[cc.playerAvatar].timeToRespawn)
    except Exception:
        respawn = None
    return {'alive': alive, 'respawn': respawn}


def single_row(fields, name):
    entry = fields.get(name, {})
    rows = entry.get('rows', [])
    if entry.get('state') == 'observed' and entry.get('count') == 1 and len(rows) == 1:
        return rows[0]
    return {}


class Observer(object):
    def __init__(self):
        self.session = stamp()
        self.path = utils.getModDir().replace('\\', '/').rstrip('/') + '/port-observation.json'
        self.seq = 0
        self.battle = False
        self.serial = 0
        self.ended = False
        self.transitions = []
        self.next_at = 0.
        self.last = None
        self.history = []
        self.incidents = []
        self.connected = None
        self.survey = None
        self.last_disconnect_seq = 0
        self.ui_events = []
        self.event_count = 0
        self.sfm = False
        self.methods = {}
        self.alive = True
        if utils.isFile(utils.getModDir().replace('\\', '/').rstrip('/') + '/diagnostics.enabled'):
            try:
                self.methods = port_api()
            except Exception:
                pass
            try:
                events.onSFMEvent(self.on_ui_event)
                self.sfm = True
            except Exception:
                pass
        self.handle = callbacks.perTick(self.tick)
        events.onBattleShown(self.enter)
        events.onBattleQuit(self.leave)
        try:
            events.onBattleEnd(self.finish)
        except Exception:
            pass

    def transition(self, kind):
        self.transitions = (self.transitions + [dict(kind=kind, serial=self.serial, at=stamp())])[-12:]
        self.next_at = 0.

    def incident(self, kind, at):
        # Session-local evidence only. No window text, question, answer or identifiers.
        self.incidents = (self.incidents + [dict(kind=kind, seq=self.seq, at=at,
                                                serial=self.serial, in_battle=self.battle)])[-8:]

    def note_changes(self, fields, at):
        login = single_row(fields, 'loginProgress')
        if login.get('isConnected') is True and login.get('doneLoading') is True:
            if self.connected is False:
                self.incident('connection_restored', at)
            self.connected = True
        elif login.get('isConnected') is False and self.connected is True:
            self.connected = False
            self.last_disconnect_seq = self.seq
            self.incident('connection_lost', at)
        survey = fields.get('surveyData', {})
        top = single_row(fields, 'windowManager').get('windows', {}).get('top')
        if top == 'InGameSurveyWindow':
            kind = 'survey_window'
        elif survey.get('state') == 'observed' and survey.get('count', 0) > 0:
            kind = 'survey_entity_only'
        elif (survey.get('state') == 'empty' and survey.get('count') == 0
              and isinstance(top, (str, unicode)) and top):
            kind = None
        else:
            return
        if kind != self.survey:
            self.survey = kind
            self.incident(kind or 'survey_clear', at)

    def on_ui_event(self, name, *args):
        # Do not inspect event payloads, controls, chat, or key presses.
        if not self.alive or self.battle or not isinstance(name, (str, unicode)):
            return
        self.event_count += 1
        if len(name) > 64 or not name.replace('_', '').isalnum():
            return
        low = name.lower()
        if not any(word in low for word in ('port', 'survey', 'window', 'dock', 'battle',
                                           'balancer', 'queue', 'login', 'matchmaking')):
            return
        self.ui_events = (self.ui_events + [dict(name=name, at=stamp())])[-16:]

    def enter(self, *args):
        if not self.alive or (self.battle and not self.ended):
            return
        self.last = None
        self.history = []
        self.survey = None
        self.battle = True
        self.serial += 1
        self.ended = False
        self.transition('shown')

    def finish(self, *args):
        if self.alive and self.battle and not self.ended:
            self.ended = True
            self.transition('end')

    def leave(self, *args):
        if not self.alive or not self.battle:
            return
        self.battle = False
        self.transition('quit')

    def tick(self, *args):
        if not self.alive:
            return
        now = utils.getTimeFromGameStart()
        if now < self.next_at:
            return
        self.next_at = now + .5
        try:
            if self.battle:
                own = own_lifecycle(dataHub, constants.UiComponents)
                snapshot = dict(battle=True, own=own, ended=self.ended)
                if self.ended or own['alive'] is False:
                    snapshot.update(sample(dataHub, constants.UiComponents, True))
                else:
                    self.next_at = now + 1.
                    # Keep the shown event fresh while the host is returning
                    # from the previous menu. No frame-by-frame battle scan.
                    if snapshot == self.last and self.transitions and stamp()-self.transitions[-1]['at']>30.:
                        return
            else:
                snapshot = sample(dataHub, constants.UiComponents)
                try:
                    snapshot['active_ship'] = scalar(dock.getActiveShipId())
                except Exception:
                    snapshot['active_ship'] = {'unreadable': True}
            at = stamp()
            self.seq += 1
            if snapshot != self.last:
                if not self.battle or 'surveyData' in snapshot:
                    self.note_changes(snapshot, at)
                self.history = (self.history + [dict(at=at, seq=self.seq, fields=snapshot)])[-8:]
                self.last = snapshot
            payload = dict(schema=1, session=self.session, at=at, seq=self.seq, in_battle=self.battle,
                           battle_serial=self.serial, transitions=self.transitions,
                           changes=self.history, read_only=True, public_methods=self.methods,
                           sfm_subscribed=self.sfm, sfm_count=self.event_count, ui_events=self.ui_events)
            if self.last_disconnect_seq:
                payload['last_disconnect_seq'] = self.last_disconnect_seq
            if self.incidents:
                payload['ui_incidents'] = self.incidents
            encoded = utils.jsonEncode(payload)
            # The host reads at most 64 KiB. Drop optional evidence before
            # trimming the oldest changes, never truncate the active record.
            while len(encoded.encode('utf-8') if isinstance(encoded, unicode) else encoded) > 65536:
                if 'ui_incidents' in payload:
                    del payload['ui_incidents']
                elif len(payload['changes']) > 1:
                    payload['changes'] = payload['changes'][1:]
                else:
                    break
                encoded = utils.jsonEncode(payload)
            handle = open(self.path, 'w')
            try:
                handle.write(encoded)
            finally:
                handle.close()
        except Exception:
            self.next_at = now + 5.


instance = Observer()


def onDel(_instance=instance):
    _instance.alive = False
    callbacks.cancel(_instance.handle)
