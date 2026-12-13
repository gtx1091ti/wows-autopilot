"""Build nominal map dimensions from already extracted local space.settings."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.static_map_dimensions import build_static_map_dimensions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--build', default='13699633')
    args = parser.parse_args()
    result = build_static_map_dimensions(args.root, args.build)
    destination = args.root/'assets/maps'/args.build/'static-map-dimensions.json'
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'path': str(destination), 'maps': len(result['maps']),
        'build': args.build, 'scope': result['scope']}))


if __name__ == '__main__':
    main()
