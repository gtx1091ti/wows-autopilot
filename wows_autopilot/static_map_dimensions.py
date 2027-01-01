"""Versioned nominal map dimensions and the current minimap image crop.

The chunk inset is a documented space-size formula, not a square-map guess.
Native origin remains a renderer convention until checked against owned points.
"""
from .client_data import profile as client_profile
import copy
import hashlib
import json
from math import isfinite, isclose
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from .map_catalog import parse_terrain_bounds
from .map_visualization import MapVisualizationAssets, map_key
from .world_state import component_rows

NATIVE_UNIT_KM = .03
FORMULA_SOURCE = 'https://github.com/landaire/wows-toolkit/blob/main/crates/minimap-renderer/src/assets.rs#L122-L136'
ORIGIN_SOURCE = 'https://github.com/landaire/wows-toolkit/blob/main/crates/minimap-renderer/src/map_data.rs'
UNIT_SOURCE = 'https://github.com/landaire/wows-toolkit/blob/main/docs/BALLISTICS.md'

def load_default_static_maps(build=None):
    if build is None:build=client_profile.build()
    root=client_profile.data_root()
    path=root/'assets/maps'/str(build)/'static-map-dimensions.json'
    return StaticMapDimensions(root,build) if path.is_file() else None


def nominal_dimensions_from_settings(payload):
    """Keep X and Z independent; four border chunks are excluded on each axis."""
    terrain = parse_terrain_bounds(payload)
    elements = list(ET.fromstring(payload).iter('chunkSize'))
    values = [float(element.text.strip()) for element in elements]
    if values and (any(not isfinite(v) or v <= 0 for v in values) or len(set(values)) != 1):
        raise ValueError('invalid or conflicting chunkSize')
    size = values[0] if values else 100.
    width = (terrain['chunk_count_x'] - 4) * size
    height = (terrain['chunk_count_y'] - 4) * size
    if not all(isfinite(v) and 0 < v * NATIVE_UNIT_KM <= 200 for v in (width, height)):
        raise ValueError('invalid playable nominal dimensions')
    return {'width_native': width, 'height_native': height,
        'width_km': width * NATIVE_UNIT_KM, 'height_km': height * NATIVE_UNIT_KM,
        'chunk_size_native': size, 'chunk_size_explicit': bool(values),
        'raw_chunk_bounds': terrain['raw_chunk_bounds'],
        'chunk_count_x': terrain['chunk_count_x'], 'chunk_count_y': terrain['chunk_count_y'],
        'bounds_native': {'xmin': -width/2, 'xmax': width/2, 'zmin': -height/2, 'zmax': height/2},
        'origin': {'native_x': -width/2, 'native_z': height/2,
            'position': 'normalized_minimap_top_left', 'method': 'nominal_center_zero_renderer_convention',
            'independently_measured': False, 'requires_owned_projection_crosscheck': True}}


def build_static_map_dimensions(root, build='13699633'):
    """Build a deterministic table from extracted, catalog-bound settings only."""
    root = Path(root).resolve()
    build = str(build)
    if not re.fullmatch(r'[0-9]{1,24}', build):
        raise ValueError('numeric build identity required')
    catalog_path = root/'output/map-catalog.json'
    catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
    if str(catalog.get('build')) != build:
        raise ValueError('map catalog build mismatch')
    maps = {}
    for key, entry in sorted(catalog['maps'].items()):
        resource = entry.get('resource_space')
        if map_key(resource) != key:
            raise ValueError('catalog map identity mismatch')
        path = root/'assets/maps'/build/resource.split('/')[-1]/'space.settings'
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        expected = (entry.get('terrain') or {}).get('sha256')
        if expected and digest != expected:
            raise ValueError('settings/catalog hash mismatch: '+key)
        maps[key] = dict(nominal_dimensions_from_settings(payload), space=key, resource_space=resource,
            settings={'relative_path': path.relative_to(root).as_posix(), 'sha256': digest,
                'resource': resource+'/space.settings'}, variants=copy.deepcopy(entry.get('variants', [])))
    return {'schema': 1, 'build': build, 'native_unit_km': NATIVE_UNIT_KM,
        'scope': 'nominal_before_current_frame_crop', 'maps': maps,
        'provenance': {'method': 'space_settings_four_chunk_inset',
            'formula': 'width=(maxX-minX+1-4)*chunkSize; height=(maxY-minY+1-4)*chunkSize',
            'default_chunk_size_native': 100., 'formula_source': FORMULA_SOURCE,
            'native_unit_source': UNIT_SOURCE, 'origin_source': ORIGIN_SOURCE,
            'catalog_sha256': hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
            'scenario_overrides': 'resolved_from_current_frame_map_border_transform',
            'independently_measured': False}}


class StaticMapDimensions:
    def __init__(self, root, build=None):
        if build is None:build=client_profile.build()
        self.root = client_profile.data_root(Path(root).resolve())
        self.build = str(build)
        if not re.fullmatch(r'[0-9]{1,24}', self.build):
            raise ValueError('numeric build identity required')
        self.path = self.root/'assets/maps'/self.build/'static-map-dimensions.json'
        self.data = json.loads(self.path.read_text(encoding='utf-8'))
        if (self.data.get('schema') != 1 or self.data.get('build') != self.build or
                self.data.get('native_unit_km') != NATIVE_UNIT_KM):
            raise ValueError('static map dimensions schema/build/unit mismatch')
        self.visualization = MapVisualizationAssets(self.root, self.build)
        self._verified = {}

    def _nominal(self, key):
        entry = self.data.get('maps', {}).get(key)
        if entry is None:
            return None
        if key not in self._verified:
            path = (self.root/entry['settings']['relative_path']).resolve()
            if not path.is_relative_to(self.root/'assets/maps'/self.build):
                raise ValueError('settings path escapes versioned map directory')
            payload = path.read_bytes()
            if hashlib.sha256(payload).hexdigest() != entry['settings']['sha256']:
                raise ValueError('static settings source hash mismatch')
            parsed = nominal_dimensions_from_settings(payload)
            if (entry.get('space') != key or map_key(entry.get('resource_space')) != key or
                    any(entry.get(name) != value for name, value in parsed.items())):
                raise ValueError('static dimensions disagree with bound settings')
            self._verified[key] = copy.deepcopy(entry)
        return copy.deepcopy(self._verified[key])

    def resolve(self, map_name, frame=None, *, draw_rect=None):
        key = map_key(map_name)
        nominal = self._nominal(key)
        if nominal is None:
            return {'state': 'unknown_map', 'scope': None, 'build': self.build, 'space': key,
                'width_km': None, 'height_km': None}
        result = {'state': 'nominal_dimensions_available', 'scope': 'nominal', 'build': self.build,
            'space': key, 'map_name': map_name, 'nominal': nominal,
            'width_km': nominal['width_km'], 'height_km': nominal['height_km'],
            'width_native': nominal['width_native'], 'height_native': nominal['height_native'],
            'bounds_native': copy.deepcopy(nominal['bounds_native']), 'origin': copy.deepcopy(nominal['origin']),
            'source': 'versioned_space_settings_nominal_dimensions',
            'provenance': copy.deepcopy(self.data['provenance']),
            'current_frame_crop_applied': False, 'scenario_crop_verified': False,
            'ui_ratio_used_for_aspect': False, 'independently_measured': False}
        # Recompute from this very frame and hashed UI source, even if a caller
        # supplies its already-rendered rectangle. Never reuse a previous crop.
        current = self.visualization._draw_rect(key, frame)
        result['drawRect'] = current
        if not current.get('available'):
            result['current_frame_unavailable_reason'] = current.get('reason')
            return result
        if draw_rect is not None:
            identity = ('source_frame', 'source_session', 'battle_serial')
            if (not isinstance(draw_rect, dict) or not draw_rect.get('available') or
                    any(draw_rect.get(k) != current.get(k) for k in identity) or
                    any(type(draw_rect.get(k)) not in (int, float) or not isfinite(draw_rect[k]) or
                        not isclose(draw_rect[k], current[k], rel_tol=0, abs_tol=1e-12)
                        for k in ('x', 'y', 'width', 'height'))):
                result['current_frame_unavailable_reason'] = 'supplied_draw_rect_not_bound_to_same_frame'
                return result
        left = -current['x']/current['width']
        top = -current['y']/current['height']
        width = nominal['width_native']/current['width']
        height = nominal['height_native']/current['height']
        if not all(isfinite(v) and 0 < v*NATIVE_UNIT_KM <= 200 for v in (width, height)):
            result['current_frame_unavailable_reason'] = 'current_frame_dimensions_out_of_range'
            return result
        xmin = nominal['bounds_native']['xmin']+left*nominal['width_native']
        zmax = nominal['bounds_native']['zmax']-top*nominal['height_native']
        info = component_rows(frame, 'battleInfo')[0]
        result.update(state='current_dimensions_available', scope='current_frame',
            width_native=width, height_native=height, width_km=width*NATIVE_UNIT_KM, height_km=height*NATIVE_UNIT_KM,
            bounds_native={'xmin': xmin, 'xmax': xmin+width, 'zmin': zmax-height, 'zmax': zmax},
            origin=dict(nominal['origin'], native_x=xmin, native_z=zmax,
                method='same_frame_image_affine_on_nominal_origin_convention'),
            source='versioned_space_settings_and_same_frame_minimap_transform', current_frame_crop_applied=True,
            crop_kind='identity' if all(isclose(current[k], v, abs_tol=1e-12) for k,v in
                (('x',0.),('y',0.),('width',1.),('height',1.))) else 'current_mode_image_affine',
            normalized_nominal_crop={'x': left, 'y': top, 'width': 1/current['width'], 'height': 1/current['height']},
            context={'session': frame.get('session'), 'battle_serial': frame.get('battle_serial'),
                'source_frame': frame.get('sequence'), 'game_clock': frame.get('game_clock'),
                'map': info.get('mapName'), 'scenario': info.get('scenario'), 'battle_type': info.get('battleType'),
                'mode_parameter_id': info.get('modeParameterId')})
        return result
