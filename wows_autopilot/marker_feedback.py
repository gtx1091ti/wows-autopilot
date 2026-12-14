"""Read-only UI feedback. A hover observation may extend one existing hold only."""
import json
from math import isfinite


_UI_REJECTIONS = frozenset((
    'stage_missing', 'over_gui', 'gui_unknown', 'outside_stage', 'handler_missing',
    'handler_ambiguous', 'positions_unavailable', 'ships_unavailable',
    'handler_not_visible', 'markers_ambiguous',
))


def _number(v):
    return type(v) in (int, float) and abs(v) < 1e7 and isfinite(v)


def _read_packet(path, run):
    try:
        with path.open('rb') as handle:
            data = handle.read(2049)
    except (OSError, ValueError):
        return None, 'io'
    if len(data) > 2048:
        return None, 'oversize'
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        return None, 'decode' if data else 'empty'
    if (type(obj) is dict and type(obj.get('schema')) is int and obj['schema'] == 1 and obj.get('run') == run
            and type(obj.get('seq')) is int and obj['seq'] > 0):
        return obj, None
    return None, 'schema_or_run'


def read_packet(path, run):
    return _read_packet(path, run)[0]


class MarkerFeedback:
    def __init__(self, path, run, gate, target):
        self.path, self.run, self.gate, self.target = path, run, gate, target
        stage = gate.frame['components']['global']['stage'][0]['data']
        self.stage = [stage['width'], stage['height']]
        self.retry_reason = None
        self.failure = None
        packet = self._snapshot()
        self.context = (gate.world.source_session, gate.world.battle_serial)
        self.baseline = packet['seq'] if (packet and self.matches(packet) and packet.get('ui', False) is None
                                          and packet.get('start') is None) else None
        if self.baseline is None and not self.failure:
            self.failure = 'no_idle_baseline'
        self.armed = gate.times()['now_game']
        self.episode = None
        self.status = 'unobserved'
        self.samples = 0

    def _snapshot(self):
        # The producer truncates the file before writing. One immediate re-open
        # per gesture, never a sleep or fallback to the previous UI snapshot.
        packet, reason = _read_packet(self.path, self.run)
        if reason in ('empty', 'decode') and self.retry_reason is None:
            self.retry_reason = reason
            packet, reason = _read_packet(self.path, self.run)
        self.failure = reason
        return packet

    def matches(self, packet):
        return ((packet.get('session'),packet.get('battle_serial')) == self.context
                and type(packet.get('battle_serial')) is int)

    def evaluate(self, packet, now):
        if self.baseline is None or packet is None or not self.matches(packet) or packet['seq'] <= self.baseline:
            return 'unavailable'
        start, stamp, ui = packet.get('start'), packet.get('t'), packet.get('ui')
        # Same Ctrl episode, post-move data only. Never follow a new activation.
        if not (_number(start) and _number(stamp) and self.armed-.020 <= start <= self.armed+.080
                and start <= stamp and stamp >= self.armed+.04 and -.010 <= now-stamp <= .040
                and self.armed <= now <= self.armed+.245):
            return 'stale'
        if self.episode is None:
            self.episode = start
        if start != self.episode:
            return 'changed'
        if type(ui) is not dict:
            # Previous clients used null for every rejection. Never copy
            # unrecognised values from a feedback file into a replay.
            self.failure = ui if type(ui) is str and ui in _UI_REJECTIONS else 'ui_missing'
            return 'unavailable'
        if (ui.get('geometry') != 'observed' or ui.get('stage') != self.stage
                or ui.get('over_gui') is not False or type(ui.get('nearest')) is not list):
            return 'blocked'
        ids = ui.get('selectedMouseHandler')
        if ids != [] and ids != [self.target]:
            return 'foreign' if isinstance(ids, list) else 'unavailable'
        rows = [r for r in ui['nearest'] if type(r) is dict and r.get('id') == self.target]
        if len(rows) != 1:
            return 'absent'
        dx, dy = rows[0].get('dx'), rows[0].get('dy')
        if not (_number(dx) and _number(dy) and abs(dx) <= 6 and abs(dy+25) <= 6):
            return 'moved'
        return 'selected' if ids else 'pending'

    def pending(self):
        packet = self._snapshot() if self.baseline is not None else None
        self.samples += 1
        self.status = self.evaluate(packet, self.gate.times()['now_game'])
        if self.status == 'unavailable' and not self.failure:
            self.failure = ('context' if not self.matches(packet) else
                            'no_new_sample' if packet['seq'] <= self.baseline else 'handler')
        return self.status == 'pending'
