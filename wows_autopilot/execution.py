"""Execution boundary and feedback ledger. No synthetic OS input implementation."""
from dataclasses import dataclass

from .model import Action, Observation


@dataclass(frozen=True)
class Capabilities:
    screenshot: bool = False
    key_press: bool = False
    click: bool = False
    modifier_click: bool = False
    timed_key_hold: bool = False
    relative_mouse: bool = False


REQUIRED = {
    'secondary_lock': ('modifier_click',),
    'main_fire': ('click',),
    'consumable': ('key_press',),
    'navigate': ('key_press',),
    'queue': ('click',),
    'return_port': ('click',),
    'read_daily_progress': ('click',),
}


class Gate:
    def __init__(self, capabilities: Capabilities):
        self.capabilities = capabilities
        self.pending = {}
        self.used_frames = set()
        self.context = None

    def check(self, action: Action, obs: Observation, now: float):
        context = (obs.daily_period, obs.battle_id, obs.phase)
        if context != self.context:
            self.context = context
            self.pending.clear()
            self.used_frames.clear()
        if not obs.focused or action.frame_id != obs.frame_id or not obs.observed_at <= now <= action.expires_at:
            return False, 'observation expired, changed, or lost focus'
        if obs.frame_id in self.used_frames:
            return False, 'refresh observation after each input'
        if action.kind not in REQUIRED:
            return False, 'unknown action'
        missing = [name for name in REQUIRED[action.kind] if not getattr(self.capabilities, name)]
        if missing:
            return False, 'missing capability: ' + ', '.join(missing)
        if action.kind in ('navigate', 'main_fire', 'secondary_lock', 'consumable') and obs.phase != 'battle':
            return False, 'not in battle'
        token = (action.kind, action.payload.get('name', ''))
        if token in self.pending:
            return False, 'previous action awaits observed acknowledgment'
        return True, 'ready'

    def submitted(self, action, now):
        self.used_frames.add(action.frame_id)
        self.pending[(action.kind, action.payload.get('name', ''))] = (action, now)
        # Bound memory; monotonic frame IDs must be provided by the observer.
        if len(self.used_frames) > 256:
            self.used_frames = {action.frame_id}

    def acknowledge(self, obs):
        """Clear only explicitly observable outcomes. Timeout is not success."""
        completed = []
        for token, (action, submitted_at) in list(self.pending.items()):
            if obs.observed_at <= submitted_at:
                continue
            success = False
            if obs.own:
                if action.kind == 'secondary_lock':
                    success = obs.own.secondary_target == action.payload['target_id']
                elif action.kind == 'consumable':
                    c = obs.own.consumables.get(action.payload['name'])
                    success = c is not None and (c.active or not c.ready)
                elif action.kind == 'main_fire':
                    success = not obs.own.main_ready
            if action.kind == 'queue':
                success = obs.phase in ('queue', 'loading', 'battle')
            elif action.kind == 'return_port':
                success = obs.phase == 'port'
            if success:
                completed.append(action.kind)
                del self.pending[token]
        return completed

    def overdue(self, now, timeout=3.0):
        return [a.kind for a, submitted_at in self.pending.values() if now - submitted_at >= timeout]


class AgentBudget:
    """No network calls. Budget reservation precedes optional external requests."""
    def __init__(self, limit=0, cooldown=30.0):
        self.limit, self.cooldown = limit, cooldown
        self.spent = 0
        self.last = float('-inf')
        self.pending = False

    def reserve(self, now, estimated_cost):
        if estimated_cost <= 0 or self.pending or now - self.last < self.cooldown or self.spent + estimated_cost > self.limit:
            return False
        self.spent += estimated_cost
        self.last, self.pending = now, True
        return True

    def finish(self):
        self.pending = False
