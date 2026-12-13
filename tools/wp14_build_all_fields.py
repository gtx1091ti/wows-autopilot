"""WP14: build the exact shoreline distance field for every map of this build and register it.

The live binding (terrain_field.TerrainBinding.observe) needs a reviewed manifest entry for the
map's field, keyed by the minimap image digest, the client draw rectangle and the arena size.
Every archived live frame of this build (14 maps) carries mapBorder ratio=1, relativeMargin
(0, -0): the minimap covers exactly the playable square. We reproduce the client formula
(x=-margin.x*ratio, y=-margin.y*ratio) so the cache key equals the one the live frame yields.
A map whose live frame shows another rectangle simply gets no match and is reported as a
proxy downgrade at bind time (never silently).
"""
import argparse, hashlib, json, sys, time
from pathlib import Path
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.map_visualization import MapVisualizationAssets
from wows_autopilot.land_distance import LandDistance, field_cache_path, cache_field

MANIFEST = ROOT / 'output/wp-reports/C1-field-cache-bindings.json'


def live_rect(ratio=1.0, mx=0.0, my=-0.0):
    return {'available': True, 'x': -mx * ratio, 'y': -my * ratio, 'width': ratio, 'height': ratio}


def pack(field, mask, rect, w, h, field_id):
    """Export the same WLF3 worker payload the live bridge exports at bind time (offline tests use it)."""
    from types import SimpleNamespace
    from wows_autopilot.terrain_field import ShoreEdges, export_worker_field
    binding = SimpleNamespace(source='field', field=field, edges=ShoreEdges(mask, rect, w, h), mask=mask,
                              rect=dict(rect), field_id=field_id)
    return export_worker_field(ROOT / 'output/map-distance-fields/packed', binding)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--maps', nargs='*', help='space keys (default: all)')
    args = ap.parse_args()
    dims = json.loads((ROOT / 'assets/maps/13699633/static-map-dimensions.json').read_text(encoding='utf8'))['maps']
    assets = MapVisualizationAssets(ROOT)
    manifest = json.loads(MANIFEST.read_text(encoding='utf8'))
    report = []
    packed = {}
    for space, d in sorted(dims.items()):
        name = 'IDS_' + space.upper()
        if args.maps and space not in args.maps and name not in args.maps:
            continue
        visual = assets.resolve(name)
        img = (visual.get('asset') or {}).get('minimap')
        if not img:
            report.append({'map': name, 'built': False, 'reason': visual.get('missing')}); continue
        w, h = float(d['width_km']), float(d['height_km'])
        visual['drawRect'] = live_rect()
        path = field_cache_path(ROOT, visual, w, h)
        t = time.time()
        with Image.open(img['path']) as image:
            mask = np.asarray(image.getchannel('A')) > 0
        try:
            field = LandDistance(mask, visual['drawRect'], w, h)
        except ValueError as exc:  # e.g. open ocean: no shoreline at all
            report.append({'map': name, 'built': False, 'reason': str(exc), 'land_fraction': round(float(mask.mean()), 4)})
            print(report[-1], flush=True); continue
        cache_field(path, field)
        data = path.read_bytes()
        entry = {'map': name, 'source_frame': 'archived_live_mapBorder_ratio1_margin0',
                 'source_image_sha256': hashlib.sha256(Path(img['path']).read_bytes()).hexdigest(),
                 'field': path.relative_to(ROOT).as_posix(), 'sha256': hashlib.sha256(data).hexdigest(),
                 'dimensions_km': [w, h], 'spacing_km': [field.dx, field.dn]}
        manifest = [e for e in manifest if e['map'] != name] + [entry]
        packed[name] = pack(field, mask, visual['drawRect'], w, h, entry['sha256'])
        water = float((field.field > 0).mean())
        report.append({'map': name, 'built': True, 'seconds': round(time.time() - t, 1), 'grid': list(field.field.shape),
                       'water_fraction': round(water, 3), 'spacing_m': round(field.dx * 1000, 1)})
        print(report[-1], flush=True)
    MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding='utf8')
    (ROOT / 'output/wp-reports/WP14-field-build.json').write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf8')
    (ROOT / 'output/wp-reports/WP14-packed-fields.json').write_text(json.dumps(packed, indent=1), encoding='utf8')
    print('manifest entries', len(manifest))


if __name__ == '__main__':
    main()
