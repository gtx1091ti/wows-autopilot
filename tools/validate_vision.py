"""Validate on actual saved frames plus explicit image perturbations.

No captured pixels leave the machine. Reports do not imply live battle ability.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.vision import PortReader


def main():
    reader = PortReader()
    checks = []
    expected = {
        'port': {'phase': 'port', 'ship': 'Schlieffen', 'mode': 'asymmetric', 'next_box_remaining': 9260,
                 'daily_xp': None, 'completion_verified': False},
        'daily-panel': {'phase': 'daily_panel', 'daily_xp': 3240, 'daily_goal': 37000,
                        'daily_thresholds': [2000, 12500, 37000], 'completion_verified': False},
        'daily-panel-holdout': {'phase': 'daily_panel', 'daily_xp': 3240, 'daily_goal': 37000,
                                'daily_thresholds': [2000, 12500, 37000], 'completion_verified': False},
    }
    for name, fields in expected.items():
        result = reader.read(ROOT / 'evidence' / 'frames' / f'{name}.png')
        failures = {k: {'expected': v, 'actual': result['parsed'].get(k)}
                    for k, v in fields.items() if result['parsed'].get(k) != v}
        checks.append({'name': name, 'source': 'real_game_frame', 'passed': not failures,
                       'failures': failures, 'result': result})
    # A blank frame must not become a valid port/daily reading.
    from PIL import Image
    blank = ROOT / 'output' / 'vision-blank.png'
    Image.new('RGB', (2560, 1440), '#203040').save(blank)
    result = reader.read(blank)
    checks.append({'name': 'synthetic-blank', 'source': 'synthetic_negative',
                   'passed': result['parsed']['phase'] == 'unknown' and not result['parsed']['completion_verified'],
                   'result': result})
    report = {'passed': all(c['passed'] for c in checks), 'checks': checks,
              'scope': 'port and daily-panel OCR at 2560x1440; one account, one ship, one XP value',
              'battle_perception_verified': False, 'autonomous_loop_verified': False,
              'cloud_inference_calls': 0}
    path = ROOT / 'output' / 'vision-validation.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k != 'checks'}, ensure_ascii=False))
    for check in checks:
        print(check['name'], check['passed'], round(check['result']['processing_ms']), 'ms', check.get('failures', {}))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
