"""Read-only UI feedback. A hover observation may extend one existing hold only."""
import json
from math import isfinite


def _number(v):
    return type(v) in (int, float) and abs(v) < 1e7 and isfinite(v)


def read_packet(path, run):
    # The game writes one bounded snapshot in place. Never cache a partial read.
    try:
        with path.open('rb') as handle:
            data = handle.read(2049)
        if len(data) > 2048:
            return None
        obj = json.loads(data)
    except (OSError, ValueError, RecursionError):
        return None
    if (type(obj) is dict and obj.get('schema') == 1 and obj.get('run') == run
            and type(obj.get('seq')) is int and obj['seq'] > 0):
        return obj
    return None


class MarkerFeedback:
    def __init__(self, path, run, gate, target):
        self.path, self.run, self.gate, self.target = path, run, gate, target
        stage = gate.frame['components']['global']['stage'][0]['data']
        self.stage = [stage['width'], stage['height']]
        packet = read_packet(path, run)
        self.context = (gate.world.source_session, gate.world.battle_serial)
        self.baseline = packet['seq'] if (packet and self.matches(packet) and packet.get('ui', False) is None
                                          and packet.get('start') is None) else None
        self.armed = gate.times()['now_game']
        self.episode = None
        self.status = 'unobserved'
        self.samples = 0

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
        if start != self.episode or type(ui) is not dict:
            return 'changed'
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
        packet = read_packet(self.path, self.run)
        self.samples += 1
        self.status = self.evaluate(packet, self.gate.times()['now_game'])
        return self.status == 'pending'
