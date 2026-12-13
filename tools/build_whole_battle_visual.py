"""Compact saved public observations and executor events for offline playback.

Never reads environment truth or scene enemy locations into the visual.
"""
import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIS = Path('output/whole-battle-replay.html')
SOURCES = [
    'open-32-complete', 'islands-36-complete', 'wide-48x36-transfer',
    'torpedo-run-crossing-32', 'original-failure-layout',
]


def number(value, digits=2):
    return round(value, digits) if isinstance(value, (int, float)) and math.isfinite(value) else None


def compact(path):
    payload = path.read_bytes()
    report = json.loads(payload)
    scene = report['scene']
    public_map = scene['map']
    result = {
        'id': scene['id'], 'title': scene['title'],
        'width': public_map['widthKm'], 'height': public_map['heightKm'],
        'islands': [[o['x'], o['n'], o['radiusKm']] for o in public_map.get('obstacles', [])],
        'rows': [], 'events': [], 'nodes': [],
        'sourceSha256': hashlib.sha256(payload).hexdigest(),
    }
    seen = set()
    removed = set()
    last_ammo = None
    last_repair = None
    last_ammo_at = last_repair_at = None
    for index, row in enumerate(report['rows']):
        own = row['own']
        applied = row['applied']
        combo = row.get('combo') or {}
        if 'mainAmmo' in row:
            last_ammo, last_ammo_at = row['mainAmmo'], row['t']
        if 'repair' in row:
            last_repair, last_repair_at = row['repair'], row['t']
        enemies = [[e['id'], e.get('kind'), number(e['x'], 3), number(e['n'], 3),
                    number(e['h'], 1), number(e.get('speed'), 1), number(e.get('health')),
                    number(e.get('maxHealth')), bool(e.get('visible', True)), number(e.get('uncertainty', 0))]
                   for e in row.get('enemies', [])]
        for e in enemies:
            if e[8] and e[0] not in seen:
                seen.add(e[0])
                result['nodes'].append([index, row['t'], '首次记录见 ' + e[0]])
        confirmed = row.get('confirmedRemovedIds', [])
        for identity in confirmed:
            if identity not in removed:
                removed.add(identity)
                result['nodes'].append([index, row['t'], '确认击沉 ' + identity])
        repair = None if last_repair is None else [last_repair.get('num'), last_repair.get('currentState'),
                 last_repair.get('activations'), number(last_repair.get('activeUntil')),
                 number(last_repair.get('readyAt')), last_repair_at]
        result['rows'].append({
            't': row['t'],
            'o': [number(own['x'], 3), number(own['n'], 3), number(own['h'], 1), number(own['speed'], 1),
                  applied['gear'], applied['rudder'], number(own['rudder']), number(row['health']), number(own['maxHealth'])],
            'c': [combo.get('target'), combo.get('side'), combo.get('mode'), combo.get('gear')],
            'a': last_ammo, 'aa': last_ammo_at,
            'b': [[number(max(0, b['readyAt']-row['t']), 1), b.get('available', False)] for b in row['bank']],
            'e': enemies,
            'q': [[q['id'], number(q['x'], 3), number(q['n'], 3), number(q['h'], 1)] for q in row.get('torpedoes', [])],
            'p': repair, 'phase': row.get('phase'), 'status': row.get('battleStatus'),
            'removed': confirmed, 'main': [row.get('mainTargetId'), row.get('mainHold')],
        })
    for event in report.get('executionEvents', []):
        if event.get('kind') != 'main_salvo':
            continue
        result['events'].append([number(event['at'], 2), event['targetId'], event['barrels'], event['ammo'], event.get('mountIndices', [])])
    result['nodes'].insert(0, [0, 0, '出发'])
    for event in result['events']:
        index = next((i for i, row in enumerate(result['rows']) if row['t'] >= event[0]-0.01), len(result['rows'])-1)
        result['nodes'].append([index, event[0], f'主炮 {event[2]} 炮 → {event[1]}'])
    last = result['rows'][-1]
    result['nodes'].append([len(result['rows'])-1, last['t'], '模型判定：胜利' if last['status'] == 'victory' else '记录结束'])
    result['nodes'].sort(key=lambda n: (n[1], n[2]))
    return result


def build(destination=VIS):
    cases = [compact(ROOT/'output/full-battle'/f'{name}-incoming.json') for name in SOURCES]
    text = destination.read_text(encoding='utf-8')
    payload = json.dumps({'cases': cases}, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    text, count = re.subn(r'(<script type="application/json" id="whole-battle-data">)[\s\S]*?(</script>)',
                         lambda m: m[1]+payload+m[2], text)
    assert count == 1 and len(text.encode('utf-8')) < 1_000_000
    destination.write_text(text, encoding='utf-8')
    return {'cases': len(cases), 'rows': sum(len(c['rows']) for c in cases), 'bytes': destination.stat().st_size, 'path': str(destination)}


if __name__ == '__main__':
    print(json.dumps(build(Path(sys.argv[1]) if len(sys.argv)>1 else VIS)))
