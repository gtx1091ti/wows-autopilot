"""Conservative navigation proxy from the source-bound minimap land alpha.

This is not terrain collision geometry or ballistic occlusion evidence. Metric
dimensions need measured coordinate evidence or source-checked static dimensions
with the current UI crop. A ratio alone never supplies size or square aspect.
Build once per bound map geometry; do not silently replace an active Director map.
"""
from .client_data import profile as client_profile
from copy import deepcopy
import hashlib
import heapq
from io import BytesIO
import json
from math import hypot, isfinite
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from wows_autopilot.map_visualization import MapVisualizationAssets, map_key
from wows_autopilot.world_state import component_rows
from wows_autopilot.director_training_bridge import checked_public_map
from wows_autopilot.static_map_dimensions import StaticMapDimensions


def finite(value):
    return type(value) in (int, float) and isfinite(value)


def _metric_proof(world, frame, external=None, *, static_dimensions=None, draw_rect=None):
    proof = deepcopy(external if external is not None else world.map_calibration)
    width, height = world.map_width_km, world.map_height_km
    if not all(finite(v) and 1 <= v <= 200 for v in (width, height)):
        raise ValueError('source-bound current world width and height required')
    if not isinstance(proof, dict):
        raise ValueError('metric calibration provenance required')
    method = proof.get('method')
    info = component_rows(frame, 'battleInfo')
    if len(info) != 1:
        raise ValueError('unique battle map/scenario observation required')
    expected = [world.source_session, world.battle_serial, frame.get('game_version'), world.map_name, info[0].get('scenario')]
    if any(not finite(proof.get(k)) or abs(proof[k]-v) > max(1e-6, abs(v)*1e-7)
           for k, v in (('width_km', width), ('height_km', height))):
        raise ValueError('world dimensions disagree with metric calibration')
    if method == 'static_map_current_frame_dimensions':
        if static_dimensions is None:
            raise ValueError('source-checked local static dimension table unavailable')
        if (proof.get('scope') != 'current_frame' or proof.get('current_frame_crop_applied') is not True or
                proof.get('ui_ratio_used_for_aspect') is not False):
            raise ValueError('static dimensions must include this frame crop, not nominal/square inference')
        current = static_dimensions.resolve(world.map_name, frame=frame, draw_rect=draw_rect)
        if current.get('scope') != 'current_frame' or current.get('state') != 'current_dimensions_available':
            raise ValueError('static current-frame dimensions cannot be independently re-resolved')
        keys = ('state','scope','build','space','source','current_frame_crop_applied','ui_ratio_used_for_aspect',
                'width_km','height_km','width_native','height_native','context','drawRect','nominal','provenance')
        if any(proof.get(key) != current.get(key) for key in keys):
            raise ValueError('static dimension proof differs from verified sources or current frame')
        if 'map_key' in proof and list(proof['map_key']) != expected:
            raise ValueError('static metric map key differs from current context')
        proof['navigation_metric_source_validation'] = 'static_table_and_current_frame_crop_recomputed'
        proof['independently_measured'] = False
        return proof
    if method not in ('independent_distance_constraints', 'external_native_axis_calibration','owned_projection_affine_axes'):
        raise ValueError('unknown or square/ratio-only metric source is not accepted')
    if list(proof.get('map_key') or []) != expected:
        raise ValueError('metric calibration context/map/scenario mismatch')
    if (type(proof.get('samples')) is not int or proof['samples'] < 2 or
            not finite(proof.get('max_relative_residual')) or not 0 <= proof['max_relative_residual'] <= .01):
        raise ValueError('bounded residual and independent measurement count required')
    if method == 'owned_projection_affine_axes':
        capture = ((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id')
        packets = proof.get('source_packets')
        required = proof.get('required_packets')
        unit = getattr(world,'native_unit_km',None)
        if (proof.get('state') != 'verified' or proof.get('verified') is not True or
                proof.get('calibration_is_static_within_bound_context') is not True or
                not capture or proof.get('capture_id') != capture or
                tuple(proof.get('context') or ()) != (world.source_session,world.battle_serial) or
                proof.get('build') != str(frame.get('game_version','')).split(',')[-1].strip() or
                proof.get('map_name') != world.map_name or proof.get('scenario') != info[0].get('scenario') or
                proof.get('own_ui_id') != getattr(world,'own_id',None) or
                not finite(unit) or unit <= 0 or not finite(proof.get('native_unit_km')) or
                abs(proof['native_unit_km']/unit-1) > 1e-4 or
                type(proof.get('source_frame')) is not int or not 0 <= proof['source_frame'] <= world.sequence or
                type(required) is not int or not 2 <= required <= 8 or not isinstance(packets,list) or len(packets)<required):
            raise ValueError('verified owned projection proof must match capture/context/unit and multiple packets')
        ticks = [p.get('projection_tick') for p in packets]
        if (any(type(t) is not int or t<1 for t in ticks) or ticks!=sorted(set(ticks)) or
                any(not isinstance(p.get('evidence_sha256'),str) or len(p['evidence_sha256'])!=64 for p in packets)):
            raise ValueError('owned map proof source packets are not distinct and evidence-bound')
        if any(not finite(proof.get(native)) or abs(proof[native]*proof['native_unit_km']-km)>max(1e-6,km*1e-7)
               for native,km in (('width_native',width),('height_native',height))):
            raise ValueError('owned native dimensions/unit disagree with world kilometers')
        proof['navigation_metric_source_validation'] = 'verified_owned_projection_in_bound_battle_context'
        proof['independently_measured'] = True
    if method == 'external_native_axis_calibration' and (
            proof.get('axis_directions_verified') is not True or not isinstance(proof.get('source'), str) or
            not proof['source'] or not isinstance(proof.get('evidence_sha256'), str) or len(proof['evidence_sha256']) != 64):
        raise ValueError('explicit source-bound external native-axis proof required')
    proof.setdefault('navigation_metric_source_validation','independent_metric_evidence_in_bound_context')
    proof.setdefault('independently_measured',True)
    return proof


def _node(points, rectangle, image_shape, width, height, padding):
    rows, cols = image_shape
    r0, c0 = points.min(axis=0)
    r1, c1 = points.max(axis=0)+1
    nx0 = max(0., rectangle['x']+rectangle['width']*c0/cols)
    nx1 = min(1., rectangle['x']+rectangle['width']*c1/cols)
    ny0 = max(0., rectangle['y']+rectangle['height']*r0/rows)
    ny1 = min(1., rectangle['y']+rectangle['height']*r1/rows)
    x0, x1 = (nx0-.5)*width, (nx1-.5)*width
    n0, n1 = (.5-ny1)*height, (.5-ny0)*height
    circle = {'x': float((x0+x1)/2), 'n': float((n0+n1)/2), 'radiusKm': float(hypot(x1-x0, n1-n0)/2+padding)}
    return {'points': points, 'box': (int(r0), int(r1), int(c0), int(c1)), 'circle': circle,
            'span': (x1-x0, n1-n0)}


def _children(node, rectangle, shape, width, height, padding):
    r0, r1, c0, c1 = node['box']
    axis = 1 if node['span'][0] >= node['span'][1] and c1-c0 > 1 else 0
    if axis == 0 and r1-r0 <= 1:
        if c1-c0 <= 1: return None
        axis = 1
    cut = (c0+c1)//2 if axis == 1 else (r0+r1)//2
    selected = node['points'][:, axis] < cut
    if not selected.any() or selected.all(): return None
    return [_node(node['points'][selected], rectangle, shape, width, height, padding),
            _node(node['points'][~selected], rectangle, shape, width, height, padding)]


def cover_land(mask, rectangle, width, height, *, max_circles=64, target_radius_km=1.5, land_margin_km=.1,
               resolve_origin=None):
    """Every occupied pixel rectangle belongs to one circumscribing circle."""
    labels, count = ndimage.label(mask, np.ones((3, 3), dtype=np.uint8))
    nodes, heap, serial = {}, [], 0
    if count > max_circles:
        # Budget pressure groups islands spatially, never drops small ones.
        nodes[serial] = _node(np.argwhere(mask), rectangle, mask.shape, width, height, land_margin_km)
        serial += 1
    else:
        for identity, slices in enumerate(ndimage.find_objects(labels), 1):
            if slices is None: continue
            points = np.argwhere(labels[slices] == identity)
            points += np.array([slices[0].start, slices[1].start])
            nodes[serial] = _node(points, rectangle, mask.shape, width, height, land_margin_km)
            serial += 1
    def enqueue(identity):
        node = nodes[identity]
        c = node['circle']
        # On a second pass prioritize the cells hiding the observed start.
        # Repartition the original pixels, retaining padding and the same hard
        # budget. Never punch a hole in a circle or remove a land component.
        local = resolve_origin is not None and hypot(resolve_origin[0]-c['x'], resolve_origin[1]-c['n']) <= c['radiusKm'] + .3
        if not local and c['radiusKm'] <= target_radius_km: return
        children = _children(node, rectangle, mask.shape, width, height, land_margin_km)
        if children is None: return
        # Summed circle areas are a bad split score because children overlap:
        # a square first becomes two rectangles before four tighter squares.
        # Split the largest coarse radius even if the intermediate sum grows.
        heapq.heappush(heap, (not local, -c['radiusKm'], identity, children))
    for identity in nodes: enqueue(identity)
    while heap and len(nodes) < max_circles:
        _, _, identity, children = heapq.heappop(heap)
        if identity not in nodes: continue
        del nodes[identity]
        for child in children:
            nodes[serial] = child
            enqueue(serial)
            serial += 1
    return [n['circle'] for _, n in sorted(nodes.items())], int(count)


def _pixel_bounds(mask, rectangle, width, height):
    row, col = np.nonzero(mask)
    rows, cols = mask.shape
    x0 = (np.maximum(0., rectangle['x']+rectangle['width']*col/cols)-.5)*width
    x1 = (np.minimum(1., rectangle['x']+rectangle['width']*(col+1)/cols)-.5)*width
    n0 = (.5-np.minimum(1., rectangle['y']+rectangle['height']*(row+1)/rows))*height
    n1 = (.5-np.maximum(0., rectangle['y']+rectangle['height']*row/rows))*height
    return x0, x1, n0, n1


def verify_land_coverage(mask, rectangle, width, height, circles):
    x0, x1, n0, n1 = _pixel_bounds(mask, rectangle, width, height)
    covered = np.zeros(len(x0), dtype=bool)
    for c in circles:
        farthest = np.maximum((x0-c['x'])**2, (x1-c['x'])**2)+np.maximum((n0-c['n'])**2, (n1-c['n'])**2)
        covered |= farthest <= c['radiusKm']**2+1e-9
    return {'pixels_checked': len(covered), 'uncovered_pixels': int((~covered).sum()),
            'all_land_pixel_rectangles_covered': bool(covered.all())}


def _segment_clear(a, b, circles, clearance):
    dx, dn = b[0]-a[0], b[1]-a[1]
    squared = dx*dx+dn*dn
    for c in circles:
        t = max(0., min(1., ((c['x']-a[0])*dx+(c['n']-a[1])*dn)/squared)) if squared else 0.
        if hypot(a[0]+t*dx-c['x'], a[1]+t*dn-c['n']) <= c['radiusKm']+clearance: return False
    return True


def _land_grid(mask, rectangle, grid):
    """Conservative rasterization: any overlapping alpha pixel blocks a cell."""
    occupied = np.zeros((grid, grid), dtype=bool)
    rows, cols = mask.shape
    for r in np.flatnonzero(mask.any(axis=1)):
        edges = np.diff(np.pad(mask[r].astype(np.int8), (1, 1)))
        starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
        y0 = max(0., rectangle['y']+rectangle['height']*r/rows)
        y1 = min(1., rectangle['y']+rectangle['height']*(r+1)/rows)
        gy0, gy1 = max(0, int(np.floor(y0*grid))), min(grid, int(np.ceil(y1*grid)))
        for a, b in zip(starts, ends):
            x0 = max(0., rectangle['x']+rectangle['width']*a/cols)
            x1 = min(1., rectangle['x']+rectangle['width']*b/cols)
            gx0, gx1 = max(0, int(np.floor(x0*grid))), min(grid, int(np.ceil(x1*grid)))
            occupied[gy0:gy1, gx0:gx1] = True
    return occupied


def reachable_search_points(mask, rectangle, width, height, circles, own, *, grid=128,
                            clearance_km=1.2, land_margin_km=.1, maximum=32, separation_km=3.):
    axis_x = (np.arange(grid)+.5)/grid*width-width/2
    axis_n = height/2-(np.arange(grid)+.5)/grid*height
    xx, nn = np.meshgrid(axis_x, axis_n)
    half_cell = hypot(width/grid, height/grid)/2
    boundary = np.minimum.reduce((width/2-abs(xx), height/2-abs(nn))) > clearance_km+half_cell
    free = boundary.copy()
    for c in circles:
        free &= (xx-c['x'])**2+(nn-c['n'])**2 > (c['radiusKm']+clearance_km+half_cell)**2
    own_clearance=min((hypot(own[0]-c['x'],own[1]-c['n'])-c['radiusKm'] for c in circles),default=float('inf'))
    if min(width/2-abs(own[0]), height/2-abs(own[1])) <= clearance_km or own_clearance<=0:
        raise ValueError('own position is blocked by conservative projection; passage/clearance unresolved')
    connection_clearance=clearance_km if own_clearance>clearance_km else max(0.,min(.3,own_clearance-.01))
    candidates = np.argwhere(free)
    if not len(candidates): raise ValueError('circle approximation leaves no usable water grid')
    distances = (xx[free]-own[0])**2+(nn[free]-own[1])**2
    seed = None
    for index in np.argsort(distances)[:32]:
        r, c = candidates[index]
        point = (float(xx[r, c]), float(nn[r, c]))
        connection_limit=3. if connection_clearance<clearance_km else 3*max(width/grid,height/grid)
        if hypot(point[0]-own[0], point[1]-own[1]) <= connection_limit and _segment_clear(own, point, circles, connection_clearance):
            seed = (int(r), int(c)); break
    if seed is None: raise ValueError('no conservative grid connection from own observed position')
    structure = np.array([[0,1,0],[1,1,1],[0,1,0]], dtype=np.uint8)
    labels, count = ndimage.label(free, structure)
    reachable = labels == labels[seed]
    points = np.column_stack((xx[reachable], nn[reachable]))
    # Stable within this connected component: do not put the moving own point
    # into the supposedly static Director public map or its identity hash.
    chosen = [int(np.argmin((points**2).sum(axis=1)))]
    nearest = ((points-points[chosen[0]])**2).sum(axis=1)
    while len(chosen) < maximum:
        next_index = int(np.argmax(nearest))
        if nearest[next_index] < separation_km**2: break
        chosen.append(next_index)
        nearest = np.minimum(nearest, ((points-points[next_index])**2).sum(axis=1))
    occupied = _land_grid(mask, rectangle, grid)
    raw_distance = ndimage.distance_transform_edt(~occupied, sampling=(height/grid, width/grid)) if occupied.any() else np.full_like(xx, np.inf)
    raw_free = boundary & (raw_distance > clearance_km+land_margin_km+2*half_cell)
    raw_labels, _ = ndimage.label(raw_free, structure)
    raw_component = raw_labels == raw_labels[seed] if raw_labels[seed] else np.zeros_like(free)
    severed = raw_component & free & ~reachable
    excess = raw_free & ~free
    cell_area = width*height/(grid*grid)
    report = {'grid': [grid,grid], 'four_neighbor_grid': True, 'clearance_km': clearance_km,
        'origin_circle_clearance_km':own_clearance if np.isfinite(own_clearance) else None,
        'origin_connection_clearance_km':connection_clearance,
        'origin_requires_clearance_recovery':connection_clearance<clearance_km,
        'reachable_water_cells': int(reachable.sum()), 'proxy_water_components': int(count),
        'conservative_cover_blocked_additional_water_km2': float(excess.sum()*cell_area),
        'proxy_disconnected_baseline_water_km2': float(severed.sum()*cell_area),
        'baseline_connectivity_evaluable': bool(raw_labels[seed]),
        'passage_connectivity_unknown': bool(severed.any()) or not bool(raw_labels[seed]),
        'seed_point': {'x':float(xx[seed]), 'n':float(nn[seed])},
        'reachability_is_only_in_ui_projection_model': True,
        'global_water_connectivity_proven': False}
    return [{'x':float(points[i,0]),'n':float(points[i,1])} for i in chosen], report


class StaticNavigationMapAdapter:
    def __init__(self, root, build=None, *, max_circles=64, target_radius_km=1.5,
                 land_margin_km=.1, route_clearance_km=1.2, grid=128, maximum_search_points=32):
        if type(max_circles) is not int or not 1 <= max_circles <= 128: raise ValueError('1..128 circle budget required')
        if type(grid) is not int or not 32 <= grid <= 256: raise ValueError('bounded connectivity grid required')
        if type(maximum_search_points) is not int or not 1 <= maximum_search_points <= 64: raise ValueError('1..64 search point budget required')
        if not all(finite(v) and v > 0 for v in (target_radius_km, route_clearance_km)) or not finite(land_margin_km) or land_margin_km < 0:
            raise ValueError('finite conservative navigation margins required')
        if build is None:build=client_profile.build()
        self.root, self.build = client_profile.data_root(Path(root).resolve()), str(build)
        self.assets = MapVisualizationAssets(self.root, self.build)
        table = self.root/'assets/maps'/self.build/'static-map-dimensions.json'
        self.static_dimensions = StaticMapDimensions(self.root,self.build) if table.is_file() else None
        self.options = dict(max_circles=max_circles, target_radius_km=target_radius_km,
                            land_margin_km=land_margin_km, route_clearance_km=route_clearance_km,
                            grid=grid, maximum_search_points=maximum_search_points)

    def build_map(self, world, frame, *, metric_calibration=None):
        report = {'source': 'versioned minimap alpha land projection, not engine collision geometry',
            'navigation_verified': False, 'collision_geometry_verified': False, 'ballistic_occlusion_verified': False,
            'height_units_verified': False, 'over_island_fire_known': False, 'spawn_positions_verified': False,
            'gameplay_inputs': 0, 'options': dict(self.options), 'warnings': []}
        result = {'state':'unavailable', 'usable_for_local_navigation':False, 'public_map':None, 'report':report}
        try:
            if ((world.source_session,world.battle_serial,world.sequence,world.game_clock) !=
                    (frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),frame.get('game_clock')) or
                    frame.get('battle_started') is not True or str(frame.get('game_version','')).split(',')[-1].strip() != self.build):
                raise ValueError('bound active world/frame/build required')
            info = component_rows(frame, 'battleInfo')
            if len(info)!=1 or map_key(info[0].get('mapName')) != map_key(world.map_name): raise ValueError('world/frame map mismatch')
            width, height = world.map_width_km, world.map_height_km
            assets = self.assets.resolve(world.map_name, frame=frame, scenario=info[0].get('scenario'), battle_type=world.mode)
            image, rectangle = assets['asset']['minimap'], assets['drawRect']
            if assets['state'] != 'map_assets_available' or image is None: raise ValueError('source-bound minimap alpha image unavailable')
            if rectangle.get('available') is not True: raise ValueError('same-frame UI background drawRect unavailable')
            proof = _metric_proof(world, frame, metric_calibration, static_dimensions=self.static_dimensions,draw_rect=rectangle)
            if not (rectangle['x'] <= 1e-9 and rectangle['y'] <= 1e-9 and
                    rectangle['x']+rectangle['width'] >= 1-1e-9 and rectangle['y']+rectangle['height'] >= 1-1e-9):
                raise ValueError('land image does not cover complete playable UI rectangle; uncovered water cannot be assumed')
            payload = Path(image['path']).read_bytes()
            if hashlib.sha256(payload).hexdigest() != image['sha256']: raise ValueError('minimap changed after source verification')
            with Image.open(BytesIO(payload)) as png:
                if png.width*png.height > 4_194_304 or 'A' not in png.getbands(): raise ValueError('bounded explicit alpha land image required')
                alpha = np.asarray(png.getchannel('A'))
            mask = alpha > 0  # Include anti-aliased coast/shadow pixels conservatively.
            original_land = int(mask.sum())
            rows, cols = mask.shape
            x0 = rectangle['x']+rectangle['width']*np.arange(cols)/cols
            x1 = rectangle['x']+rectangle['width']*(np.arange(cols)+1)/cols
            y0 = rectangle['y']+rectangle['height']*np.arange(rows)/rows
            y1 = rectangle['y']+rectangle['height']*(np.arange(rows)+1)/rows
            mask &= ((y1>0)&(y0<1))[:,None] & ((x1>0)&(x0<1))[None,:]
            report.update(metric_calibration=proof, image={k:image[k] for k in ('relative_path','sha256','width_px','height_px')},
                drawRect=rectangle, raw_land_pixels=original_land, playable_land_pixels=int(mask.sum()),
                empty_playable_land_mask_observed=not bool(mask.any()))
            circles, components = cover_land(mask, rectangle, width, height,
                max_circles=self.options['max_circles'], target_radius_km=self.options['target_radius_km'],
                land_margin_km=self.options['land_margin_km'])
            coverage = verify_land_coverage(mask, rectangle, width, height, circles)
            if not coverage['all_land_pixel_rectangles_covered']: raise ValueError('land coverage audit failed')
            report.update(obstacle_count=len(circles),land_components=components,coverage=coverage,
                          conservative_obstacles=deepcopy(circles),
                          metric_independently_measured=proof.get('independently_measured') is True)
            own = [s for s in world.ships if s.own and s.alive]
            if len(own)!=1 or own[0].map_xy is None or len(own[0].map_xy)!=2 or not all(finite(v) and 0<v<1 for v in own[0].map_xy):
                raise ValueError('current observed own position required for reachable search points')
            own_point = ((own[0].map_xy[0]-.5)*width, (.5-own[0].map_xy[1])*height)
            report['own_observed_position_centered_km'] = {'x':own_point[0],'n':own_point[1]}
            overlap = max((c['radiusKm'] - hypot(own_point[0]-c['x'], own_point[1]-c['n'])
                           for c in circles), default=-1.)
            if overlap >= 0 and min(width/2-abs(own_point[0]),height/2-abs(own_point[1])) > self.options['route_clearance_km']:
                # Same draw rectangle as _node, including maps with off-screen margins.
                col = int((own[0].map_xy[0]-rectangle['x'])*cols/rectangle['width'])
                row = int((own[0].map_xy[1]-rectangle['y'])*rows/rectangle['height'])
                if 0 <= row < rows and 0 <= col < cols and not mask[row,col]:
                    circles, _ = cover_land(mask, rectangle, width, height, resolve_origin=own_point,
                        max_circles=self.options['max_circles'], target_radius_km=self.options['target_radius_km'],
                        land_margin_km=self.options['land_margin_km'])
                    coverage = verify_land_coverage(mask, rectangle, width, height, circles)
                    if not coverage['all_land_pixel_rectangles_covered']: raise ValueError('origin cover audit failed')
                    report.update(origin_refinement={'initial_overlap_km':overlap, 'source':'observed_water_pixel'},
                                  obstacle_count=len(circles), coverage=coverage, conservative_obstacles=deepcopy(circles))
            search, connectivity = reachable_search_points(mask, rectangle, width, height, circles, own_point,
                grid=self.options['grid'], clearance_km=self.options['route_clearance_km'],
                land_margin_km=self.options['land_margin_km'], maximum=self.options['maximum_search_points'])
            identity = {'build':self.build,'map':map_key(world.map_name),'image':image['sha256'],
                'drawRect':{k:rectangle[k] for k in ('x','y','width','height')}, 'width':width,'height':height,
                'options':self.options,'obstacles':circles,'search':search}
            digest = hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            public = checked_public_map({'mapName':world.map_name,'calibrationId':'ui-land-proxy/'+digest,
                'source':'Source-bound minimap alpha projection for conservative NAVIGATION ONLY; no physical collision, height or ballistic clearance proof.',
                'frame':'centered_east_north_km','widthKm':width,'heightKm':height,
                'obstacles':circles,'searchWaypoints':search})
            report.update(source_frame=world.sequence, source_session=world.source_session, battle_serial=world.battle_serial,
                metric_calibration=proof, image={k:image[k] for k in ('relative_path','sha256','width_px','height_px')},
                drawRect=rectangle, raw_land_pixels=original_land, playable_land_pixels=int(mask.sum()),
                empty_playable_land_mask_observed=not bool(mask.any()), land_components=components,
                land_components_grouped_for_budget=components > self.options['max_circles'],
                obstacle_count=len(circles), coverage=coverage, connectivity=connectivity,
                largest_circle_km=max((c['radiusKm'] for c in circles),default=0.),
                source_manifest=assets.get('manifest'), frozen_map_identity=digest,
                exact_collision_and_safe_routes_proven=False)
            if connectivity['passage_connectivity_unknown']:
                report['warnings'].append('conservative circle cover disconnects water in the alpha-grid proxy; closed passages remain unresolved, not impossible in the real game')
            if connectivity['conservative_cover_blocked_additional_water_km2'] > 0:
                report['warnings'].append('circle overcoverage excludes alpha-grid water; narrow passage precision is unverified even when an outer route stays connected')
            if report['largest_circle_km'] > self.options['target_radius_km']:
                report['warnings'].append('circle budget retained coarser land regions; narrow channels may be conservatively closed')
            if report['land_components_grouped_for_budget']:
                report['warnings'].append('more connected land components than circle budget; spatial groups conservatively include every component')
            result.update(state='available_conservative_ui_projection', usable_for_local_navigation=True, public_map=public)
        except (ValueError,TypeError,KeyError,OSError,AttributeError) as error:
            report['reason'] = str(error)
        return result


def build_public_navigation_map(root, world, frame, *, build=None, metric_calibration=None, **options):
    """Return an envelope, never an empty-islands fallback on missing evidence.

    Host use: check ``usable_for_local_navigation`` and then pass ``public_map``
    to DirectorTrainingBridge. Preserve ``report`` beside it because the bridge
    map validator intentionally retains only the navigation geometry subset.
    """
    try:
        version = str(frame.get('game_version','')).split(',')[-1].strip() if build is None else str(build)
        adapter = StaticNavigationMapAdapter(root,version,**options)
        return adapter.build_map(world,frame,metric_calibration=metric_calibration)
    except (ValueError,TypeError,KeyError,OSError,AttributeError) as error:
        return {'state':'unavailable','usable_for_local_navigation':False,'public_map':None,
                'report':{'reason':str(error),'gameplay_inputs':0,'navigation_verified':False,
                          'collision_geometry_verified':False,'ballistic_occlusion_verified':False,
                          'height_units_verified':False,'over_island_fire_known':False}}
