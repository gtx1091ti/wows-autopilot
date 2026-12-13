"""Read-only guard for a frozen minimap-derived navigation map.

This verifies the bound coordinate transform, not terrain collision accuracy or
permission to send input. The caller retains capture, focus and action guards.
No images are loaded and no land geometry is rebuilt by a validation call.
"""
from functools import lru_cache
from math import isfinite, isclose
from pathlib import Path

from .map_visualization import MapVisualizationAssets, map_key
from .world_state import component_rows


@lru_cache(maxsize=2)
def _default_assets(build):
    # One-time verification of the existing versioned UI formula sources.
    return MapVisualizationAssets(Path(__file__).resolve().parents[1], build)


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def validate_navigation_map_binding(public_map_report, world, frame, *, public_map=None, assets=None):
    """Return a bound observation receipt or raise ValueError; never send input.

    ``assets`` may be the host's already verified MapVisualizationAssets. Its
    existing draw-rectangle parser only reads the supplied current frame. A
    changed or missing transform requires an explicit new map binding; this
    function never repairs/rebuilds a frozen map silently.
    """
    report = public_map_report
    if not isinstance(report, dict) or not isinstance(frame, dict):
        raise ValueError('frozen navigation map report and current frame required')
    current_identity = (frame.get('session'), frame.get('battle_serial'), frame.get('sequence'))
    if (not isinstance(current_identity[0], str) or not current_identity[0] or
            type(current_identity[1]) is not int or current_identity[1] < 1 or
            type(current_identity[2]) is not int or current_identity[2] < 0 or
            frame.get('schema') != 2 or frame.get('battle_started') is not True or
            not _finite(frame.get('game_clock')) or
            current_identity != (world.source_session, world.battle_serial, world.sequence) or
            frame['game_clock'] != world.game_clock or
            not _finite(world.age_seconds) or not 0 <= world.age_seconds <= .75):
        raise ValueError('fresh active matching navigation world/frame required')
    bound_sequence = report.get('source_frame')
    if (report.get('source_session') != current_identity[0] or
            type(report.get('battle_serial')) is not int or report['battle_serial'] != current_identity[1] or
            type(bound_sequence) is not int or not 0 <= bound_sequence <= current_identity[2]):
        raise ValueError('frozen navigation map belongs to another or later battle frame')
    proof, bound_rect = report.get('metric_calibration'), report.get('drawRect')
    if not isinstance(proof, dict) or not isinstance(bound_rect, dict):
        raise ValueError('frozen metric calibration and drawRect required')
    info = component_rows(frame, 'battleInfo')
    if len(info) != 1:
        raise ValueError('unique current battle map/scenario required')
    build = str(frame.get('game_version', '')).split(',')[-1].strip()
    key = proof.get('map_key')
    expected_key = [world.source_session, world.battle_serial, frame.get('game_version'),
                    world.map_name, info[0].get('scenario')]
    if (not isinstance(key, (list, tuple)) or list(key) != expected_key or
            type(key[1]) is not int or
            map_key(world.map_name) != map_key(info[0].get('mapName')) or
            ('build' in proof and proof['build'] != build)):
        raise ValueError('frozen navigation map build/map/scenario identity changed')
    if proof.get('method') not in ('static_map_current_frame_dimensions',
            'owned_projection_affine_axes', 'independent_distance_constraints', 'external_native_axis_calibration'):
        raise ValueError('frozen navigation map metric provenance unavailable')
    dimension_tolerance = 0.
    current_proof = getattr(world, 'map_calibration', None)
    if (isinstance(current_proof, dict) and current_proof.get('method') in
            ('owned_projection_affine_axes', 'independent_distance_constraints', 'external_native_axis_calibration')):
        # The owned projection/distance solution can differ slightly from the
        # nominal static formula. Reuse the existing no-IO provenance validator
        # before allowing the runtime's 2% crosscheck tolerance. This never
        # relaxes the UI crop/translation comparison below.
        from copy import copy
        from dataclasses import is_dataclass, replace as dc_replace
        from .static_navigation_map import _metric_proof
        def replace(obj, **changes):
            if is_dataclass(obj):return dc_replace(obj, **changes)
            clone = copy(obj)
            for key, value in changes.items():setattr(clone, key, value)
            return clone
        # Live 2026-12-09 (battle 3): CombatLoop replaces the world dimensions with the reviewed
        # arena (42.0 km) while map_calibration is the owned projection (42.0000053 km). The proof's
        # own provenance is checked against its own dimensions; the world-vs-frozen comparison
        # below keeps the 2% crosscheck. Comparing the two at 1e-7 latched the battle to proxy.
        measured = _metric_proof(replace(world, map_width_km=current_proof.get('width_km'),
                                         map_height_km=current_proof.get('height_km')), frame)
        if measured.get('independently_measured') is not True:
            raise ValueError('independent navigation dimensions need measured provenance')
        dimension_tolerance = .02
    for name, observed in (('width_km', world.map_width_km), ('height_km', world.map_height_km)):
        frozen = proof.get(name)
        if (not _finite(frozen) or not 1 <= frozen <= 200 or not _finite(observed) or
                abs(observed-frozen) > max(1e-6, frozen*dimension_tolerance)):
            raise ValueError('current navigation map dimensions differ from frozen geometry')
    if public_map is not None:
        if (not isinstance(public_map, dict) or map_key(public_map.get('mapName')) != map_key(world.map_name) or
                public_map.get('frame') != 'centered_east_north_km' or
                public_map.get('widthKm') != proof['width_km'] or public_map.get('heightKm') != proof['height_km']):
            raise ValueError('public navigation map differs from frozen metric report')
    if (bound_rect.get('available') is not True or
            bound_rect.get('source_session') != current_identity[0] or
            type(bound_rect.get('battle_serial')) is not int or bound_rect['battle_serial'] != current_identity[1] or
            type(bound_rect.get('source_frame')) is not int or bound_rect['source_frame'] != bound_sequence or
            bound_rect.get('ratio_is_metric_aspect_ratio') is not False):
        raise ValueError('frozen drawRect source frame is not bound to the navigation report')
    parser = assets if assets is not None else _default_assets(build)
    if not isinstance(parser, MapVisualizationAssets) or parser.build != build:
        raise ValueError('matching versioned minimap transform parser required')
    # Reuse exactly the source-reviewed UI formula and same-entity checks.
    current = parser._draw_rect(map_key(world.map_name), frame)
    if current.get('available') is not True:
        raise ValueError('current navigation drawRect unavailable: '+str(current.get('reason')))
    if current.get('ui_formula_source_hashes') != bound_rect.get('ui_formula_source_hashes'):
        raise ValueError('frozen navigation UI formula sources changed')
    for name in ('x', 'y', 'width', 'height'):
        before, now = bound_rect.get(name), current.get(name)
        if (not _finite(before) or not _finite(now) or
                not isclose(before, now, rel_tol=0, abs_tol=1e-9)):
            raise ValueError('current navigation drawRect changed: '+name)
    return {'state': 'frozen_navigation_map_binding_verified', 'source_sequence': world.sequence,
        'source_game_clock': world.game_clock, 'bound_source_sequence': bound_sequence,
        'session': world.source_session, 'battle_serial': world.battle_serial, 'build': build,
        'map_name': world.map_name, 'scenario': info[0].get('scenario'),
        'width_km': world.map_width_km, 'height_km': world.map_height_km,
        'observed_dimension_relative_tolerance': dimension_tolerance,
        'frozen_width_km': proof['width_km'], 'frozen_height_km': proof['height_km'],
        'drawRect': {name: current[name] for name in ('x', 'y', 'width', 'height')},
        'frozen_map_identity': report.get('frozen_map_identity'),
        'collision_geometry_verified': False, 'execute': False}
