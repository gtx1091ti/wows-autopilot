"""Replay actual saved OCR frames through the daily coordinator, without input.

Replay clock values are synthetic. They are not proof of current live freshness.
"""
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.daily_cycle import CaptureStamp, DailyCycle
from wows_autopilot.vision import PortReader


def main():
    reader, cycle = PortReader(), DailyCycle()
    names = ('port', 'daily-panel', 'daily-panel-holdout', 'port')
    expected = ('read_daily_progress', 'observe_again', 'return_port', 'combat_not_ready')
    cache, rows = {}, []
    for index, (name, operation) in enumerate(zip(names, expected), 1):
        if name not in cache:
            cache[name] = reader.read(ROOT / 'evidence' / 'frames' / f'{name}.png')
        parsed = cache[name]['parsed']
        stamp = CaptureStamp('offline-replay', f'replay-frame-{index}', float(index), 'fixture-account')
        intent = cycle.decide(parsed, stamp, float(index), combat_ready=False)
        rows.append({'frame': name, 'frame_sha256': cache[name]['frame_sha256'],
                     'replay_capture_stamp': asdict(stamp), 'intent': asdict(intent),
                     'expected': operation, 'passed': intent.operation == operation})
    report = {'passed': all(row['passed'] for row in rows), 'steps': rows,
              'evidence_kind': 'saved_real_frame_replay_with_synthetic_clock',
              'game_inputs_sent': 0, 'live_cycle_verified': False,
              'remaining_to_third_box_from_saved_frames': rows[-1]['intent']['remaining_xp']}
    target = ROOT / 'output' / 'daily-cycle-validation.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
