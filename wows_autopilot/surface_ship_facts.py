"""Versioned surface facts and explicitly approximate hull geometry.

This module is a staging helper. It does not change a runtime catalog by itself,
choose an equipped hull, manufacture armor plates, or authorize weapon release.
"""
from .client_data import profile as client_profile
from copy import deepcopy
import hashlib
import json
from math import isfinite

from .coarse_aim_points import ShipDimensions


SURFACE_KINDS = frozenset(('Battleship', 'Cruiser', 'Destroyer', 'AirCarrier'))


def positive(value):
    return type(value) in (int, float) and isfinite(value) and value > 0


def merge_surface_catalogs(detailed, expanded):
    if not isinstance(detailed, dict) or not isinstance(expanded, dict) or detailed.get('build') != expanded.get('build'):
        raise ValueError('matching versioned ship catalogs required')
    build = detailed.get('build')
    if not isinstance(build, str) or not build or not isinstance(detailed.get('ships'), dict) or not isinstance(expanded.get('ships'), dict):
        raise ValueError('catalog build and ship dictionaries required')
    for catalog in (detailed, expanded):
        for key, fact in catalog['ships'].items():
            if (not isinstance(fact, dict) or type(fact.get('parameter_id')) is not int or
                    str(fact['parameter_id']) != key or fact.get('build') != build or fact.get('kind') not in SURFACE_KINDS):
                raise ValueError('unsupported or inconsistent surface ship fact binding')
    ships = deepcopy(expanded['ships'])
    ships.update(deepcopy(detailed['ships']))
    return {'schema': 1, 'build': build, 'ships': ships,
        'detailed_precedence_ids': sorted(detailed['ships']),
        'source_policy': 'Detailed existing facts take exact precedence; expanded facts fill other IDs only.',
        'active_matchmaking_pool_verified': False, 'runtime_connected_by_this_helper': False}


def load_surface_catalog(root, *, build=None):
    root = client_profile.data_root(root)
    if build is None:build=client_profile.build()
    detailed_path = root/'output/tactical-ship-catalog.json'
    expanded_path = root/'output/live-expanded-ship-catalog.json'
    if not detailed_path.is_file() or not expanded_path.is_file():
        raise ValueError('both detailed and expanded ship fact artifacts are required')
    detailed = json.loads(detailed_path.read_text(encoding='utf-8'))
    expanded = json.loads(expanded_path.read_text(encoding='utf-8'))
    if detailed.get('build') != str(build) or expanded.get('build') != str(build):
        raise ValueError('surface ship catalog build mismatch')
    merged = merge_surface_catalogs(detailed, expanded)
    merged['catalog_source_hashes'] = {
        'detailed': hashlib.sha256(detailed_path.read_bytes()).hexdigest(),
        'expanded': hashlib.sha256(expanded_path.read_bytes()).hexdigest()}
    merged['expanded_parameter_payload_sha256'] = expanded.get('source_sha256')
    return merged


def surface_weapon_summary(fact):
    """No max(empty) and no invented carrier main battery or aircraft range."""
    batteries = fact.get('batteries') or {}
    main, secondary = batteries.get('artillery') or [], batteries.get('atba') or []
    def ranges(rows):
        return [row['base_range_km'] for row in rows if positive(row.get('base_range_km'))]
    main_ranges, secondary_ranges = ranges(main), ranges(secondary)
    calibers = [ammo['caliber_m']*1000 for row in main for mount in row.get('mounts', [])
                for ammo in mount.get('ammo', []) if positive(ammo.get('caliber_m'))]
    return {'has_main_battery': any(row.get('mounts') for row in main),
        'main_base_range_km': max(main_ranges, default=None),
        'secondary_base_range_km': max(secondary_ranges, default=None),
        'maximum_main_caliber_mm': max(calibers, default=None),
        'torpedo_capable_in_any_configuration': bool(batteries.get('torpedoes')),
        'effective_loadout_known': False, 'aircraft_threat_modelled': False,
        'absence_of_main_battery_is_not_absence_of_aircraft_threat': fact.get('kind') == 'AirCarrier'}


def coarse_ship_spec(fact):
    """Pick one coherent nominal hull and retain all observed variant bounds."""
    if not isinstance(fact, dict) or fact.get('kind') not in SURFACE_KINDS or type(fact.get('parameter_id')) is not int:
        raise ValueError('versioned surface ship fact required')
    variants = fact.get('hull_variants')
    if not isinstance(variants, list) or not variants:
        raise ValueError('explicit hull variants required; no default dimensions')
    complete = [v for v in variants if isinstance(v, dict) and isinstance(v.get('component'), str) and
                positive(v.get('length_m')) and positive(v.get('deck_height_m'))]
    if not complete:
        raise ValueError('no dimension-complete hull variant')
    selected = max(complete, key=lambda v: (v['health'] if positive(v.get('health')) else -1., v['length_m'], v['component']))
    if not positive(fact.get('base_speed_knots')):
        raise ValueError('finite source speed bound required')
    speed_bound = max(45., fact['base_speed_knots']*1.2)
    metadata = {'coarse_dimensions_only': True, 'build': fact.get('build'),
        'parameter_id': fact['parameter_id'], 'source_sha256': fact.get('source_sha256'),
        'source_kind': fact.get('source_kind', 'versioned_local_ship_facts'),
        'selected_nominal_hull_component': selected['component'],
        'hull_selection_policy': 'highest base health among dimension-complete variants, then length/component; not identified equipped hull',
        'hull_variant_count': len(variants), 'dimension_complete_variant_count': len(complete),
        'length_range_m': [min(v['length_m'] for v in complete), max(v['length_m'] for v in complete)],
        'deck_height_range_m': [min(v['deck_height_m'] for v in complete), max(v['deck_height_m'] for v in complete)],
        'hull_variants': deepcopy(variants), 'effective_loadout_known': False,
        'waterline_height_m': 0., 'waterline_reference': 'common sea-plane origin, not observed hull trim',
        'armor_mesh_available': False, 'armor_angle_check_available': False,
        'exact_citadel_location_known': False, 'expected_damage_modelled': False,
        'motion_bound_policy': 'max(45 knots, catalog base speed upper bound *1.2); assumed modifier envelope',
        'motion_estimator_supported': 1 <= speed_bound <= 70,
        'speed_bound_clipped': False, 'weapon_release_authorized': False}
    return {'dimensions': ShipDimensions(selected['length_m'], selected['deck_height_m'], 0.,
                source='coarse GameParams hull dimensions; variant/equipped hull unresolved', parameter_id=fact['parameter_id']),
        'max_speed_knots': speed_bound, 'provenance': metadata}
