"""Compress closed battle records in place without changing replay formats."""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.archive_storage import compress_tree


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT/'evidence/telemetry/trials')
    parser.add_argument('--report', type=Path, default=ROOT/'output/archive-storage-compression.json')
    args = parser.parse_args()
    last = time.monotonic()
    def progress(path, report):
        nonlocal last
        if time.monotonic()-last >= 10:
            print(json.dumps({'verified_files': len(report['files']), 'errors': len(report['errors']),
                              'saved_mib': round((report['before_bytes']-report['after_bytes'])/2**20, 1),
                              'current': path}), flush=True)
            last = time.monotonic()
    result = compress_tree(args.root, progress=progress)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps({k: v for k, v in result.items() if k != 'files'}, indent=2), flush=True)
    return bool(result['errors'])


if __name__ == '__main__':
    raise SystemExit(main())
