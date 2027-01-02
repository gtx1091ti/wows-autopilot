"""The order of a whole task: saved cards, the research part, pauses and continuing after a stop."""
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.controls_fixture import table
from tools import auto_task_daemon as daemon
from wows_autopilot.duty_course import Course
from wows_autopilot.duty_plan import ASYM, COOP, task_step
from wows_autopilot.ship_identity import PORT_SHIPS, SHIP_CHOICES, LIBERTAD


def card(mode, ship, count=1):
    return dict(mode=mode, ship_choice=ship, count=count)


PLAN = [card(COOP, 4, 2), card(ASYM, 3, 1)]
NO_LIMIT = dict(cap=0, play=0, rest=30)


def research(**more):
    return dict(dict(line=2, mode=ASYM, position=3, rounds=1, cycles=0, resets=0, missing=[], done=False, at=3, ship=LIBERTAD,
                     owned=True, need=1, xp=0, phase=None, ready=False, problem=None), **more)


class CourseTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'output/duty-progress.json'
        self.now = 1000.
        self.at = time.mktime((2027, 1, 2, 21, 0, 0, 0, 0, -1))
        self.course = self.load()

    def load(self):
        return Course(self.path, clock=lambda: self.at, monotonic=lambda: self.now)

    def pass_minutes(self, n):
        self.now += n*60
        self.at += n*60

    def test_continue_after_a_stop_and_start_over_after_completion(self):
        state = dict(restart_token=0)
        self.assertEqual(self.course.begin(PLAN, state), 0)
        self.course.battle(1, '联合作战')
        self.assertEqual(self.load().begin(PLAN, state), 1)
        self.assertEqual(self.load().begin(PLAN, dict(restart_token=1)), 0)      # 从头开始
        self.course = self.load()
        self.course.battle(2, '联合作战')
        self.assertEqual(self.load().begin(PLAN[::-1], dict(restart_token=1)), 0)  # another plan
        self.course = self.load()
        self.course.begin(PLAN, state)
        self.course.battle(3, '非对称战斗')
        self.course.finish()
        self.assertEqual(self.load().begin(PLAN, state), 0)
        self.assertEqual(self.load().row['battles'], 3)

    def test_damaged_progress_starts_over(self):
        self.path.parent.mkdir()
        for text in ('', '[]', '{"schema":1,"completed":-3}', '{"schema":1,"restart":0,"completed":1,"battles":2,"log":7}'):
            self.path.write_text(text, encoding='utf8')
            self.assertEqual(self.load().row['completed'], 0)

    def test_pause_ends_on_time_and_the_day_limit_holds_until_midnight(self):
        pace = dict(cap=3, play=60, rest=30)
        self.course.begin(PLAN, {})
        self.pass_minutes(59)
        self.assertFalse(self.course.hold(pace))
        self.pass_minutes(1)
        self.assertTrue(self.course.hold(pace))
        self.assertIn('30 分钟后继续', self.course.rest_label())
        self.pass_minutes(3)
        self.assertTrue(self.course.hold(pace))
        self.assertEqual(self.course.idle_turn, 1)
        self.pass_minutes(26.9)
        self.assertTrue(self.course.hold(pace))
        self.pass_minutes(.2)
        self.assertFalse(self.course.hold(pace))
        self.assertEqual(int(self.course.played()), 0)
        for n in range(3):
            self.course.battle(0, 'x')
        self.assertTrue(self.course.hold(pace))                                  # 22:30
        self.assertIn('明日继续', self.course.rest_label())
        self.pass_minutes(80)
        self.assertTrue(self.course.hold(pace))
        self.assertFalse(self.course.hold(dict(pace, cap=9)))                    # the limit was raised meanwhile
        self.assertTrue(self.course.hold(pace))
        self.pass_minutes(15)
        self.assertFalse(self.course.hold(pace))
        self.assertEqual(self.course.today(), 0)

    def test_a_pause_does_not_end_during_a_match_of_the_player(self):
        self.course.begin(PLAN, {})
        pace = dict(cap=0, play=10, rest=5)
        self.pass_minutes(10)
        self.assertTrue(self.course.hold(pace))
        self.pass_minutes(6)
        self.assertTrue(self.course.hold(pace, in_battle=True))
        self.assertFalse(self.course.hold(pace))

    def test_research_position_problem_and_silence(self):
        for after, due in ((0, 0), (1, 2), (2, 3)):
            self.course.begin(PLAN, dict(research=research(), research_after=after))
            self.assertEqual([n for n in range(4) if self.course.due(n)][0], due)
        work = self.course.research
        self.assertIsNone(self.course.prepare({}, 3))
        ticket = self.course.lease(1, 2)['ticket']
        state = dict(research=research(phase='配件', problem='银币不足'), research_ticket=ticket, daily_plan=PLAN)
        for _ in range(2):
            self.assertIsNone(self.course.prepare(state, 3))
            self.now += 7
        self.assertEqual(work['stage'], 'prepare')
        self.now += 2
        self.course.prepare(state, 3)
        self.assertEqual((work['stage'], work['problem']), ('blocked', '银币不足'))
        self.assertFalse(self.course.pending(3, 3))
        self.course.begin(PLAN, dict(research=research()))
        self.course.prepare({}, 3)
        self.now += 181
        self.course.prepare({}, 3)
        self.assertEqual(self.course.research['problem'], '模组未响应')

    def test_the_log_names_the_ship_being_researched_once(self):
        """2027-01-03: the line read "研发 " and the best ship was already the new one."""
        before = next(k for k in PORT_SHIPS if k != LIBERTAD)
        self.course.begin(PLAN, dict(research=research()))
        self.course.prepare({}, 3)
        for ship in (before, before, LIBERTAD):
            self.course.prepare(dict(research_ticket=self.course.lease(1, 0)['ticket'],
                                     research=research(ship=ship, phase='研发', target=LIBERTAD)), 3)
        self.assertEqual(self.course.row['log'], ['研发任务 · 研发 自由'])

    def test_an_open_task_window_only_delays_the_preparation(self):
        self.course.begin(PLAN, dict(research=research()))
        self.course.prepare({}, 3)
        for _ in range(4):
            self.now += 100
            self.assertIsNone(self.course.prepare(dict(panel_open=True), 3))
        self.assertEqual(self.course.research['stage'], 'prepare')
        self.now += 181
        self.course.prepare({}, 3)
        self.assertEqual(self.course.research['stage'], 'blocked')


class WholeTaskTests(TestCase):
    """Real daemon steps. Only processes, windows and input are replaced."""
    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        self.root = Path(scope.enter_context(TemporaryDirectory()))
        self.now = 100.
        for name, value in dict(WORK=self.root, STOP=self.root/'stop', STATE=self.root/'a/b/auto-task.json',
                                STATUS=self.root/'output/status.json').items():
            scope.enter_context(patch.object(daemon, name, value))
        for obj, attr in ((daemon.threading, 'Thread'), (daemon, 'OperatorInput'), (daemon, 'record')):
            scope.enter_context(patch.object(obj, attr))
        scope.enter_context(patch.object(daemon, 'game_window', Mock(return_value=(7, 8))))
        scope.enter_context(patch.object(daemon.time, 'monotonic', lambda: self.now))
        self.spawn = scope.enter_context(patch.object(daemon.subprocess, 'Popen'))
        self.spawn.return_value.poll.return_value = None
        o = self.o = daemon.Daemon()
        o.note = Mock()
        o.course = Course(self.root/'output/progress.json', monotonic=lambda: self.now)
        for name, value in dict(state=Mock(side_effect=lambda *_, **__: dict(self.state)), archiver=Mock(), rebind=Mock(return_value=True),
                                maintain_foreground=Mock(), outside_intervention=Mock(return_value=None),
                                consume_stop_key=Mock()).items():
            getattr(o, name)
            setattr(o, name, value)
        o.session, o.run_seen, o.halt_seen = 'g', 1, 0
        self.saved = [dict(c) for c in PLAN]
        self.state = dict(session='g', schema=3, battle_seq=0, in_battle=False, run_token=1, halt_token=0, guard=False,
                          battle_controls=table(), toggle_vk=45, daily_plan=self.saved, research=None, research_ticket=None,
                          research_after=2, pace=NO_LIMIT, restart_token=0, exit_when_done=True, prefs_ready=True)
        self.played = []

    def mod(self, **info):
        """What the port module answers to the lease of this moment."""
        lease = self.o.course.lease(1, 0) if self.o.task else None
        self.state['research_ticket'] = lease and lease['ticket']
        self.state.pop('saved_plan', None)
        self.state['daily_plan'] = self.saved
        if lease:
            self.state['saved_plan'] = self.saved
            self.state['daily_plan'] = [card(self.info['mode'], SHIP_CHOICES.index(self.info['ship']))]
        if self.state['research']:
            self.state['research'] = dict(self.info, ready=bool(lease and lease['stage'] == 'prepare' and not self.info['done']))

    def step(self, seconds=2.):
        self.now += seconds
        if self.state['research']:
            self.mod()
        self.o.step()

    def child(self):
        return self.o.child_kind if self.o.child is not None else None

    def until(self, kind, limit=40):
        for _ in range(limit):
            self.step()
            if self.child() == kind or self.o.task is None:
                return
        self.fail('no %s, status %s' % (kind, self.o.card_status(self.state)))

    def finish(self, row):
        o = self.o
        o.child.poll.return_value = 0
        o.child_log.write_text(json.dumps(row), encoding='utf8')
        self.step()
        self.spawn.return_value.poll.return_value = None

    def battle(self):
        self.until('next_battle')
        if self.o.task is None:
            return  # nothing was left to play
        self.played.append((task_step(self.o.task)['mode'], task_step(self.o.task)['ship_choice'], bool(self.o.task.get('research_card'))))
        self.state.update(in_battle=True, battle_seq=self.state['battle_seq']+1)
        self.step()
        self.state['in_battle'] = False
        self.finish(dict(completion='own_ship_destroyed'))

    def home(self):
        self.until('final_port')
        self.finish(dict(verified_port=True, queue_clicks=0, battle_serial=self.state['battle_seq']))

    def start(self, info=None, after=2):
        self.info = info
        self.state.update(research=info, research_after=after)
        self.o.start_task(dict(self.state), 'window')
        self.assertIsNotNone(self.o.task, self.o.result)

    def complete(self, info):
        """Play everything. The line is finished after `info['battles']` research battles."""
        left = info
        while self.o.task is not None and len(self.played) < 12:
            self.battle()
            if self.o.task and self.played[-1][2]:
                left -= 1
                if not left:
                    self.info = dict(self.info, done=True, cycles=1)
            if self.o.task and self.o.task.get('final_port'):
                self.home()
                for _ in range(4):
                    if self.o.task is not None and self.child() is None:
                        self.step()

    def test_research_is_played_where_it_was_placed_and_exit_waits_for_everything(self):
        cards = [(COOP, 4, False), (COOP, 4, False), (ASYM, 3, False)]
        rs = [(ASYM, SHIP_CHOICES.index(LIBERTAD), True)]*2
        for after, expected in ((2, cards+rs), (0, rs+cards), (1, cards[:2]+rs+cards[2:])):
            with self.subTest(after=after):
                self.played, self.state['battle_seq'] = [], 0
                self.o.battle_key, self.o.counted = None, set()
                with patch.object(self.o, 'end_task', wraps=self.o.end_task) as end:
                    self.start(research(), after)
                    self.complete(2)
                self.assertEqual(self.played, expected)
                self.assertIsNone(self.o.task)
                self.assertEqual(self.o.result, '已完成 5 局，已返回港口')
                self.assertEqual([c.kwargs['exit_game'] for c in end.call_args_list], [True])
                self.assertTrue(self.o.course.row['finished'])
                self.o.closing = None
                self.state.update(run_token=1)

    def test_research_alone_and_a_problem_never_closes_the_game(self):
        self.saved = self.state['daily_plan'] = []
        self.start(research())
        self.assertEqual(self.o.task['count'], 0)
        self.battle()
        self.home()
        self.info = dict(self.info, problem='银币不足')
        with patch.object(self.o, 'end_task', wraps=self.o.end_task) as end:
            for _ in range(12):
                if self.o.task:
                    self.step()
        self.assertEqual(self.o.result, '已完成 1 局，研发任务未完成：银币不足')
        self.assertFalse(end.call_args.kwargs['exit_game'])
        self.assertFalse(self.o.course.row['finished'])

    def test_research_battles_count_after_the_supply_boxes_too(self):
        """2027-01-03: eleven research battles ended as "已完成 0 局，没有可领取的每日补给箱"."""
        for after, total in ((0, 2), (2, 5)):
            with self.subTest(after=after):
                self.saved = self.state['daily_plan'] = PLAN if after else []
                self.start(research(), after)
                self.o.task['container_type'] = 2
                boxes = Mock(stage='review', confirmed=0, done=True, initial=None, target=0, safe_exit=False)
                boxes.status.return_value = '没有可领取的每日补给箱'
                with patch.object(daemon, 'DailyCollection', return_value=boxes), patch.object(daemon, 'selected_type', return_value=2), \
                        patch.object(daemon, 'bound_game_window', return_value=False):
                    self.complete(2)
                self.assertEqual(self.o.result, '已完成 %d 局，没有可领取的每日补给箱' % total)
                self.state['run_token'] = self.o.run_seen = 1

    def test_problem_leaves_the_other_cards_playable(self):
        self.start(research(problem='舰长不可用'), after=0)
        for _ in range(3):
            self.battle()
            if self.o.task and self.o.task.get('final_port'):
                self.home()
        self.assertEqual([p[2] for p in self.played], [False]*3)
        self.assertIn('研发任务未完成：舰长不可用', self.o.result)

    def absent(self, *ships):
        self.state['absent'] = [i for i, ship in enumerate(SHIP_CHOICES) if ship is not None and (i in ships or ships == ('all',))]

    def play_all(self):
        with patch.object(self.o, 'end_task', wraps=self.o.end_task) as end:
            self.complete(99)
            for _ in range(8):
                if self.o.task:
                    self.step()
        self.assertIsNone(self.o.task)
        return end.call_args.kwargs['exit_game']

    def test_a_ship_that_left_the_port_is_passed_over(self):
        self.saved = self.state['daily_plan'] = [card(COOP, 4, 2), card(ASYM, 3, 5), card(ASYM, 9, 1), card(ASYM, 11, 3)]
        for missing, played, result in (((3,), [4, 4, 9, 11, 11, 11], '已完成 6 局，跳过 5 局，已返回港口'),
                                        ((4, 3), [9, 11, 11, 11], '已完成 4 局，跳过 7 局，已返回港口'),
                                        ((9, 11), [4, 4, 3, 3, 3, 3, 3], '已完成 7 局，跳过 4 局，已返回港口')):
            with self.subTest(missing=missing):
                self.played, self.state['battle_seq'] = [], 0
                self.o.battle_key, self.o.counted = None, set()
                self.absent(*missing)
                self.start()
                self.assertTrue(self.play_all(), 'the other battles finish the day')
                self.assertEqual([p[1] for p in self.played], played)
                self.assertEqual(self.o.result, result)
                done, finished = self.o.standing(self.state)
                self.assertEqual((done, finished), (11, True))
                report = self.o.course.report(NO_LIMIT, running=False, done=done, finished=finished)
                self.assertEqual({k: v for k, v in report['skips'].items() if 's' in k},
                                 {'m%ds%d' % (c['mode'], c['ship_choice']): c['count'] for c in self.saved if c['ship_choice'] in missing})
                self.o.closing = None

    def test_a_ship_lost_to_a_reset_half_way_keeps_its_played_battles(self):
        self.saved = self.state['daily_plan'] = [card(ASYM, 3, 4), card(ASYM, 9, 1)]
        self.absent()
        self.start()
        self.battle()
        self.absent(3)
        self.o.end_task('用户停止')
        self.start()
        self.assertEqual(self.o.task['completed'], 1)
        self.assertTrue(self.play_all())
        self.assertEqual([p[1] for p in self.played], [3, 9])
        self.assertEqual(self.o.course.row['skips'], {'m1': 3, 'm1s3': 3})
        self.assertIn('跳过 · ', ''.join(self.o.course.row['log']))
        # The next day starts clean, also with the ship bought back.
        self.absent()
        self.start()
        self.assertEqual((self.o.task['completed'], self.o.course.row['skips']), (0, {}))

    def test_nothing_left_to_sail_is_a_problem_and_keeps_the_game_open(self):
        self.saved = self.state['daily_plan'] = [card(ASYM, 3, 4), card(COOP, 0, 1)]
        self.absent('all')
        self.start()
        self.assertFalse(self.play_all())
        self.assertEqual((self.played, self.o.result, self.o.start_problem), ([], '计划中的舰船均不可用', True))
        self.assertEqual(self.o.standing(self.state), (0, False))

    def test_research_still_runs_when_every_card_is_gone(self):
        self.absent(3, 4)
        self.start(research())
        with patch.object(self.o, 'end_task', wraps=self.o.end_task) as end:
            self.complete(2)
        self.assertEqual([p[2] for p in self.played], [True, True])
        self.assertEqual(self.o.result, '已完成 2 局，跳过 3 局，已返回港口')
        self.assertTrue(end.call_args.kwargs['exit_game'])

    def test_a_loading_dock_never_skips_a_card(self):
        self.start()
        self.state['absent'] = None
        for _ in range(5):
            self.step()
            self.assertIsNone(self.child())
        self.absent(4)
        self.step()
        self.absent()
        self.step()
        self.assertEqual((self.o.task['completed'], self.child()), (0, 'next_battle'))

    def test_the_reward_page_over_the_port_is_closed_before_the_preparation(self):
        for serial in (0, 4):
            with self.subTest(serial=serial):
                self.played, self.state['battle_seq'] = [], serial
                self.o.battle_key, self.o.counted = None, set()
                self.saved = self.state['daily_plan'] = []
                self.start(research(covered=True))
                self.until('final_port')
                self.assertEqual(self.child(), 'final_port')
                self.assertIsNone(self.o.course.lease(1, 0) if not self.o.task.get('reentry_via_port') else None)
                self.info = dict(self.info, covered=False)
                self.finish(dict(verified_port=True, queue_clicks=0, battle_serial=serial))
                self.battle()
                self.assertTrue(self.played[0][2])
                self.home()
                self.info = dict(self.info, done=True, cycles=1)
                for _ in range(6):
                    if self.o.task: self.step()
                self.assertEqual(self.o.result, '已完成 1 局，已返回港口')
                self.o.closing = None
                self.state.update(run_token=1)

    def test_stop_and_continue(self):
        self.start()
        self.battle()
        self.o.end_task('用户停止')
        self.assertEqual(self.o.standing(self.state), (1, False))
        self.start()
        self.assertEqual(self.o.task['completed'], 1)
        self.state['restart_token'] = 9
        self.o.end_task('用户停止')
        self.start()
        self.assertEqual(self.o.task['completed'], 0)

    def test_running_match_is_taken_over_for_the_research_part(self):
        self.state.update(in_battle=True, battle_seq=4)
        self.start(research(), after=0)
        self.until('take_over')
        self.assertTrue(self.o.task['research_card'])
        self.state['in_battle'] = False
        self.finish(dict(completion='own_ship_destroyed'))
        self.assertEqual((self.o.task['completed'], self.o.course.research['battles']), (0, 1))
        self.home()
        self.assertNotIn('research_card', self.o.task)

    def test_the_status_between_a_battle_and_its_record(self):
        self.start()
        with patch.object(daemon.PortFlow, 'queue_label', return_value=None):
            self.until('next_battle')
            self.assertIn('等待匹配确认', self.o.card_status(self.state))
            self.state.update(in_battle=True, battle_seq=1)
            self.step()
            self.assertIn('战斗中', self.o.card_status(self.state))
            self.state['in_battle'] = False
            self.assertIn('正在结算', self.o.card_status(self.state))
            self.finish(dict(completion='own_ship_destroyed'))
            self.until('next_battle')
            self.assertIn('等待匹配确认', self.o.card_status(self.state))

    def test_pause_returns_to_port_first_and_resumes_by_itself(self):
        self.state['pace'] = dict(cap=0, play=10, rest=5)
        self.saved[0]['count'] = 5
        self.start()
        self.battle()
        self.assertFalse(self.o.task.get('final_port'))
        self.until('next_battle')
        self.now += 601
        self.state.update(in_battle=True, battle_seq=2)
        self.step()
        self.assertFalse(self.o.resting())
        self.state['in_battle'] = False
        self.finish(dict(completion='own_ship_destroyed'))
        self.home()
        self.step()
        self.step()
        self.assertTrue(self.o.resting())
        self.assertIn('休息中', self.o.card_status(self.state))
        launched = self.spawn.call_count
        for _ in range(28):
            self.step(10)
        self.assertEqual(self.spawn.call_count, launched)
        self.assertTrue(self.o.resting())
        self.until('next_battle')
        self.assertFalse(self.o.resting())
        self.assertEqual(self.o.task['completed'], 2)
