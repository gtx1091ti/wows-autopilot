"""End-of-duty XP rewards. Only a verified final port receipt creates a visit."""
from __future__ import annotations

import math
import secrets
from dataclasses import dataclass

from .port_observation import _one, disconnect_since, verified_routes

TYPES = {1: '更多经济奖励', 2: '更多信号旗', 3: '更多煤炭', 4: '试试您的运气'}
REVIEW_SECONDS = 15
PAGE_SECONDS = 35
CLAIM_SECONDS = 40


def selected_type(state):
    kind = state.get('container_type')
    if state.get('collect_containers') is True and type(kind) is int and kind in TYPES:
        return kind
    return 0


def integer(value):
    if type(value) is int or type(value) is float and value.is_integer():
        return int(value)


@dataclass(frozen=True)
class DailyProgress:
    reset: int
    prices: tuple[int, ...]
    earned: int
    collected: int

    @property
    def available(self):
        return sum(self.earned >= price for price in self.prices) - self.collected

    @classmethod
    def from_fields(cls, data):
        if not isinstance(data, dict) or data.get('state') != 'observed':
            return None
        raw = data.get('prices')
        if not isinstance(raw, list) or len(raw) != 3 or integer(data.get('maxBought')) != 3:
            return None
        prices = tuple(map(integer, raw))
        xp, count, reset = (integer(data.get(k)) for k in ('lootExp', 'boughtToday', 'dropAt'))
        if (None in (*prices, xp, count, reset) or not 0 < prices[0] < prices[1] < prices[2]
                or reset <= 0 or xp < 0 or not 0 <= count <= len(prices)):
            return None
        p = cls(reset, prices, xp, count)
        return p if p.available >= 0 else None


def page_of(sample, review, retained=None):
    fields = sample['changes'][-1]['fields']
    login = _one(fields, 'loginProgress')
    windows = _one(fields, 'windowManager').get('windows')
    browser = fields.get('webBrowserGlobalState') or {}
    if (login.get('isConnected') is not True or login.get('doneLoading') is not True
            or not isinstance(windows, dict) or windows.get('top') != 'ChatNotificationsPanel'
            or fields.get('preparing_for_battle') is True or fields.get('division') != 'empty'
            or _one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
            or not (browser.get('state')=='empty' and browser.get('count')==0
                    or _one(fields,'webBrowserGlobalState').get('browserHasControl') is False)):
        return None
    survey = fields.get('surveyData') or {}
    if not (survey.get('state') == 'empty' and survey.get('count') == 0
            or review.get('closed_survey_retained') is True or retained and survey == retained):
        return None
    flags = (fields.get('port_routes') or {}).get('flags') or {}
    if (flags.get('barge') is True and flags.get('main') is False
            and verified_routes(sample, port=False)):
        return 'barge'
    if (flags.get('barge') is False and flags.get('main') is True
            and verified_routes(sample, port=True) and review.get('phase') in ('port_candidate','other_selection','review')
            and (review.get('phase') != 'review' or review.get('reason') == 'availability_differs')):
        return 'dock'
    return None


class DailyCollection:
    """Drive the existing heartbeat without any additional input-producing process.

    Each claim is described by (visit, day, boughtToday). Re-publishing the
    current step only renews its lease. Never issue the next step by time.
    """
    def __init__(self, state, now, *, limit=3):
        self.kind = selected_type(state)
        if (not self.kind or type(limit) is not int or not 1 <= limit <= 3
                or not state.get('session') or state.get('control_mode') not in ('internal','external')
                or any(type(state.get(k)) is not int or state[k] < 0
                       for k in ('battle_seq','run_token','halt_token'))):
            raise ValueError('invalid daily collection settings')
        self.session = state['session']
        self.serial = state['battle_seq']
        self.run = state['run_token']
        self.halt = state['halt_token']
        self.control = state['control_mode']
        self.visit = secrets.token_hex(12)
        self.limit = limit
        self.stage = 'review'
        self.started = now
        self.deadline = now + REVIEW_SECONDS
        self.closed_survey = None
        self.observer = None
        self.last_seq = self.first_seq = None
        self.previous = None
        self.initial = None
        self.confirmed = 0
        self.target = 0
        self.done = self.safe_exit = False
        self.reason = None
        self.lease = None

    def stop(self, reason, *, safe=False):
        self.done, self.safe_exit, self.reason, self.lease = True, safe, reason, None

    def _move(self, stage, now, duration):
        self.stage, self.started, self.deadline = stage, now, now + duration
        self.previous = None
        self.lease = None

    def _allow(self):
        self.lease = dict(visit=self.visit, serial=self.serial, run=self.run, halt=self.halt,
                          mode=self.control, op=self.stage, issued=self.started,
                          kind=self.kind, reset=self.initial.reset, expected=self.initial.collected+self.confirmed,
                          target=self.target, closed_survey=self.closed_survey is not None)

    def tick(self, state, current, now, *, foreground=True):
        if self.done:
            return
        self.lease = None
        if (state.get('session') != self.session or state.get('battle_seq') != self.serial
                or state.get('in_battle') is not False or state.get('run_token') != self.run
                or state.get('halt_token') != self.halt or state.get('control_mode') != self.control
                or state.get('prefs_ready') is not True or state.get('panel_open')
                or selected_type(state) != self.kind):
            return self.stop('owner_changed')
        if not math.isfinite(now) or now < self.started or now >= self.deadline:
            return self.stop('timeout_'+self.stage)
        if not foreground or not current:
            self.previous = None
            return
        sample, review = current
        seq, stamp = sample.get('seq'), sample.get('at')
        if (type(seq) is not int or type(stamp) not in (int,float)
                or not self.started <= stamp <= now or now-stamp > 1.5):
            return
        if self.observer is None:
            self.observer, self.first_seq = sample['session'], seq
        if (sample.get('session') != self.observer or sample.get('battle_serial') != self.serial
                or sample.get('in_battle') is not False or disconnect_since(sample, self.first_seq)
                or review.get('phase') == 'offline' or self.last_seq is not None and seq < self.last_seq):
            return self.stop('observer_changed')
        if seq == self.last_seq:
            return
        self.last_seq = seq
        fields = sample['changes'][-1]['fields']
        survey = fields.get('surveyData')
        if review.get('closed_survey_retained') is True and self.stage == 'review':
            self.closed_survey = survey
        elif self.closed_survey and (survey != self.closed_survey or
                any(e.get('kind') == 'survey_window' and e.get('seq', 0) > self.first_seq
                    for e in sample.get('ui_incidents', []) if isinstance(e, dict))):
            self.closed_survey = None
        page = page_of(sample, review, self.closed_survey)
        data = fields.get('daily_boxes')
        progress = DailyProgress.from_fields(data)
        if not progress or not page:
            self.previous = None
            return
        if progress.reset <= now:
            return self.stop('period_changed')
        if self.initial:
            if (progress.reset != self.initial.reset or progress.prices != self.initial.prices
                    or progress.earned < self.initial.earned):
                return self.stop('period_changed')
            expected = self.initial.collected+self.confirmed
            if not expected <= progress.collected <= expected+int(self.stage=='claim'):
                return self.stop('unexpected_count')
        # The gameface client also rechecks the animation, store and modal
        # state immediately before the native action. An unseen animation
        # is not treated as a positive receipt.
        anim = data.get('animation') or {}
        busy = anim.get('active') is True or anim.get('open') is True
        same = self.previous == (page, progress)
        self.previous = None if busy else (page, progress)
        if busy:
            return
        if self.stage == 'review':
            if page != 'dock':
                return self.stop('not_in_port')
            if not same:
                return
            self.initial = progress
            if not progress.available:
                return self.stop('none', safe=True)
            if state.get('daily_bridge') != 1:
                return self.stop('missing_bridge')
            self.target = progress.collected+min(progress.available, self.limit)
            self._move('enter', now, PAGE_SECONDS)
        elif self.stage == 'enter':
            if page == 'barge' and same:
                self._move('claim', now, CLAIM_SECONDS)
        elif self.stage == 'claim':
            if page != 'barge':
                return self.stop('left_barge')
            if progress.collected == expected+1:
                if not same:
                    return
                # chosenBoxType records the request. A supercontainer may
                # actually arrive, so never infer the choice from inventory.
                choice = integer(data.get('chosenBoxType'))
                if choice != self.kind:
                    return self.stop('unconfirmed_choice')
                self.confirmed += 1
                if progress.collected == self.target:
                    self._move('back', now, PAGE_SECONDS)
                else:
                    self._move('claim', now, CLAIM_SECONDS)
        elif self.stage == 'back':
            if page == 'dock':
                if same:
                    return self.stop('collected', safe=True)
                return
        self._allow()

    def status(self):
        if self.done:
            if self.reason == 'none':
                return '没有可领取的每日补给箱'
            if self.reason == 'collected':
                return '已领取 %d 个补给箱（选择「%s」），已回港' % (self.confirmed, TYPES[self.kind])
            if self.reason == 'missing_bridge':
                return '补给箱界面不可用，请检查模组冲突'
            if self.reason == 'unconfirmed_choice':
                return '已领数量变化，但选箱回执不符，已停止后续领取'
            return '已确认领取 %d 个，补给箱流程中止，请检查港口' % self.confirmed
        if self.stage == 'review':
            return '正在检查每日补给箱'
        if self.stage == 'back':
            return '已领取 %d 个补给箱，正在回港' % self.confirmed
        return '已选「%s」 · 领取 %d/%d' % (TYPES[self.kind], self.confirmed, self.target-self.initial.collected)
