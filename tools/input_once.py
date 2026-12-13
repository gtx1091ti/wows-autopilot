"""Bounded, explicitly invoked native input for supervised calibration.

Not an autonomous runner. Current visible game state must be inspected before
choosing coordinates/keys. Window identity and foreground are checked natively.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.windows_input import BoundedInput, Win32Backend, WindowBinding


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--binding', type=Path, default=ROOT / 'evidence/live-window.json')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--key')
    group.add_argument('--click', type=int, nargs=2)
    group.add_argument('--aim', type=int, nargs=2)
    parser.add_argument('--ctrl', action='store_true')
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--duration', type=float, default=.06)
    parser.add_argument('--settle', type=float, default=.8)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 4 or not 0 <= args.settle <= 5:
        parser.error('repeat must be 1..4 and settle 0..5 seconds')
    binding = WindowBinding(**json.loads(args.binding.read_text(encoding='utf-8')))
    backend = Win32Backend(binding)
    io = BoundedInput(backend)
    entry = {'wall_time': time.time(), 'binding': binding.hwnd, 'key': args.key,
             'click': args.click, 'aim': args.aim, 'ctrl': args.ctrl,
             'repeat': args.repeat, 'duration': args.duration, 'ui_effect_verified': False}
    try:
        for _ in range(args.repeat):
            if args.key:
                io.key_pulse(args.key, args.duration)
            elif args.click:
                io.click(tuple(args.click), ctrl=args.ctrl, duration=args.duration)
            else:
                io.aim_step(*args.aim)
            time.sleep(.06)
        entry['input_inserted'] = True
        time.sleep(args.settle)
    except Exception as error:
        entry['error'] = str(error)
        raise
    finally:
        with (ROOT / 'output/native-input-log.jsonl').open('a', encoding='utf-8') as output:
            output.write(json.dumps(entry) + '\n')
    print(json.dumps(entry))


if __name__ == '__main__':
    main()
