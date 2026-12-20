"""Build a standalone, offline UI study. Only the two supported IDs can leave a port snapshot."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.ship_identity import PORT_SHIPS  # noqa: E402


def catalog(path: Path | None) -> dict:
    data = dict(supported=[dict(id=str(k), name=v) for k, v in PORT_SHIPS.items()],
                owned=[], modes=[], supplied=path is not None, recorded=None)
    if path is None:
        return data
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("Unexpected port snapshot size")
    src = json.loads(path.read_bytes())
    if (src.get('schema') != 1 or src.get('read_only') is not True or
            src.get('in_battle') is not False or not src.get('changes')):
        raise ValueError("Expected a PortObserver snapshot outside battle")
    inv = src['changes'][-1]['fields']['inventory']
    ships, modes = inv['ships'], inv['modes']
    ids = [s.get('id') for s in ships if type(s.get('id')) is int and s.get('locked') is False]
    data['owned'] = [str(i) for i in PORT_SHIPS if ids.count(i) == 1]
    for code, name in [('asymmetric', 'EventBattle'), ('cooperative', 'CooperativeBattle')]:
        matches = [m for m in modes if m.get('type') == name and (
            name == 'CooperativeBattle' or m.get('event') == 'PCVE027')]
        if len(matches) != 1:
            continue
        m = matches[0]
        if type(m.get('status')) is not int or m['status'] != 0:
            continue
        if code == 'asymmetric' and m.get('battleTypeGameParamId') != 4266503088:
            continue
        data['modes'].append(code)
    data['recorded'] = datetime.fromtimestamp(src['at'], timezone.utc).strftime('%Y-%m-%d')
    return data


def build(target: Path, snapshot: Path | None, pool='extended', view='edit') -> Path:
    data = catalog(snapshot)
    data.update(pool=pool, view=view)
    output = (HERE / 'layout.html').read_text(encoding='utf-8')
    resources = {'FIXTURE': json.dumps(data, ensure_ascii=True).replace('<', r'\u003c')}
    for item in ('planner.css', 'scene.svg', 'art.js', 'model.js', 'app.js'):
        resources[item] = (HERE / item).read_text(encoding='utf-8')
    for name, contents in resources.items():
        token = '<!--@'+name+'-->'
        if output.count(token) != 1:
            raise ValueError('template error: ' + name)
        output = output.replace(token, contents)
    if '<!--@' in output:
        raise ValueError('unresolved template input')
    target = target.resolve()
    if target.suffix.lower() != '.html' or target == HERE/'layout.html' or target == snapshot:
        raise ValueError('choose an HTML output file')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(output.encode('utf-8'))
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, help='Optional recorded local port-observation.json')
    parser.add_argument('--pool', default='extended', choices=['extended','port','pair','empty'])
    parser.add_argument('--view', default='edit', choices=['edit','summary','start','review','settings'])
    parser.add_argument('--out', type=Path, default=ROOT/'output'/'duty-planner'/'index.html')
    args = parser.parse_args()
    print(build(args.out, args.snapshot, args.pool, args.view))
