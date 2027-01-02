"""The installed port module with the model port of test_research_duty. No client and no desktop."""
import datetime
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace as NS
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tests'))
sys.path.insert(0, str(ROOT/'sandbox/AutoTask'))
import AutoTaskResearch as R
from tests import test_external_tasks as external
from tests.test_research_duty import CC, Entity, Port, settings

START = datetime.datetime(2027, 1, 2, 12)
PLAN = [dict(mode=2, ship_choice=4, count=2)]


class DockPort(Port):
    def c_loginProgress(self): return [Entity(loginProgress=NS(isConnected=True, doneLoading=True))]
    def c_gamefaceGlobalState(self): return [Entity(gamefaceGlobalState=NS(gamefaceHasControl=False))]

    def getSingleEntity(self, name):
        return getattr(self, 'single_'+name, None)


class ResearchPort(TestCase):
    def load(self, port, mode='external', saved=None, prefs=None, **more):
        e = self.e = external.ExternalTasks()
        e.setUp()
        self.addCleanup(e.doCleanups)
        e.install(mode)
        self.port, self.now, self.sent, self.lease, self.turn = port, START, [], None, 0
        if prefs is not None:
            port.single_userPrefs = {'userPrefs': NS(userPrefs={'chatBoxWidth': prefs})}
        self.folder, self.entities = e.folder, {}
        if mode == 'external':
            self.save(saved, **more)
        ui = NS(createUiElement=lambda: object(), hasComponent=lambda *_: True,
                addDataComponentWithId=lambda _, name, data: self.show(name, data, _),
                updateUiElementData=lambda entity, data: self.show(None, data, entity), getUserPrefs=lambda *a: a[-1])
        utils = NS(getModDir=lambda: str(self.folder), isFile=lambda p: Path(p).is_file(), jsonEncode=json.dumps, jsonDecode=json.loads,
                   timeNowUTC=lambda: self.now, getTimeFromGameStart=lambda: (self.now-START).total_seconds())
        self.mod = runpy.run_path(str(self.folder/'Main.py'), init_globals=dict(
            utils=utils, ui=ui, constants=NS(UiComponents=CC()), dataHub=port, events=NS(onKeyEvent=lambda f: None,
            onBattleShown=lambda f: None, onBattleQuit=lambda f: None), callbacks=NS(perTick=lambda f: 1)))['instance']
        return self.mod

    def show(self, name, data, entity):
        names = self.entities
        name = names.setdefault(id(entity), name)
        setattr(self, name.replace('.', '_'), data)
        if name == 'autotask.command' and data['kind']:
            self.sent.append(data)
            self.port.run(data['host'], data['kind'], data['name'], data['args'])

    def save(self, raw, **more):
        request = dict(dict(schema=1, ship_choice=4, count=2, daily_plan=PLAN, guard=True, login_start=False, exit_when_done=False,
                            research=raw), **more)
        text = json.dumps(request)
        self.assertLess(len(text), 4096)       # the module reads no more
        (self.folder/'external-task.json').write_text(text)

    def service(self, stage=None, ticket='T'):
        self.lease = stage and dict(ticket=ticket, stage=stage, run=self.mod.prefs[4], halt=self.mod.prefs[5])

    def tick(self, seconds=.1):
        self.now += datetime.timedelta(seconds=seconds)
        card = dict(running=True, session=self.mod.session, at=(self.now-datetime.datetime(1970, 1, 1)).total_seconds(), status='')
        if self.lease: card['research'] = self.lease
        if self.turn: card['idle_turn'] = self.turn
        (self.folder/'auto-task-daemon.json').write_text(json.dumps(card))
        self.mod.tick()
        return json.loads((self.folder/'auto-task.json').read_bytes())

    def raw(self, line=2, **more):
        saved = dict(settings(line))
        saved.update(stamp=int((START-datetime.datetime(2025, 1, 1)).total_seconds()//60), **more)
        return saved

    def test_service_lease_prepares_the_ship_and_replaces_the_plan_only_meanwhile(self):
        ships = R.LINES[2]
        self.load(DockPort(explored=ships[:2], owned=ships[:1], xp={ships[0]: 90000}), saved=self.raw())
        for _ in range(30):
            state = self.tick()
        self.assertEqual(self.sent, [])                                  # nothing happens without the service
        self.assertEqual(state['daily_plan'], PLAN)
        self.assertEqual((state['research']['done'], state['research']['missing'], state['research_ticket']), (False, [], None))
        self.service('prepare')
        for _ in range(3000):
            state = self.tick()
            if state['research'] and state['research']['ready']: break
        self.assertTrue(state['research']['ready'], (state['research'], state['error'], self.sent[-3:]))
        self.assertEqual(state['research_ticket'], 'T')
        self.assertEqual(state['saved_plan'], PLAN)
        self.assertEqual([c['count'] for c in state['daily_plan']], [1])
        self.assertEqual(self.mod.active_plan()[0]['mode'], 1)
        self.assertEqual(self.port.selected, state['research']['ship'])
        self.assertEqual(len({c['seq'] for c in self.sent}), len(self.sent))
        sent = len(self.sent)
        self.service('battle')
        for _ in range(60): state = self.tick()
        self.assertEqual(len(self.sent), sent)
        self.service()
        for _ in range(30): state = self.tick()
        self.assertEqual((state['daily_plan'], state['research_ticket']), (PLAN, None))
        self.assertNotIn('saved_plan', state)
        self.assertEqual(self.autotask_command['kind'], 0)               # no live command is left behind

    def test_what_covers_the_port_is_named_for_the_service(self):
        port = DockPort(explored=R.LINES[2][:1], owned=R.LINES[2][:1])
        self.load(port, saved=self.raw())
        for _ in range(10): self.tick()
        self.service('prepare')
        port.window = 'InGameSurveyWindow'
        port.c_webBrowserGlobalState = lambda: [Entity()]
        for _ in range(40): state = self.tick()
        self.assertEqual((state['research']['covered'], self.sent, state['error']), (True, [], None))
        port.window = R.DOCK
        del port.c_webBrowserGlobalState
        for _ in range(40): state = self.tick()
        self.assertFalse(state['research']['covered'])
        self.assertTrue(self.sent)

    def test_an_old_lease_or_another_start_does_nothing(self):
        ships = R.LINES[2]
        self.load(DockPort(explored=ships[:1], owned=ships[:1]), saved=self.raw())
        for _ in range(10): self.tick()
        self.lease = dict(ticket='T', stage='prepare', run=99, halt=self.mod.prefs[5])
        for _ in range(60): state = self.tick()
        self.assertEqual((self.sent, state['research_ticket']), ([], None))

    def test_ships_that_left_the_port_are_named_only_while_the_dock_is_known(self):
        choices = (None, 4074714928, 3319740208, 4284429648)
        port = DockPort(owned=[choices[1]])
        self.load(port)
        state = self.tick()
        absent = set(state['absent'])
        self.assertNotIn(1, absent)
        self.assertLessEqual({2, 3}, absent)
        self.assertFalse({0, 7} & absent)                                 # any ship, and a retired choice
        port.owned[choices[3]] = dict(hull='stock', mods={}, crew=0)
        for _ in range(12): state = self.tick()
        self.assertEqual(set(state['absent']), absent-{3})
        port.c_loginProgress = lambda: [Entity(loginProgress=NS(isConnected=True, doneLoading=False))]
        for _ in range(12): state = self.tick()
        self.assertIsNone(state['absent'])
        del port.c_loginProgress
        self.mod.in_battle = True
        for _ in range(12): state = self.tick()
        self.assertIsNone(state['absent'])
        self.assertIsNone(state['error'])

    def test_ships_without_a_commander_are_named(self):
        choices = (None, 4074714928, 3319740208)
        port = DockPort(owned=choices[1:])
        port.owned[choices[2]]['crew'] = 77
        self.load(port)
        self.assertEqual(self.tick()['bare'], [1])
        port.owned[choices[1]]['crew'] = 78
        for _ in range(12): state = self.tick()
        self.assertEqual(state['bare'], [])

    def test_questions_after_the_battle_button_are_answered_once_the_task_pressed_it(self):
        """Los Andes of 2027-01-02, bought without a commander: the client asked, and matchmaking never began."""
        for window, kind in R.ASKS.items():
            port = DockPort()
            self.load(port)
            for _ in range(10): self.tick()
            port.window = window
            for _ in range(30): state = self.tick()
            self.assertEqual(self.sent, [])                               # opened by the player
            self.mod.queue_receipt = dict(ticket='t', state='dispatched', halt=self.mod.prefs[5]+1)
            for _ in range(30): self.tick()
            self.assertEqual(self.sent, [])                               # stopped since
            pressed = []
            def run(host, kind_, name, args):
                pressed.append((host, kind_, name))
                if pressed[-2:] == [(R.WINDOW, 4, ''), (R.WINDOW, 5, '')]:
                    port.window = R.DOCK
            port.run = run
            self.mod.queue_receipt['halt'] = self.mod.prefs[5]
            for _ in range(60): state = self.tick()
            self.assertEqual(pressed, [(R.WINDOW, 4, ''), (R.WINDOW, 5, '')])
            self.assertEqual(state['queue_receipt']['asked'], kind)
            self.assertEqual(self.autotask_command['kind'], 0)
            self.assertIsNone(state['error'])
            port.window = R.W_SHIP                                        # any other question stays with the player
            for _ in range(60): self.tick()
            self.assertEqual(len(pressed), 2)

    def test_an_unanswered_question_is_asked_again(self):
        port = DockPort()
        self.load(port)
        for _ in range(10): self.tick()
        port.window, port.run = 'ModalWindowStartBattleWithoutSkills', lambda *a: None
        self.mod.queue_receipt = dict(ticket='t', state='dispatched', halt=self.mod.prefs[5])
        for _ in range(80): self.tick()
        self.assertGreaterEqual(len(self.sent), 4)
        self.assertEqual({c['kind'] for c in self.sent}, {4, 5})

    def test_limits_restart_and_position_reach_the_service(self):
        self.load(DockPort(), saved=self.raw(), restart=4, research_after=0,
                  pace=dict(capped=1, cap=12, timed=0, play=60, rest=15))
        for _ in range(10): state = self.tick()
        self.assertEqual(state['pace'], dict(cap=12, play=0, rest=15))
        self.assertEqual((state['restart_token'], state['research_after']), (4, 0))
        seq = state['seq']
        self.save(None, pace=dict(capped=0, cap=12, timed=1, play=5, rest=900))
        for _ in range(10): state = self.tick()
        self.assertEqual(state['pace'], dict(cap=0, play=120, rest=30))   # out of range falls back to the default
        self.assertIsNone(state['research'])
        self.assertGreater(state['seq'], seq)

    def test_facts_for_the_external_pages(self):
        ships = R.LINES[2]
        self.load(DockPort(explored=ships[:1], owned=ships[:1]), saved=None)
        for _ in range(5): self.tick()
        facts = json.loads((self.folder/'research-facts.json').read_bytes())
        self.assertEqual((facts['gold'], facts['line2'], facts['flag0']), (24269, 0, 50))
        self.assertTrue(facts['crew2'])

    def test_pause_visits_the_ship_page_and_returns(self):
        self.load(DockPort(), saved=None)
        for _ in range(10): self.tick()
        for turn in (1, 2):
            self.turn = turn
            for _ in range(80): self.tick()
        self.assertEqual([c['args'].get('route') for c in self.sent], ['management', 'main']*2)
        self.port.window = 'PurchaseShipModal'                            # the player has something open
        self.turn = 3
        for _ in range(80): self.tick()
        self.assertEqual(len(self.sent), 4)

    def test_internal_settings_page(self):
        prefs = {'gtxap_rs_'+k: float(v) for k, v in self.raw(at=2).items()}
        prefs.update(gtxap_plan_first=2., gtxap_plan_order=213., gtxap_plan_c25=1002., gtxap_plan_c14=1001., gtxap_pace_capped=1., gtxap_pace_cap=7.,
                     gtxap_restart=3.)
        self.load(DockPort(), 'internal', prefs=prefs)
        for _ in range(30): state = self.tick()
        self.assertEqual(state['error'] or '', '')
        self.assertEqual(state['research_after'], 1)
        self.assertEqual((state['pace']['cap'], state['restart_token'], state['research']['line']), (7, 3, 2))
        self.assertEqual(self.autotask_state['research']['line'], 2)
