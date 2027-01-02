"""Where a task stands across interruptions: saved cards, the research part and the play limits.

The daemon owns one Course. It holds no window, process or input. Everything that has to
survive a stop is one small file: how many battles of the current plan are done, whether the
plan was finished, and how many battles were fought today.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

from .duty_plan import plan_token
from .ship_identity import PORT_SHIPS, SHIP_CHOICES

LINE_NAMES = {1: '施里芬', 2: '自由', 3: '阿达尔伯特亲王'}
LOGGED = ('重置', '直达', '研发', '购买')
PROBLEM_SECONDS = 8.
PHASE_SECONDS = 180.
IDLE_SECONDS = 150.


def saved_cards(state):
    """The cards the player saved, also while the single research card stands in for them."""
    return state.get('saved_plan', state.get('daily_plan'))


class Course:
    def __init__(self, path=None, *, clock=time.time, monotonic=time.monotonic):
        self.path, self.clock, self.monotonic = path and Path(path), clock, monotonic
        self.row = dict(schema=1, plan=None, restart=0, completed=0, finished=False, day=None, battles=0, log=[], skips={})
        try:
            row = json.loads(self.path.read_bytes()) if self.path else {}
            if (row.get('schema') == 1 and all(type(row.get(k)) is int and row[k] >= 0 for k in ('restart', 'completed', 'battles'))
                    and isinstance(row.get('log'), list) and isinstance(row.get('skips', {}), dict)):
                self.row.update({k: row[k] for k in self.row if k in row})
        except (OSError, ValueError, AttributeError):
            pass
        self.research = self.rest = None
        self.boundary = 0
        self.started = self.monotonic()
        self.idle_at, self.idle_turn = None, 0

    def save(self):
        if self.path is None:
            return
        temporary = self.path.with_suffix('.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(self.row, ensure_ascii=False), encoding='utf8')
            os.replace(temporary, self.path)
        except OSError:
            pass  # progress is a convenience, a battle under way is not stopped for it

    def log(self, text):
        self.row['log'] = ([text]+self.row['log'])[:3]
        self.save()

    # ---- plan ----------------------------------------------------------------------------
    def standing(self, cards, restart):
        """Battles done of this very plan and whether it was finished. A new order starts at 0."""
        row = self.row
        if row['plan'] != plan_token(cards) or row['restart'] != restart:
            return 0, False
        return min(row['completed'], sum(c['count'] for c in cards)), row['finished']

    def resumable(self, cards, restart):
        """Battles a start would carry on from."""
        done, finished = self.standing(cards, restart)
        return 0 if finished else done

    def begin(self, cards, state):
        total = sum(c['count'] for c in cards)
        restart = state.get('restart_token') or 0
        completed = self.resumable(cards, restart)
        info = state.get('research')
        self.research = None
        # Without a port view yet (a match is running) its state is read later, in port.
        if isinstance(info, dict) and (info.get('unknown') or not info['done'] and not info['missing']):
            after = state.get('research_after')
            after = after if type(after) is int and 0 <= after <= len(cards) else len(cards)
            self.boundary = sum(c['count'] for c in cards[:after])
            self.research = dict(stage='wait', battles=0, ticket=None, problem=None)
        if completed >= total and self.research is None:
            completed = 0
        if not completed:
            self.row['skips'] = {}
        self.row.update(plan=plan_token(cards), restart=restart, completed=completed, finished=False)
        self.started, self.rest = self.monotonic(), None
        self.save()
        return completed

    def reset(self):
        self.row.update(completed=0, skips={})
        self.save()

    def finish(self):
        self.row['finished'] = True
        self.log('全部完成')

    def pending(self, completed, total):
        """Something of the plan is still to be played."""
        return completed < total or self.research is not None and self.research['stage'] not in ('done', 'blocked')

    def due(self, completed):
        """The next battle belongs to the research part."""
        return (self.research is not None and self.research['stage'] not in ('done', 'blocked')
                and completed >= self.boundary)

    def skip(self, completed, card, rest):
        """A planned ship has left the port. Its battles are passed over, never counted as played."""
        skips = self.row['skips']
        for key in ('m%d' % card['mode'], 'm%ds%d' % (card['mode'], card['ship_choice'])):
            skips[key] = skips.get(key, 0)+rest
        self.row['completed'] = completed
        self.log('跳过 · %s不可用' % (PORT_SHIPS[SHIP_CHOICES[card['ship_choice']]]+' ' if card['ship_choice'] else '任意舰船'))

    def skipped(self):
        return sum(self.row['skips'].get('m%d' % mode, 0) for mode in (1, 2))

    def battle(self, completed, text):
        self.today()
        self.row['battles'] += 1
        self.row['completed'] = completed
        self.log(text)

    # ---- research ------------------------------------------------------------------------
    def prepare(self, state, completed):
        """Advance the preparation in port. Returns the single ship card once it may sail."""
        work, now = self.research, self.monotonic()
        if work['stage'] in ('wait', 'battle'):
            work.update(stage='prepare', ticket=os.urandom(12).hex(), since=now, phase=None, problem_at=None)
            return None
        if state.get('panel_open'):
            work['since'] = now  # the module waits for the open task window, like the queue does
            return None
        info = state.get('research')
        if state.get('research_ticket') != work['ticket'] or not isinstance(info, dict) or info.get('unknown'):
            return self.expire(now, '模组未响应')
        if info['done'] and not info.get('clear', True):
            return self.expire(now, '客户端窗口未关闭')
        if info['done']:
            work.update(stage='done', ticket=None)
            self.log('研发任务 · %s 已完成' % LINE_NAMES[info['line']])
            return None
        # The best ship moves on the moment its successor is researched, so the order names its own target.
        ship = info['target'] if info['phase'] == '研发' else info['ship']
        mark = (info['phase'], ship, info['cycles'])
        if mark != work['phase']:
            work.update(phase=mark, since=now)
            if info['phase'] in LOGGED:
                self.log('研发任务 · %s %s' % (info['phase'], LINE_NAMES[info['line']] if info['phase'] == '重置' else PORT_SHIPS[ship]))
        if info['problem']:
            work['problem_at'] = work['problem_at'] or now
            if now-work['problem_at'] >= PROBLEM_SECONDS:
                self.block(info['problem'])
            return None
        work['problem_at'] = None
        cards = state.get('daily_plan')
        if info['ready'] and isinstance(cards, list) and len(cards) == 1 and cards[0]['count'] == 1:
            work['stage'] = 'battle'
            return cards[0]
        return self.expire(now, '%s未完成' % (info['phase'] or '准备'))

    def adopt(self, state):
        info = state.get('research')
        if not isinstance(info, dict) or info.get('unknown') or info['ship'] not in SHIP_CHOICES:
            return None
        self.research['stage'] = 'battle'
        return dict(mode=info['mode'], ship_choice=SHIP_CHOICES.index(info['ship']), count=1)

    def expire(self, now, reason):
        if now-self.research['since'] >= PHASE_SECONDS:
            self.block(reason)

    def block(self, reason):
        self.research.update(stage='blocked', ticket=None, problem=reason)
        self.log('研发任务 · '+reason)

    def lease(self, run, halt):
        if self.research and self.research['ticket']:
            return dict(ticket=self.research['ticket'], stage=self.research['stage'], run=run, halt=halt)

    # ---- play limits ---------------------------------------------------------------------
    def today(self):
        day = time.strftime('%Y-%m-%d', time.localtime(self.clock()))
        if self.row['day'] != day:
            self.row.update(day=day, battles=0)
        return self.row['battles']

    def played(self):
        return max(0., self.monotonic()-self.started)/60

    def limit(self, pace):
        """Limits are looked at in port only, so a battle under way is always finished first."""
        if pace.get('cap') and self.today() >= pace['cap']:
            return 'day'
        if pace.get('play') and self.played() >= pace['play']:
            return 'rest'

    def hold(self, pace, in_battle=False):
        """True while the task has to pause. A battle the player joins meanwhile is left alone."""
        now = self.monotonic()
        if self.rest is None:
            kind = self.limit(pace)
            if kind is None:
                return False
            self.rest = dict(kind=kind, until=now+60*pace['rest'])
            self.idle_at = now+IDLE_SECONDS
            self.log('今日 %d 局已满' % self.today() if kind == 'day' else '休息 %d 分钟' % pace['rest'])
            return True
        full = pace.get('cap') and self.today() >= pace['cap']
        if in_battle or (full if self.rest['kind'] == 'day' else pace.get('play') and now < self.rest['until']):
            if now >= self.idle_at:
                self.idle_at, self.idle_turn = now+IDLE_SECONDS, self.idle_turn+1
            return True
        self.rest, self.started = None, now
        self.log('休息结束')
        return self.hold(pace) if full else False

    def rest_label(self):
        if self.rest['kind'] == 'day':
            return '今日 %d 局已满 · 明日继续' % self.today()
        return '休息中 · %d 分钟后继续' % max(1, -int(-(self.rest['until']-self.monotonic())//60))

    def report(self, pace, *, running, done=0, finished=False):
        """What the plan page shows next to the counters it already has."""
        return dict(done=done, finished=finished, skips=dict(self.row['skips']) if done or finished else {}, today=self.today(), cap=pace.get('cap') or 0, play=pace.get('play') or 0,
                    played=int(self.played()) if running and self.rest is None else 0,
                    rest=self.rest['kind'] if running and self.rest else '',
                    left=max(1, -int(-(self.rest['until']-self.monotonic())//60)) if running and self.rest and self.rest['kind'] == 'rest' else 0,
                    research=self.research['stage'] if running and self.research else '',
                    problem=(self.research or {}).get('problem') or '',
                    battles=(self.research or {}).get('battles') or 0, log=list(self.row['log']))
