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
        self.in_battle = False
        self.battle_seq = 0
        self.error = None
        self.last_write = -1.0
        self.external = False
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
        self._quit = self.guarded(self.battle_quit)
        for register, handler in ((None if self.external and not self.keys else getattr(events, 'onUserPrefsChanged', None), self._prefs),
                                  (getattr(events, 'onBattleShown', None), self._shown),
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
        count = settings.get('count')
        if (settings.get('schema') != 1 or type(count) is not int or not 0 <= count <= 999
                or any(type(settings.get(k)) is not bool for k in ('login_start','exit_when_done','guard'))):
            raise ValueError('invalid external settings')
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
        return (settings['login_start'],settings['exit_when_done'],settings['guard'],count,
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
        if self.external:
            prefs = self.external_prefs()
            if prefs != self.prefs:
                self.prefs = prefs
                self.seq += 1
                self.write()
            return
        entity = dataHub.getSingleEntity('userPrefs')
        section = None
        if entity:
            section = entity[self.cc.userPrefs].userPrefs.get(SECTION)
        if not isinstance(section, dict):
            section = {}
        def number(key, default):
            try:
                return int(section.get(key, default))
            except Exception:
                return default
        prefs = (section.get('gtxap_login') == 1, section.get('gtxap_exit') == 1, section.get('gtxap_guard') != 0,
                 max(0, min(999, number('gtxap_count', 0))), number('gtxap_run', 0), number('gtxap_halt', 0))
        if prefs != self.prefs:
            self.prefs = prefs
            self.seq += 1
            self.write()

    def battle_shown(self, *args):
        self.in_battle = True
        self.battle_seq += 1
        self.seq += 1
        self.write()

    def battle_quit(self, *args):
        self.in_battle = False
        self.seq += 1
        self.write()

    def tick(self, *args):
        now = utils.getTimeFromGameStart()
        if self.wait_release is not None and now >= self.release_limit:
            self.wait_release = None
            self.write()
        if self.deadline and now >= self.deadline:
            self.deadline = 0
            self.write()
            self.show_binding()
        if self.last_write < 0 or now - self.last_write >= (0.5 if self.external and not self.in_battle else HEARTBEAT) or now < self.last_write:
            previous = self.seq
            self.read_prefs()
            if self.seq == previous:
                self.write()
            if self.keys:
                self.show_binding((self.binding_data or {}).get('error', u''))
            if self.external:
                return
            try:
                self.publish()
            except Exception as exc:
                self.error = 'publish: ' + str(exc)

    def read_daemon(self):
        path = self.root + '/auto-task-daemon.json'
        if not utils.isFile(path):
            return None
        handle = open(path, 'rb')
        try:
            raw = handle.read(65536)
        finally:
            handle.close()
        state = utils.jsonDecode(raw)
        if not isinstance(state, dict) or abs(epoch() - float(state.get('at') or 0)) > 10:
            return None
        return state

    def publish(self):
        daemon = self.read_daemon() or {}
        data = {'toggleKey': self.keys[self.saved][1] if self.keys else 'Insert',
                'status': daemon.get('status') or u'值守进程未运行', 'running': bool(daemon.get('running')),
                'completed': int(daemon.get('completed') or 0), 'online': bool(daemon), 'nonce': self.nonce}
        if self.entity is None or not ui.hasComponent(self.entity, self.cc.mods_DataComponent):
            # The port/battle transition can discard UI entities; recreate ours.
            self.entity = ui.createUiElement()
            ui.addDataComponentWithId(self.entity, 'autotask.state', data)
            self.published = data
        elif data != self.published:
            ui.updateUiElementData(self.entity, data)
            self.published = data

    def write(self):
        self.last_write = utils.getTimeFromGameStart()
        login, exit_done, guard, count, run, halt = self.prefs or (False, False, True, 0, 0, 0)
        state = {'schema': 3, 'login_start': login, 'exit_when_done': exit_done, 'guard': guard, 'count': count,
                 'toggle_vk': self.saved, 'key_capture': bool(self.deadline) or self.wait_release is not None,
                 'control_mode': 'external' if self.external else 'internal',
                 'run_token': run, 'halt_token': halt, 'uptime': utils.getTimeFromGameStart(),
                 'in_battle': self.in_battle, 'battle_seq': self.battle_seq,
                 'session': self.session, 'seq': self.seq, 'at': epoch(), 'error': self.error}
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
