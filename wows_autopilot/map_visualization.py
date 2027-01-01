"""Source-bound local minimap assets for a north-up normalized battlefield.

The UI background transform is not a terrain/world collision calibration, and
terrain chunk counts are never promoted to metric battle dimensions or spawns.
"""
from .client_data import profile as client_profile
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
import struct

from .map_catalog import canonical_space
from .world_state import component_rows


def png_size(payload):
    if len(payload) < 33 or payload[:8] != b'\x89PNG\r\n\x1a\n' or payload[12:16] != b'IHDR':
        raise ValueError('valid PNG header required')
    width, height = struct.unpack('>II', payload[16:24])
    if not 0 < width <= 16384 or not 0 < height <= 16384:
        raise ValueError('bounded PNG dimensions required')
    return width, height


def map_key(name):
    if not isinstance(name, str):
        raise ValueError('map name must be a string')
    if re.fullmatch(r'[A-Za-z0-9_]+', name):
        name = 'spaces/'+name
    return canonical_space(name)


class MapVisualizationAssets:
    def __init__(self, root, build=None):
        if build is None:build=client_profile.build()
        self.root = client_profile.data_root(Path(root).resolve())
        self.build = str(build)
        if not re.fullmatch(r'[0-9]{1,24}', self.build):
            raise ValueError('numeric build identity required')
        self.base = self.root/'assets/maps'/self.build
        catalog = self.root/'output/map-catalog.json'
        self.catalog = json.loads(catalog.read_text(encoding='utf-8')) if catalog.exists() else {'build': self.build, 'maps': {}}
        if self.catalog.get('build') != self.build:
            raise ValueError('map catalog build mismatch')
        self._images = {}
        self.ui_sources = {}
        binding = self.base/'visualization-ui-bindings.json'
        if binding.exists():
            bound = json.loads(binding.read_text(encoding='utf-8'))
            if bound.get('build') != self.build:
                raise ValueError('minimap UI binding build mismatch')
            for record in bound.get('resources', []):
                source = (self.root/record['relative_path']).resolve()
                if not source.is_relative_to(self.root) or not source.is_file():
                    raise ValueError('minimap UI binding source unavailable')
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                if digest != record['sha256']:
                    raise ValueError('minimap UI binding source hash mismatch')
                self.ui_sources[record['resource']] = digest

    def _folder(self, key):
        entry = self.catalog.get('maps', {}).get(key)
        if entry:
            resource = entry.get('resource_space')
            if not isinstance(resource, str) or map_key(resource) != key:
                raise ValueError('catalog map identity mismatch')
            return self.base/resource.split('/')[-1], entry
        matches = [p for p in self.base.iterdir() if p.is_dir() and map_key(p.name) == key] if self.base.exists() else []
        if len(matches) == 1:
            return matches[0], {'resource_space': 'spaces/'+matches[0].name, 'reference_metrics': []}
        return None, None

    def _image(self, folder, name, resources):
        path = (folder/name).resolve()
        expected = resources.get(name)
        if not expected or not path.is_file():
            return None
        if not path.is_relative_to(self.base.resolve()):
            raise ValueError('map image escapes asset directory')
        stat = path.stat()
        signature = (str(path), stat.st_mtime_ns, stat.st_size, expected.get('sha256'))
        if signature not in self._images:
            payload = path.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest != expected.get('sha256') or len(payload) != expected.get('bytes'):
                raise ValueError('map image hash/length mismatch: '+name)
            width, height = png_size(payload)
            self._images[signature] = {'path': str(path), 'relative_path': path.relative_to(self.root).as_posix(),
                'sha256': digest, 'bytes': len(payload), 'width_px': width, 'height_px': height,
                'resource': expected.get('resource')}
        return dict(self._images[signature])

    def _draw_rect(self, key, frame):
        result = {'available': False, 'x': None, 'y': None, 'width': None, 'height': None,
            'coordinate_frame': 'normalized_minimap_x_right_y_down',
            'source': 'client MinimapBG uses ratio and relativeMargin; ship markers use normalized mapPosition',
            'formula': 'x=-relativeMargin.x*ratio; y=-relativeMargin.y*ratio; width=height=ratio',
            'world_terrain_transform_verified': False}
        if frame is None:
            return dict(result, reason='same_frame_map_border_required')
        if len(self.ui_sources) != 2:
            return dict(result, reason='versioned_minimap_ui_formula_sources_required')
        info = component_rows(frame, 'battleInfo')
        try:
            observed_key = map_key(info[0].get('mapName')) if len(info) == 1 else None
        except ValueError:
            observed_key = None
        if (str(frame.get('game_version', '')).split(',')[-1].strip() != self.build or observed_key != key):
            return dict(result, reason='frame_map_or_build_mismatch')
        groups = (frame.get('components') or {}).get('global') or {}
        minimap, border = groups.get('minimap'), groups.get('mapBorder')
        if (not isinstance(minimap, list) or len(minimap) != 1 or not isinstance(border, list) or len(border) != 1 or
                type(minimap[0].get('entity_id')) is not int or minimap[0]['entity_id'] != border[0].get('entity_id')):
            return dict(result, reason='unique_same_entity_minimap_border_unavailable')
        data = border[0].get('data') or {}
        ratio, margin = data.get('ratio'), data.get('relativeMargin') or {}
        numbers = (ratio, margin.get('x'), margin.get('y'))
        if (any(type(v) not in (int, float) or not isfinite(v) for v in numbers) or not 0 < ratio <= 16 or
                abs(margin['x']) > 4 or abs(margin['y']) > 4):
            return dict(result, reason='invalid_map_background_transform')
        return dict(result, available=True, x=-margin['x']*ratio, y=-margin['y']*ratio, width=ratio, height=ratio,
            source_frame=frame.get('sequence'), source_session=frame.get('session'), battle_serial=frame.get('battle_serial'),
            frame_utc=frame.get('utc'), ratio_is_metric_aspect_ratio=False, ui_formula_source_hashes=dict(self.ui_sources))

    def resolve(self, map_name, frame=None, scenario=None, battle_type=None, mode_parameter_id=None):
        key = map_key(map_name)
        folder, entry = self._folder(key)
        result = {'state': 'map_assets_unavailable', 'build': self.build, 'map_name': map_name, 'space': key,
            'asset': {'minimap': None, 'water': None}, 'drawRect': self._draw_rect(key, frame),
            'metric': None, 'metricReferences': [], 'spawns': {'available': False, 'points': [],
                'reason': 'no scenario-bound spawn evidence; space.settings.startPosition is not promoted to a ship spawn'},
            'boundary': {'coordinate_frame': 'normalized_minimap_x_right_y_down',
                'rectangle': {'x': 0., 'y': 0., 'width': 1., 'height': 1.},
                'source': 'client minimap display rectangle', 'metric_boundary_verified': False},
            'missing': [], 'navigation_verified': False, 'ballistic_occlusion_verified': False,
            'height_units_verified': False, 'grid_world_transform_verified': False}
        if folder is None:
            result['missing'].append('unknown_map')
            return result
        path = folder/'visualization-manifest.json'
        if not path.exists():
            path = folder/'manifest.json'
        if not path.exists():
            result['missing'].append('minimap_manifest_not_extracted')
            return result
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if str(manifest.get('build')) != self.build or map_key(manifest.get('space')) != key:
            raise ValueError('map asset manifest identity mismatch')
        resources = manifest.get('resources') or {}
        for layer, filename in (('minimap', 'minimap.png'), ('water', 'minimap_water.png')):
            result['asset'][layer] = self._image(folder, filename, resources)
            if result['asset'][layer] is None:
                result['missing'].append(filename)
        result['manifest'] = {'relative_path': path.relative_to(self.root).as_posix(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'package': manifest.get('package')}
        references = entry.get('reference_metrics') or []
        result['metricReferences'] = references
        matches = [m for m in references if m.get('scenario') == scenario and m.get('battle_type') == battle_type and
                   m.get('mode_parameter_id') == mode_parameter_id]
        if len(matches) == 1:
            result['metric'] = dict(matches[0], status='historical_scenario_reference_not_fresh_runtime_metric')
        terrain = entry.get('terrain') or {}
        result['boundary']['terrain_chunk_bounds'] = terrain.get('raw_chunk_bounds')
        terrain_manifest = manifest
        original = folder/'manifest.json'
        if original.exists() and original != path:
            candidate = json.loads(original.read_text(encoding='utf-8'))
            if str(candidate.get('build')) == self.build and map_key(candidate.get('space')) == key:
                terrain_manifest = candidate
        result['terrain'] = {'decoded_grid': terrain_manifest.get('decoded_grid'),
            'height_grid_present': (folder/'heights.f32').is_file(),
            'raw_extents_are_not_battle_kilometers': True}
        result['state'] = 'map_assets_available' if result['asset']['minimap'] else 'map_assets_unavailable'
        return result

    def image_path(self, map_name, layer='minimap'):
        if layer not in ('minimap', 'water'):
            raise ValueError('unknown map image layer')
        image = self.resolve(map_name)['asset'][layer]
        return Path(image['path']) if image else None
