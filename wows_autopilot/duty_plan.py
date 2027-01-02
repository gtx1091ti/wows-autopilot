"""Immutable per-run plans and explicit, non-positional dock mode identities."""
from __future__ import annotations

import hashlib
import json

from .ship_identity import PORT_SHIPS, SHIP_CHOICES, desired_ship, supported_ship, KNIFE_SHIPS

ASYM = 1
COOP = 2
MODE_LABELS = {ASYM: '非对称战斗', COOP: '联合作战'}
MODE_TYPES = {ASYM: 'EventBattle', COOP: 'CooperativeBattle'}
MODE_IDS = {ASYM: 4266503088, COOP: 0}
COOP_SOURCE = 'observed_cooperative_battle_and_local_terrain'
def allowed_ship(ship, mode):
    """Duty eligibility is checked even when a card says 'any ship'."""
    return (type(mode) is int and mode in MODE_LABELS and supported_ship(ship)
            and (ship not in KNIFE_SHIPS or mode == COOP))


MAX_CARDS = sum(1 + sum(allowed_ship(s,m) for s in PORT_SHIPS) for m in MODE_LABELS)


def check_mode(mode):
    if type(mode) is not int or mode not in MODE_LABELS:
        raise ValueError('unknown duty battle mode')
    return mode


def dock_matches(kind, parameter_id, mode):
    check_mode(mode)
    return type(parameter_id) is int and parameter_id == MODE_IDS[mode] and kind == MODE_TYPES[mode]


def check_card(row):
    if not isinstance(row, dict) or set(row) != {'mode', 'ship_choice', 'count'}:
        raise ValueError('invalid duty card')
    check_mode(row['mode'])
    wanted = desired_ship(row['ship_choice'])
    if wanted is not None and not allowed_ship(wanted, row['mode']):
        raise ValueError('ship unavailable in this mode / 克莱贝尔仅限联合作战')
    if type(row['count']) is not int or not 1 <= row['count'] <= 999:
        raise ValueError('invalid duty count')
    return dict(row)


def freeze_plan(state):
    """No fallback to an old single ship when an explicit schedule is empty or malformed."""
    if 'daily_plan' not in state:
        n = state.get('count', 1)
        if type(n) is not int:
            raise ValueError('invalid legacy duty count')
        return [check_card(dict(mode=ASYM, ship_choice=state.get('ship_choice', 0),
                                count=max(1, min(999, n))))]
    cards = state['daily_plan']
    if not isinstance(cards, list) or not 1 <= len(cards) <= MAX_CARDS:
        raise ValueError('empty or oversized daily plan')
    result = []
    seen = set()
    for item in cards:
        row = check_card(item)
        key = (row['mode'], row['ship_choice'])
        if key in seen:
            raise ValueError('duplicate duty card')
        seen.add(key)
        result.append(row)
    return result


def sailable(card, absent):
    """A card can still be played: its ship is in port, or any eligible one for a free card.

    absent holds the ship choices this account does not own, as the mod reads them in port.
    """
    wanted = desired_ship(card['ship_choice'])
    return any(allowed_ship(ship, card['mode']) for i, ship in enumerate(SHIP_CHOICES)
               if ship is not None and i not in absent and wanted in (None, ship))


def plan_token(cards):
    data = json.dumps(cards, separators=(',', ':'), sort_keys=True).encode('ascii')
    return hashlib.sha256(data).hexdigest()


def step_at(cards, completed):
    if type(completed) is not int or completed < 0:
        raise ValueError('invalid duty cursor')
    remaining = completed
    for index, card in enumerate(cards):
        if remaining < card['count']:
            return dict(card, index=index, offset=remaining, token=plan_token(cards))
        remaining -= card['count']
    if remaining:
        raise ValueError('duty cursor beyond schedule')
    return None


def validate_step(step):
    if not isinstance(step, dict) or set(step) != {'mode', 'ship_choice', 'count', 'index', 'offset', 'token'}:
        raise ValueError('invalid scheduled step')
    check_card({k: step[k] for k in ('mode', 'ship_choice', 'count')})
    if (type(step['index']) is not int or not 0 <= step['index'] < MAX_CARDS
            or type(step['offset']) is not int or not 0 <= step['offset'] < step['count']
            or not isinstance(step['token'], str) or len(step['token']) != 64
            or any(c not in '0123456789abcdef' for c in step['token'])):
        raise ValueError('invalid scheduled step cursor')
    return step


def step_matches(state, step):
    cards = freeze_plan(state)
    validate_step(step)
    index = step['index']
    return (index < len(cards) and plan_token(cards) == step['token']
            and all(step[k] == v for k, v in cards[index].items()))


def task_step(task):
    if task and task.get('research_card'):
        return step_at([task['research_card']], 0)
    if task and task.get('daily_plan'):
        return step_at(task['daily_plan'], task['completed'])
    return None


def label(step):
    name = PORT_SHIPS.get(desired_ship(step['ship_choice']), '任意舰船')
    return f"{MODE_LABELS[step['mode']]} · {name} {step['offset'] + 1}/{step['count']}"


def requires_switch(task):
    """The cursor is advanced exactly once, after a verified battle completion."""
    cards = task.get('daily_plan')
    done = task['completed']
    if not cards or not 0 < done < task['count']:
        return False
    return step_at(cards, done - 1)['index'] != step_at(cards, done)['index']


def expected_mode(plan):
    if 'duty_step' not in plan:
        return ASYM
    return validate_step(plan['duty_step'])['mode']


def validate_requested_identity(plan, ship_id, binding):
    """Bind the requested card to both a queue admission and a later direct takeover."""
    mode = expected_mode(plan)
    if not allowed_ship(ship_id, mode):
        raise ValueError('ship is not eligible for this duty mode')
    if 'duty_step' not in plan:
        return
    step = validate_step(plan['duty_step'])
    wanted = desired_ship(step['ship_choice'])
    if wanted is not None and ship_id != wanted:
        raise ValueError('scheduled ship differs from the battle HUD')
    if not dock_matches(binding['battleType'], binding['battleTypeGameParamsId'], step['mode']):
        raise ValueError('scheduled mode differs from the battle HUD')
