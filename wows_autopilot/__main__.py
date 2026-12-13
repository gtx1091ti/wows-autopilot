import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .evaluate import run_matrix
from .model import decode_observation
from .policy import Controller


def main():
    parser = argparse.ArgumentParser(description='Offline policy development; no game inputs')
    sub = parser.add_subparsers(dest='command', required=True)
    matrix = sub.add_parser('evaluate')
    matrix.add_argument('--output', type=Path, default=Path('output/scenario-matrix.json'))
    replay = sub.add_parser('replay')
    replay.add_argument('input', type=Path, help='JSONL normalized observations (not binary .wowsreplay)')
    args = parser.parse_args()
    if args.command == 'evaluate':
        print(json.dumps(run_matrix(args.output), ensure_ascii=False, indent=2))
    else:
        controller = Controller()
        for line in args.input.read_text(encoding='utf-8').splitlines():
            obs = decode_observation(json.loads(line))
            print(json.dumps(asdict(controller.decide(obs, obs.observed_at)), ensure_ascii=False))


if __name__ == '__main__':
    main()
