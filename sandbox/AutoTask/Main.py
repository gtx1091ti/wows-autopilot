# -*- coding: utf-8 -*-
# AutoTask (feedback.md 40): mirror the port "自动任务" window settings (native user preferences
# in chatBoxWidth.gtxap_*) and the port/battle phase into auto-task.json for the guest daemon,
# and publish the daemon's status (auto-task-daemon.json) as the 'autotask.state' UI data
# entity. No input, no hooks.
API_VERSION = 'API_v1.0'
MOD_NAME = 'AutoTask'
import datetime

SECTION = 'chatBoxWidth'
HEARTBEAT = 2.0
# Mirrors ship_identity.SHIP_CHOICES. Preserve the persisted 0/1/2 choices.
SHIP_CHOICES = (None,4074714928,3319740208,4284429648,3760109296,3676223216,3539908432,
                None,4179507024,4276041040,4274992464,4277057328,4276008752,4274960176,4284397360,
                4077860656,4076812080,4075763504,3445503824,3435018064,
                4074649424,3550361328,4179506640,3864933840)


# Slot 3 has always meant "any". Ranks are per mode, not global.
SLOT_CHOICES = (1, 2, 0, 3, 4, 5, 6, None, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23)
COOP_ONLY = (4179507024, 3445503824, 3435018064)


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


def ship_commands(collection, cc, labels):
    # The command, rather than the text or the position in Settings, is
    # the binding identity. Preserve each alternate index and its context.
    commands = {}
    wanted = set(SHIP_COMMANDS)
    for e in collection('commandMappingCommandName'):
        name = e[cc.commandMappingCommandName].commandName
        if name in wanted:
            if name in commands:
                commands[name] = None
            else:
                commands[name] = e
    keys = dict((e.id, e[cc.commandMappingKey]) for e in collection('commandMappingKey'))
    rows = {}
    for name, e in commands.items():
        if e is None:
            continue
        slots = []
        for index, entity_id in enumerate(e[cc.commandKeyList].list):
            if index >= 2:
                break
            if entity_id in keys:
                k = keys[entity_id]
                slots.append([index, k.keyId, labels.get(k.keyId), k.mods, k.context])
        rows[name] = slots
    return dict(schema=1, state='observed' if commands else 'unavailable', commands=rows)


def daily_schedule(section, choice, count):
    if 'gtxap_plan_first' not in section:
        if type(choice) is not int or choice not in SLOT_CHOICES or SHIP_CHOICES[choice] in COOP_ONLY:
            return []
        return [{'mode': 1, 'ship_choice': choice, 'count': count}]
    first = section['gtxap_plan_first']
    if type(first) not in (int, float) or first not in (1, 2):
        return []
    cards = []
    for m in (int(first), 3-int(first)):
        ordered = []
        for slot, ship in enumerate(SLOT_CHOICES, 1):
            code = section.get('gtxap_plan_c%d%d' % (m, slot), 0)
            if ship is None:
                if code:
                    return []
                continue
            if type(code) not in (int, float) or not 0 <= code < (len(SLOT_CHOICES)-SLOT_CHOICES.count(None)+1)*1000 or code != int(code):
                return []
            if code:
                rank, amount = divmod(int(code), 1000)
                if not rank or not amount or (m != 2 and SHIP_CHOICES[ship] in COOP_ONLY):
                    return []
                ordered.append((rank, ship, amount))
        for expected, item in enumerate(sorted(ordered), 1):
            rank, ship, amount = item
            if rank != expected:
                return []
            cards.append({'mode': m, 'ship_choice': ship, 'count': amount})
    return cards


def epoch():
    return (utils.timeNowUTC() - datetime.datetime(1970, 1, 1)).total_seconds()


class AutoTask(object):
    def __init__(self):
        self.root = utils.getModDir().replace('\\', '/').rstrip('/')
        self.alive = [1]
        self.cc = constants.UiComponents
        self.session = str(utils.timeNowUTC())
        # Per-session token: the port window is open only while gtxap_open equals it, so a window
        # left open (or a pref left at 1) never reappears on the next login.
        self.nonce = int(epoch()) % 900000 + 1
        self.seq = 0
        self.prefs = None
        self.logged_run = None
        self.panel_requested = False
        self.panel_seq = 0
        self.daemon_read_error = None
        self.last_start_error = None
        self.in_battle = False
        self.battle_seq = 0
        self.battle_ended = False
        self.error = None
        self.last_write = -1.0
        self.account = None
        self.external = False
        self.ship_choice = 0
        self.daily_plan = []
        self.collect_containers = False
        self.container_type = 3
        self.barge_visit = None
        self.daily_check_at = 0.
        self.barge_sent = None
        self.barge_started = 0
        self.daily_bridge = False
        support = self.root + '/container-support.json'
        try:
            if utils.isFile(support):
                record = self.read_local(support)
                self.daily_bridge = record.get('schema') == 1 and record.get('available') is True
        except Exception:
            pass
        self.prefs_ready = False
        self.selection_clear = False
        self.selection_entity = None
        self.queue_receipt = None
        self.focus_receipt = None
        self.release_focus_at = None
        self.next_request = self.last_request = 0
        self.request = None
        self.external_run = 0
        self.external_halt = 0
        mode_path = self.root + '/control-mode.json'
        if getattr(utils, 'isFile', lambda path: False)(mode_path):
            config = self.read_local(mode_path)
            if config.get('schema') != 1 or config.get('mode') not in ('external','internal'):
                raise ValueError('invalid task control mode')
            self.external = config['mode'] == 'external'
        self.entity = None
        self.published = None
        self.load_keys()
        self._prefs = self.guarded(self.read_prefs)
        self._tick = self.guarded(self.tick)
        self._shown = self.guarded(self.battle_shown)
        self._ended = self.guarded(self.battle_end)
        self._quit = self.guarded(self.battle_quit)
        for register, handler in ((None if self.external and not self.keys else getattr(events, 'onUserPrefsChanged', None), self._prefs),
                                  (getattr(events, 'onBattleShown', None), self._shown),
                                  (getattr(events, 'onBattleEnd', None), self._ended),
                                  (getattr(events, 'onBattleQuit', None), self._quit)):
            try:
                if register:
                    register(handler)
            except Exception as exc:
                self.error = 'event registration: ' + str(exc)
        self.handle = callbacks.perTick(self._tick)
        self._prefs()

    def guarded(self, function):
        alive = self.alive

        def invoke(*args, **kwargs):
            if not alive[0]:
                return
            try:
                return function(*args, **kwargs)
            except Exception as exc:
                self.error = str(exc)
                if not self.in_battle and self.last_start_error != type(exc).__name__:
                    self.last_start_error = type(exc).__name__
                    self.start_receipt('mod_error', self.last_start_error)
        return invoke

    def read_local(self, path):
        handle = open(path, 'rb')
        try:
            raw = handle.read(4097)
        finally:
            handle.close()
        if len(raw) > 4096:
            raise ValueError('task settings too large')
        data = utils.jsonDecode(raw)
        if not isinstance(data,dict):
            raise ValueError('invalid task settings')
        return data

    def external_prefs(self):
        path = self.root + '/external-task.json'
        settings = {'schema':1,'count':1,'guard':True,'login_start':False,'exit_when_done':False}
        if utils.isFile(path):
            settings = self.read_local(path)
        kind = settings.get('container_type')
        valid = type(kind) is int and 1 <= kind <= 4
        self.collect_containers = valid and settings.get('collect_containers') is True
        self.container_type = kind if valid else 3
        count = settings.get('count')
        if (settings.get('schema') != 1 or type(count) is not int or not 0 <= count <= 999
                or any(type(settings.get(k)) is not bool for k in ('login_start','exit_when_done','guard'))):
            raise ValueError('invalid external settings')
        self.ship_choice = int(settings.get('ship_choice',0))
        self.daily_plan = settings.get('daily_plan', [{'mode':1, 'ship_choice':self.ship_choice, 'count':max(1,count)}])
        # Do not turn an obsolete preferred ship into a wildcard. A stop
        # request must still work when an old configuration is present.
        if (self.ship_choice not in SLOT_CHOICES or not isinstance(self.daily_plan,list)
                or len(self.daily_plan)>2*(len(SLOT_CHOICES)-SLOT_CHOICES.count(None))-len(COOP_ONLY)
                or any(not isinstance(card,dict) or type(card.get('ship_choice')) is not int
                       or card['ship_choice'] not in SLOT_CHOICES
                       or type(card.get('mode')) is not int or card['mode'] not in (1,2)
                       or (card['mode'] != 2 and SHIP_CHOICES[card['ship_choice']] in COOP_ONLY)
                       for card in self.daily_plan)):
            self.daily_plan = []
        self.prefs_ready = True
        action = settings.get('action')
        at = settings.get('at')
        if (action in ('start','stop') and settings.get('session') == self.session
                and type(at) in (int,float) and 0 <= epoch()-at <= 10
                and (self.request is None or at > self.request)):
            self.request = at
            if action == 'stop':
                self.external_halt += 1
            elif not self.in_battle and settings.get('battle_seq') == self.battle_seq:
                self.external_run += 1
        return (settings['login_start'],settings['exit_when_done'],settings['guard'],max(1,count),
                self.external_run,self.external_halt)

    def load_keys(self):
        # Optional on earlier installations. Only register a listener when the
        # settings row has been installed. No raw keystrokes leave the client.
        self.keys = {}
        self.saved = self.draft = 45
        self.edit_token = None
        self.binding_entity = self.binding_data = None
        self.deadline = 0
        self.wait_release = None
        config = self.root + '/operator-keys.json'
        if not getattr(utils, 'isFile', lambda path: False)(config):
            return
        try:
            import Keys
            self.engine_keys = Keys
            catalog = self.read_local(config)
            self.keys = dict((int(k), v) for k, v in catalog.items() if k.isdigit())
            self.key_event = self.guarded(self.on_key)
            events.onKeyEvent(self.key_event)
        except Exception as exc:
            self.keys = {}
            self.error = 'key settings: ' + str(exc)

    def binding_prefs(self):
        if not self.keys:
            return
        try:
            saved = int(ui.getUserPrefs(SECTION, 'gtxap_key', 45) or 45)
            token = int(ui.getUserPrefs(SECTION, 'gtxap_edit', 0) or 0)
        except Exception:
            return
        if saved not in self.keys:
            saved = 45
        changed = self.saved != saved
        if changed:
            self.saved = self.draft = saved
            self.deadline = 0
        if token != self.edit_token:
            # A persisted click from a previously closed client must not arm capture.
            initial = self.edit_token is None
            self.edit_token = token
            self.deadline = utils.getTimeFromGameStart() + 10 if token > 0 and not initial else 0
            if token == 0:
                self.draft = self.saved
            changed = True
        if changed:
            self.show_binding()
            self.write()

    def show_binding(self, error=u''):
        try:
            self.publish_binding(error)
        except Exception as exc:
            # The settings page can be unavailable during scene transitions.
            self.binding_entity = None
            self.error = 'key display: ' + str(exc)

    def publish_binding(self, error):
        data = dict(token=self.edit_token or 0, saved=self.saved, draft=self.draft,
                    label=self.keys[self.draft][2], editing=bool(self.deadline), error=error)
        if self.binding_entity is None or not ui.hasComponent(self.binding_entity, self.cc.mods_DataComponent):
            self.binding_entity = ui.createUiElement()
            ui.addDataComponentWithId(self.binding_entity, 'autotask.binding', data)
        elif data != self.binding_data:
            ui.updateUiElementData(self.binding_entity, data)
        self.binding_data = data

    def occupied(self, code, fallback):
        try:
            mappings = dataHub.getEntityCollections('commandMappingKey')
            if mappings:
                for item in mappings:
                    mapping = item[self.cc.commandMappingKey]
                    if mapping.keyId == code and mapping.context != 'replay' and not mapping.mods:
                        return True
                return False
        except Exception:
            pass
        return fallback

    def on_key(self, event):
        if self.wait_release is not None and event.key == self.wait_release and event.isKeyUp():
            self.wait_release = None
            self.write()
        if not self.deadline or not event.isKeyDown():
            return
        keys = self.engine_keys
        code = event.key
        if code >= 256:
            return  # The click that opened the row is not a key assignment.
        error = u''
        if code == keys.KEY_ESCAPE or utils.getTimeFromGameStart() >= self.deadline:
            pass
        elif event.isShiftDown() or event.isCtrlDown() or event.isAltDown():
            error = u'请选择单个按键'
        else:
            vk = None
            for ident, entry in self.keys.items():
                if getattr(keys, 'KEY_' + entry[0], None) == code:
                    vk = ident
                    break
            if code == keys.KEY_DELETE:
                vk = 45
            if vk is None:
                error = u'该按键不可用，请重新选择'
            elif self.occupied(getattr(keys, 'KEY_' + self.keys[vk][0]), self.keys[vk][3]):
                error = u'该按键已被占用，请重新选择'
            else:
                self.draft = vk
        self.deadline = 0
        if code == getattr(keys, 'KEY_' + self.keys[self.saved][0], None):
            self.wait_release = code
            self.release_limit = utils.getTimeFromGameStart() + 3
        self.write()
        self.show_binding(error)

    def read_prefs(self, *args):
        self.binding_prefs()
        previous_choice = self.ship_choice
        previous_plan = self.daily_plan
        previous_boxes = (self.collect_containers, self.container_type)
        if self.external:
            prefs = self.external_prefs()
            if prefs != self.prefs or previous_choice != self.ship_choice or previous_plan != self.daily_plan or previous_boxes != (self.collect_containers, self.container_type):
                self.prefs = prefs
                self.seq += 1
                self.write()
            return
        entity = dataHub.getSingleEntity('userPrefs')
        section = None
        if entity:
            section = entity[self.cc.userPrefs].userPrefs.get(SECTION)
            self.prefs_ready = True
        if not isinstance(section, dict):
            section = {}
        def number(key, default):
            try:
                return int(section.get(key, default))
            except Exception:
                return default
        opened = number('gtxap_open',0) == self.nonce
        changed = opened != self.panel_requested
        self.panel_requested = opened
        if changed and opened:
            self.panel_seq += 1
            self.start_receipt('panel_requested')
        kind = section.get('gtxap_plan_box')
        valid = type(kind) in (int, float) and kind in (1, 2, 3, 4)
        self.collect_containers = valid and section.get('gtxap_plan_collect') == 1
        self.container_type = int(kind) if valid else 3
        self.ship_choice = number('gtxap_ship',0)
        prefs = (section.get('gtxap_login') == 1, section.get('gtxap_exit') == 1, section.get('gtxap_guard') != 0,
                 max(1, min(999, number('gtxap_count', 1))), number('gtxap_run', 0), number('gtxap_halt', 0))
        self.daily_plan = daily_schedule(section, self.ship_choice, prefs[3])
        if changed or prefs != self.prefs or previous_choice != self.ship_choice or previous_plan != self.daily_plan or previous_boxes != (self.collect_containers, self.container_type):
            self.prefs = prefs
            self.seq += 1
            self.write()

    def battle_shown(self, *args):
        # Keep the same transition rule as PortObserver.enter. The client
        # can show the same unfinished match again after reconnecting.
        if self.in_battle and not self.battle_ended:
            return
        self.in_battle = True
        self.battle_ended = False
        self.battle_seq += 1
        self.seq += 1
        self.write()

    def battle_end(self, *args):
        if self.in_battle:
            self.battle_ended = True

    def battle_quit(self, *args):
        if not self.in_battle:
            return
        self.in_battle = False
        self.seq += 1
        self.write()

    def port_selection(self, now):
        # Release even if the caller exited, focus changed or the task stopped.
        # The native controller clears focus only if it still owns it.
        if self.release_focus_at is not None:
            if now >= self.release_focus_at:
                self.post_selection({'shipId': 0, 'modeId': 0, 'focusPhase': 2})
                self.release_focus_at = None
                self.focus_receipt['state'] = 'released'
                self.next_request = now + .15
                self.write()
            return
        # Single-use bounded selection requests.
        if self.in_battle or now < self.next_request or not hasattr(self.cc,'mods_DataComponent'):
            return
        self.next_request = now + .15
        # A fresh daily command can only be issued after the *final*
        # return. Never multiplex it with a ship or battle mode action.
        daily = None
        if self.collect_containers and self.daily_bridge and now >= self.daily_check_at:
            daily = self.daily_command()
            self.daily_check_at = now + (.15 if daily else .45)
        elif self.barge_sent is not None and self.collect_containers and now < self.daily_check_at:
            return
        if daily is not None:
            if daily != self.barge_sent:
                self.post_selection(daily)
                self.barge_sent = daily
            return
        self.barge_sent = None
        path = self.root + '/port-request.json'
        op = None
        if utils.isFile(path):
            req = self.read_local(path)
            issued = req.get('at')
            if (req.get('session') == self.session and req.get('serial') == self.battle_seq
                    and type(issued) in (float, int) and 0 <= epoch()-issued <= 2
                    and issued > self.last_request):
                self.last_request = issued
                if req.get('action') in ('queue','prepare_input'):
                    self.submit_battle(req)
                    return
                op = self.allowed_selection(req)
        if (op is None and self.selection_clear and self.selection_entity is not None
                and ui.hasComponent(self.selection_entity, self.cc.mods_DataComponent)):
            return
        self.post_selection(op or {'shipId': 0, 'modeId': 0})
        self.selection_clear = not op

    def post_selection(self, data):
        self.selection_clear = False
        # Add UI defaults to a copy. The daily command is also our
        # idempotence key and must remain byte-for-byte comparable.
        data = dict(data)
        data.setdefault('openDaily', 0)
        data.setdefault('openPort', 0)
        data.setdefault('joinBattle', 0)
        if self.selection_entity is None or not ui.hasComponent(self.selection_entity, self.cc.mods_DataComponent):
            self.selection_entity = ui.createUiElement()
            ui.addDataComponentWithId(self.selection_entity, 'autotask.selection', data)
        else:
            ui.updateUiElementData(self.selection_entity, data)

    def submit_battle(self, req):
        # This channel has exactly one fixed action. Never pass the caller's
        # action string or arbitrary parameters to the game UI.
        ticket = req.get('ticket')
        if (not isinstance(ticket, (str, type(u''))) or len(ticket) != 24
                or self.queue_receipt and self.queue_receipt.get('ticket') == ticket):
            return
        now = epoch()
        daemon = self.read_daemon()
        lease = (daemon or {}).get('dock_start')
        focus = req.get('action') == 'prepare_input'
        if focus and self.focus_receipt and self.focus_receipt['ticket'] == ticket:
            return
        if (self.release_focus_at is not None or req.get('action') not in ('queue','prepare_input')
                or type(req.get('at')) not in (int, float)
                or not 0 <= now-req['at'] <= 2
                or not isinstance(lease, dict) or lease.get('ticket') != ticket
                or daemon.get('session') != self.session or daemon.get('running') is not True
                or not 0 <= now-daemon['at'] <= 3 or self.in_battle
                or not self.prefs_ready or not self.prefs
                or lease.get('serial') != self.battle_seq or req.get('serial') != self.battle_seq
                or req.get('session') != self.session or lease.get('run') != self.prefs[4]
                or lease.get('halt') != self.prefs[5] or not isinstance(req.get('step'), dict)
                or lease.get('step') != req['step']):
            return
        if focus:
            # Validate the identical dock snapshot and lease, but never post
            # the resulting join command. The worker must still verify IME off.
            self.focus_receipt = {'ticket': ticket, 'state': 'rejected'}
            if (not self.panel_requested and not self.deadline and self.wait_release is None
                    and self.selection_entity is not None
                    and ui.hasComponent(self.selection_entity, self.cc.mods_DataComponent)
                    and self.allowed_selection(dict(req, action='queue')) is not None):
                self.release_focus_at = utils.getTimeFromGameStart() + .38
                self.post_selection({'shipId': 0, 'modeId': 0, 'focusPhase': 1})
                self.focus_receipt['state'] = 'requested'
            self.write()
            return
        # Once this ticket is consumed, neither a retained data component
        # nor a replayed file can start another battle.
        self.queue_receipt = {'ticket': ticket, 'state': 'rejected'}
        try:
            if (self.panel_requested or self.deadline or self.wait_release is not None
                    or self.selection_entity is None
                    or not ui.hasComponent(self.selection_entity, self.cc.mods_DataComponent)):
                return
            op = self.allowed_selection(req)
            if op is None:
                return
            self.queue_receipt['state'] = 'uncertain'
            self.post_selection(op)
            self.queue_receipt['state'] = 'dispatched'
        finally:
            self.write()

    def daily_command(self):
        daemon = self.read_daemon()
        if (not daemon or daemon.get('session') != self.session or daemon.get('running') is not True
                or self.in_battle or self.panel_requested or not self.prefs_ready or not self.prefs):
            return
        command = daemon.get('daily_collection')
        if not isinstance(command, dict):
            return
        now = epoch()
        visit, op = command.get('visit'), command.get('op')
        serial, kind = command.get('serial'), command.get('kind')
        expected, target = command.get('expected'), command.get('target')
        issued, reset = command.get('issued'), command.get('reset')
        if (not 0 <= now-daemon['at'] <= 1.6 or not visit or len(visit) != 24
                or type(serial) is not int or serial != self.battle_seq
                or command.get('run') != self.prefs[4] or command.get('halt') != self.prefs[5]
                or command.get('mode') != ('external' if self.external else 'internal')
                or op not in ('enter','claim','back') or type(kind) is not int or kind != self.container_type
                or type(expected) is not int or type(target) is not int or not 1 <= target <= 3
                or not 0 <= expected <= target
                or (op == 'back') != (expected == target)
                or type(issued) not in (int,float) or not 0 <= now-issued <= 40
                or type(reset) not in (int,float) or not now < reset):
            return
        cc = self.cc
        def one(name):
            rows = dataHub.getEntityCollections(name)
            if rows is not None and len(rows) == 1:
                return rows[0][getattr(cc, name)]
        login = one('loginProgress')
        windows = one('windowManager').windowQueue
        if (login.isConnected is not True or login.doneLoading is not True
                or not len(windows) or windows[len(windows)-1] != 'ChatNotificationsPanel'
                or one('gamefaceGlobalState').gamefaceHasControl is not False
                or len(dataHub.getEntityCollections('webBrowserGlobalState')) != 0
                or len(dataHub.getEntityCollections('division')) != 0):
            return
        surveys = dataHub.getEntityCollections('surveyData')
        if len(surveys) and not (command.get('closed_survey') is True and len(surveys) == 1
                and surveys[0][cc.surveyData].type == 'radio' and surveys[0][cc.surveyData].answered is False):
            return
        routes = {}
        for e in dataHub.getEntityCollections('route'):
            route = e[cc.route]
            if route.name in ('barge', 'port', 'main', 'balancer', 'research', 'ship_preview',
                              'default_ship_preview', 'collection_preview', 'custom_ship_preview',
                              'management', 'exterior', 'profile', 'battle_type_chooser_show',
                              'battle_type_chooser_hide'):
                if route.name in routes:
                    return
                routes[route.name] = route.isActive
        if any(routes.get(k) is not False for k in ('balancer','research','ship_preview',
                'default_ship_preview','collection_preview','custom_ship_preview','management',
                'exterior','profile','battle_type_chooser_show')):
            return
        on_barge = routes.get('barge') is True and routes.get('port') is False and routes.get('main') is False
        docked = (routes.get('port') is True and routes.get('main') is True
                  and routes.get('barge') is False and routes.get('battle_type_chooser_hide') is True)
        boxes = dataHub.getEntityCollections('lootboxConfigComponent')
        if len(boxes) != 1:
            return
        cfg = boxes[0][cc.lootboxConfigComponent]
        storage = boxes[0][cc.lootboxStorageComponent]
        if (storage.dropAt != reset or storage.boughtToday != expected or cfg.maxBought != 3
                or len(cfg.prices) != 3 or storage.lootExp < cfg.prices[target-1]):
            return
        key = (visit, serial, reset, kind, target)
        if op == 'enter' and docked:
            if self.barge_visit == key or issued <= self.barge_started:
                return
            self.barge_visit, self.barge_started = key, issued
            return {'shipId': 0, 'modeId': 0, 'openDaily': 1}
        if not on_barge or self.barge_visit != key:
            return
        # Expiry is in seconds, just like the original client dropAt.
        return {'shipId': 0, 'modeId': 0, 'openDaily': 0,
                'dailyOp': op, 'dailyVisit': visit, 'dailyIssued': float(issued),
                'dailyUntil': float(daemon['at'])+1.6, 'dailyExpected': expected,
                'dailyTarget': target, 'dailyKind': kind, 'dailyReset': reset}

    def allowed_selection(self, req):
        cc = self.cc
        def part(name):
            rows = dataHub.getEntityCollections(name)
            if rows is not None and len(rows)==1:
                return rows[0][getattr(cc,name)]
        windows = part('windowManager').windowQueue
        home = req.get('action') == 'port'
        surveys = dataHub.getEntityCollections('surveyData')
        # An open survey owns the top window. Its retained entity does not
        # cover the tabs, so it cannot block leaving another port page.
        if len(surveys) and not home:
            if (req.get('closed_survey') is not True or len(surveys)!=1
                    or surveys[0][cc.surveyData].type!='radio'
                    or surveys[0][cc.surveyData].answered is not False):
                return
        if (not len(windows) or windows[len(windows)-1] != 'ChatNotificationsPanel'
                or len(dataHub.getEntityCollections('division')) != 0
                or part('gamefaceGlobalState').gamefaceHasControl is not False):
            return
        # UI can change between the worker's final read and this tick.
        routes = {}
        for e in dataHub.getEntityCollections('route'):
            route=e[cc.route]
            routes[route.name]=route.isActive
        if home:
            # The same route as the client's own dock tab. Only its sibling
            # tabs keep the port route, separate 3D scenes do not.
            if (routes.get('port') is not True or routes.get('main') is not False
                    or any(routes.get(k) is not False for k in ('balancer','battle_type_chooser_show'))):
                return
            return {'shipId': 0, 'modeId': 0, 'openPort': 1}
        if (routes.get('port') is not True or routes.get('main') is not True
                or routes.get('battle_type_chooser_hide') is not True
                or any(routes.get(k) is not False for k in ('balancer','research','ship_preview',
                       'default_ship_preview','collection_preview','custom_ship_preview','management',
                       'exterior','profile','battle_type_chooser_show'))
                or len(dataHub.getEntityCollections('webBrowserGlobalState')) != 0):
            return
        current = part('shipSelection').currentShipId
        if current != req.get('from_ship') or dock.getActiveShipId() != current:
            return
        modes = [e[cc.battleType] for e in dataHub.getEntityCollections('battleType')]
        selected = [m for m in modes if m.selected is True]
        if (len(selected)!=1 or selected[0].battleTypeGameParamId != req.get('from_mode')
                or selected[0].type != req.get('from_type')):
            return
        step = req.get('step')
        if step is not None:
            if not isinstance(step,dict):
                return
            index = step.get('index')
            if type(index) is not int or not 0 <= index < len(self.daily_plan):
                return
            card = self.daily_plan[index]
            if any(card.get(k)!=step.get(k) for k in ('mode','ship_choice','count')):
                return
            choice = card['ship_choice']
            mode = card['mode']
        else:
            choice = self.ship_choice
            mode = 1
        if type(choice) is not int or choice not in SLOT_CHOICES or mode not in (1,2) or (mode != 2 and SHIP_CHOICES[choice] in COOP_ONLY):
            return
        kind, param = ('CooperativeBattle',0) if mode==2 else ('EventBattle',4266503088)
        choices = [m for m in modes if m.type == kind and m.battleTypeGameParamId == param]
        if len(choices)!=1:
            return
        # An unsupported dock ship can itself disable the mode. Allow only the
        # planned ship to replace it; every other request needs an open mode.
        disabled = choices[0].status != 0
        if req.get('action') == 'queue':
            login = part('loginProgress')
            active = choices[0]
            if (login.isConnected is not True or login.doneLoading is not True
                    or disabled or active.selected is not True or len(active.fightButtonReasons)
                    or part('shipSelection').isFitForBattleType is not True
                    or current not in SHIP_CHOICES[1:] or (current in COOP_ONLY and mode != 2)
                    or (choice and SHIP_CHOICES[choice] != current)):
                return
            owners = [e[cc.ownShip] for e in dataHub.getEntityCollections('ownShip')
                      if e[cc.ship].id == current]
            if (len(owners) != 1 or owners[0].isLocked is not False
                    or getattr(owners[0], 'isReady', None) is False):
                return
            # The UI additionally checks the same account transaction lock
            # as StartBattleButtonBig at the time it receives this pulse.
            return {'shipId': 0, 'modeId': 0, 'joinBattle': 1}
        if disabled and (req.get('action') != 'ship' or current and current in SHIP_CHOICES[1:]):
            return
        if req.get('action') == 'ship':
            ship = req.get('ship')
            preferred = SHIP_CHOICES[choice]
            if (not ship or ship not in SHIP_CHOICES[1:] or ship == current or (ship in COOP_ONLY and mode != 2) or
                    (preferred and ship!=preferred) or (choices[0].selected is not True and not disabled)):
                return
            for e in dataHub.getEntityCollections('ownShip'):
                if e[cc.ship].id == ship and e[cc.ownShip].isLocked is False:
                    return {'shipId': float(ship), 'modeId': 0}
        if req.get('action') == 'mode' and choices[0].selected is False:
            if mode==2:
                # 0 is reserved for an idle selection channel. The UI dispatch
                # converts -1 to CooperativeBattle with its real parameter 0.
                return {'shipId': 0, 'modeId': -1}
            if any(e[cc.battleType].battleTypeGameParamId==4266503088 and
                    e[cc.eventBattleState].name=='PCVE027' for e in dataHub.getEntityCollections('battleType')):
                return {'shipId': 0, 'modeId': float(choices[0].battleTypeGameParamId)}

    def tick(self, *args):
        now = utils.getTimeFromGameStart()
        try:
            self.port_selection(now)
        except Exception as exc:
            self.error = 'port selection: ' + str(exc)
        if self.wait_release is not None and now >= self.release_limit:
            self.wait_release = None
            self.write()
        if self.deadline and now >= self.deadline:
            self.deadline = 0
            self.write()
            self.show_binding()
        if self.last_write < 0 or now - self.last_write >= (0.5 if self.external and not self.in_battle else HEARTBEAT) or now < self.last_write:
            # The modal needs its session nonce even while prefs or the
            # task service are unavailable. Retry failed UI publication.
            if not self.external:
                try:
                    self.publish()
                except Exception as exc:
                    self.error = 'publish: ' + str(exc)
                    if self.last_start_error != 'publish':
                        self.last_start_error = 'publish'
                        self.start_receipt('panel_publish_failed', type(exc).__name__)
            previous = self.seq
            self.read_prefs()
            if self.seq == previous:
                self.write()
            if self.keys:
                self.show_binding((self.binding_data or {}).get('error', u''))

    def read_daemon(self):
        path = self.root + '/auto-task-daemon.json'
        if not utils.isFile(path):
            return None
        handle = open(path, 'rb')
        # A file reported by isFile may already have been replaced.
        # The game runtime can return no handle in this interval.
        if handle is None:
            return None
        try:
            raw = handle.read(65536)
        finally:
            handle.close()
        state = utils.jsonDecode(raw)
        if not isinstance(state, dict) or abs(epoch() - float(state.get('at') or 0)) > 10:
            return None
        if state.get('session', self.session) != self.session:
            return None
        return state

    def publish(self):
        try:
            daemon = self.read_daemon() or {}
            completed = int(daemon.get('completed') or 0)
            self.daemon_read_error = None
        except Exception as exc:
            daemon = {}
            completed = 0
            if self.daemon_read_error is None:
                self.daemon_read_error = type(exc).__name__
                self.start_receipt('daemon_read_failed', self.daemon_read_error)
        data = {'toggleKey': self.keys[self.saved][1] if self.keys else 'Insert',
                'status': daemon.get('status') or u'未连接值守服务', 'running': bool(daemon.get('running')),
                'startProblem': not daemon or bool(daemon.get('start_problem')),
                'completed': completed, 'online': bool(daemon), 'nonce': self.nonce}
        if self.entity is None or not ui.hasComponent(self.entity, self.cc.mods_DataComponent):
            # The port/battle transition can discard UI entities; recreate ours.
            self.entity = ui.createUiElement()
            ui.addDataComponentWithId(self.entity, 'autotask.state', data)
            self.published = data
        elif data != self.published:
            ui.updateUiElementData(self.entity, data)
            self.published = data

    def start_receipt(self, stage, reason=None):
        # A single local receipt survives a missing daemon or failed heartbeat.
        try:
            try:
                online = bool(self.read_daemon())
            except Exception:
                online = False
            data = dict(at=epoch(), stage=stage, reason=reason, seq=self.seq,
                        external=self.external, daemon_recent=online, ready=self.prefs_ready,
                        cards=len(self.daily_plan or []), battle_seq=self.battle_seq)
            payload = utils.jsonEncode(data)
            h = open(self.root + '/auto-task-start.json', 'w')
            try:
                h.write(payload)
            finally:
                h.close()
        except Exception:
            pass

    def read_controls(self):
        try:
            import Keys
            labels = getattr(self, 'control_key_labels', None)
            if not labels:
                labels = control_labels(Keys)
                self.control_key_labels = labels
            return ship_commands(dataHub.getEntityCollections, self.cc, labels)
        except Exception as exc:
            return dict(schema=1, state='unavailable', error=type(exc).__name__)

    def read_account(self):
        # Numeric id and server for the battle log only. No nickname or stats.
        # The port owns this entity, so a battle keeps the last port reading.
        found = None
        try:
            rows = dataHub.getEntityCollections('accountSelf') or []
            if len(rows) == 1:
                number = int(rows[0][self.cc.accountSimple].dbId)
                if number > 0:
                    found = {'id': number, 'realm': None}
                    found['realm'] = str(rows[0][self.cc.accountRealm].realm)
        except Exception:
            pass
        if found or not self.in_battle:
            self.account = found

    def write(self):
        self.last_write = utils.getTimeFromGameStart()
        self.read_account()
        login, exit_done, guard, count, run, halt = self.prefs or (False, False, True, 1, 0, 0)
        if self.logged_run != run:
            if self.logged_run is not None or (self.external and run):
                self.start_receipt('start_requested')
            self.logged_run = run
        state = {'schema': 3, 'login_start': login, 'exit_when_done': exit_done, 'guard': guard, 'count': count,
                 'toggle_vk': self.saved, 'key_capture': bool(self.deadline) or self.wait_release is not None,
                 'control_mode': 'external' if self.external else 'internal',
                 'prefs_ready': self.prefs_ready, 'ship_choice': self.ship_choice, 'native_selection': 1,
                 'native_queue': 1, 'queue_receipt': self.queue_receipt, 'focus_receipt': self.focus_receipt,
                 'panel_seq': self.panel_seq, 'panel_open': self.panel_requested,
                 'collect_containers': self.collect_containers, 'container_type': self.container_type,
                 'daily_bridge': int(self.daily_bridge),
                'daemon_read_error': self.daemon_read_error, 'daily_plan': self.daily_plan,
                 'run_token': run, 'halt_token': halt, 'uptime': utils.getTimeFromGameStart(),
                 'in_battle': self.in_battle, 'battle_seq': self.battle_seq, 'account': self.account,
                 'session': self.session, 'seq': self.seq, 'at': epoch(), 'error': self.error}
        state['battle_controls'] = self.read_controls()
        # Encode before truncating the live file. A failed conversion must not
        # remove the previous heartbeat while the reader is polling.
        payload = utils.jsonEncode(state)
        handle = open(self.root + '/auto-task.json', 'w')
        try:
            handle.write(payload)
        finally:
            handle.close()

    def close(self):
        self.alive[0] = 0
        try:
            callbacks.cancel(self.handle)
        except Exception:
            pass


instance = AutoTask()


def onDel(_instance=instance):
    _instance.close()
