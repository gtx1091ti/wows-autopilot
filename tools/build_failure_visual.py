"""Embed causal offline branches in the failure-review conversation fragment."""
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIS = Path('output/failure-engagement-review.html')


def compact_case(branch):
    case = branch.get('case', branch)
    rows = []
    for row in case['rows']:
        own = row['own']
        # Intentionally serialize only observations stored in this causal row,
        # never scene.enemies, truth, an event schedule or future observations.
        enemies = []
        for enemy in row.get('enemies', []):
            enemies.append({
                'id': enemy['id'], 'kind': enemy.get('kind'),
                'x': round(enemy['x'], 3), 'n': round(enemy['n'], 3),
                'h': round(enemy['h'], 1), 'speed': round(enemy.get('speed', 0), 1),
                'visible': bool(enemy.get('visible', True)),
                'uncertainty': round(enemy.get('uncertainty', 0), 3),
            })
        rows.append({
            't': row['t'],
            'own': {key: round(own[key], 3 if key in ('x', 'n') else 1) for key in ('x', 'n', 'h', 'speed')},
            'combo': {key: value for key, value in row['combo'].items() if key in ('target', 'side', 'angle', 'heading', 'gear', 'mode')},
            'phase': row.get('phase'),
            'enemies': enemies,
        })
    return {'id': branch['id'], 'label': branch.get('label', branch['id']), 'rows': rows}


def build(source, destination=VIS):
    report = json.loads(Path(source).read_text(encoding='utf-8'))
    branches = [compact_case(b) for b in report['branches']]
    if not branches or any(not b['rows'] for b in branches):
        raise ValueError('nonempty causal branch rows required')
    size = report.get('size', 32)
    data = {
        'size': size,
        'duration': max(b['rows'][-1]['t'] for b in branches),
        'defaultTime': report.get('defaultTime', 0),
        'nodes': report.get('nodes', []),
        'branches': branches,
    }
    if report.get('bounds'):
        data['bounds'] = report['bounds']
    else:
        points = [r['own'] for b in branches for r in b['rows']]
        points += [e for b in branches for r in b['rows'] for e in r['enemies']]
        # A fixed viewport shared by branches, fitted to actually stored
        # observations. This affects presentation only and supplies no objects.
        data['bounds'] = {
            'xmin': max(-size/2, math.floor((min(p['x'] for p in points)-1.5)/2)*2),
            'xmax': min(size/2, math.ceil((max(p['x'] for p in points)+1.5)/2)*2),
            'nmin': max(-size/2, math.floor((min(p['n'] for p in points)-1.5)/2)*2),
            'nmax': min(size/2, math.ceil((max(p['n'] for p in points)+1.5)/2)*2),
        }
    fragment = destination.read_text(encoding='utf-8')
    embedded = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    embedded = embedded.replace('</', '<\\/')
    fragment, count = re.subn(
        r'(<script type="application/json" id="failure-data">)[\s\S]*?(</script>)',
        lambda match: match[1] + embedded + match[2], fragment,
    )
    assert count == 1
    assert len(fragment.encode('utf-8')) < 1_000_000
    destination.write_text(fragment, encoding='utf-8')
    return {'branches': len(branches), 'rows': sum(len(b['rows']) for b in branches), 'bytes': destination.stat().st_size, 'path': str(destination)}


if __name__ == '__main__':
    print(json.dumps(build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT/'output/failed-engagement-comparison.json', Path(sys.argv[2]) if len(sys.argv) > 2 else VIS)))
