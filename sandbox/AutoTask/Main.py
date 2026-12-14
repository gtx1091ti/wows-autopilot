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
        self._prefs = self.guarded(self.read_prefs)
        self._tick = self.guarded(self.tick)
        self._shown = self.guarded(self.battle_shown)
        self._quit = self.guarded(self.battle_quit)
        for register, handler in ((None if self.external else getattr(events, 'onUserPrefsChanged', None), self._prefs),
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

    def read_prefs(self, *args):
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
        if self.last_write < 0 or now - self.last_write >= (0.5 if self.external and not self.in_battle else HEARTBEAT) or now < self.last_write:
            previous = self.seq
            self.read_prefs()
            if self.seq == previous:
                self.write()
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
        data = {'status': daemon.get('status') or u'值守进程未运行', 'running': bool(daemon.get('running')),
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
