"""Independent map axes from owned native/map projection correspondences.

This module sends no input and never changes a world clock or position. A fresh
single packet is only a candidate. Several distinct, consistent packets are
required before a caller may cache dimensions for this bound battle context.
"""
from .client_data import profile as client_profile
from copy import deepcopy
import hashlib
import json
from math import hypot, isfinite

import numpy as np

from .world_state import component_rows


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _positive_id(value):
    return type(value) is int and value > 0


def _unavailable(reason):
    return {'state': 'unavailable', 'verified': False, 'reason': reason,
            'width_km': None, 'height_km': None, 'weapon_release_authorized': False,
            'gameplay_inputs': 0, 'source_update_times_available': False}


def fit_owned_map_projection(packet, world, frame, *, capture_id, now_game, expected_request,
                             build=client_profile.build(), max_age_seconds=.25,
                             max_map_residual=1e-5, max_axis_cross_fraction=.001,
                             max_condition_number=100., minimum_axis_span_km=.05,
                             max_own_crosscheck_km=.05):
    """Read-only one-packet affine candidate, including an own-ship holdout.

    The full affine fit first detects rotation/shear. Only an east-positive,
    north-positive axis-aligned mapping may supply width/height. Map y is down.
    The native coordinate of minimap (.5,.5) is returned as the map origin.
    """
    try:
        if not all(isinstance(v, dict) for v in (packet, frame, expected_request)):
            raise ValueError('packet, current frame and original owned request required')
        if not isinstance(capture_id, str) or not capture_id or not isinstance(build, str) or not build:
            raise ValueError('explicit capture/build identity required')
        if not _number(max_age_seconds) or not 0 < max_age_seconds <= .25:
            raise ValueError('projection age bound must be within .25 seconds')
        if (not _number(now_game) or not _number(world.game_clock) or not _number(world.age_seconds) or
                not 0 <= world.age_seconds <= 1 or not 0 <= now_game-world.game_clock <= 1):
            raise ValueError('fresh current world clock required')
        for value in (max_map_residual, max_axis_cross_fraction, max_condition_number,
                      minimum_axis_span_km, max_own_crosscheck_km):
            if not _number(value) or value <= 0:
                raise ValueError('positive finite geometry tolerances required')
        context = (world.source_session, world.battle_serial)
        if (not isinstance(context[0], str) or not context[0] or type(context[1]) is not int or context[1] < 0 or
                frame.get('schema') != 2 or type(frame.get('sequence')) is not int or not _number(frame.get('game_clock')) or
                (frame.get('session'), frame.get('battle_serial'), frame.get('sequence'), frame.get('game_clock')) !=
                (*context, world.sequence, world.game_clock) or type(frame.get('battle_serial')) is not int or
                type(world.sequence) is not int or world.sequence < 0 or frame.get('battle_started') is not True):
            raise ValueError('active world/frame context mismatch')
        version = str(frame.get('game_version', ''))
        if version.split(',')[-1].strip() != build:
            raise ValueError('frame build differs from calibration build')
        info = component_rows(frame, 'battleInfo')
        if len(info) != 1 or info[0].get('mapName') != world.map_name or not world.map_name or not info[0].get('scenario'):
            raise ValueError('bound map/scenario observation required')
        if ((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id') != capture_id:
            raise ValueError('frame belongs to another capture')
        for observed in (packet, expected_request):
            if (observed.get('capture_id') != capture_id or
                    (observed.get('session'), observed.get('battle_serial')) != context or
                    type(observed.get('battle_serial')) is not int):
                raise ValueError('projection/request capture or battle mismatch')
        packet_version = packet.get('game_version') or (packet.get('own_weapon') or {}).get('game_version')
        if not isinstance(packet_version, str) or packet_version.split(',')[-1].strip() != build:
            raise ValueError('projection packet build unavailable or mismatched')
        projection = packet.get('projection') or {}
        request_id = expected_request.get('request_id')
        if (projection.get('state') != 'projected_observations' or projection.get('owned_ui_only') is not True or
                not isinstance(request_id, str) or not request_id or projection.get('request_id') != request_id):
            raise ValueError('matching owned projected-observation request required')
        source, request_source, tick = packet.get('source_frame'), expected_request.get('source_sequence'), packet.get('projection_tick')
        if (type(source) is not int or not 0 <= world.sequence-source <= 1 or
                type(request_source) is not int or not 0 <= source-request_source <= 8 or
                type(projection.get('source_sequence')) is not int or type(projection.get('projection_sequence')) is not int or
                projection.get('source_sequence') != request_source or projection.get('projection_sequence') != source or
                type(tick) is not int or tick < 1):
            raise ValueError('projection/request source frame or tick mismatch')
        stamp, projected = packet.get('game_clock'), projection.get('projection_game_clock')
        expiry = expected_request.get('expires_at_game_clock')
        if (not _number(stamp) or not _number(projected) or not _number(expiry) or
                not 0 <= now_game-stamp <= max_age_seconds or
                not stamp <= projected <= now_game or expiry < now_game):
            raise ValueError('projection callback/request expired or future')
        unit = world.native_unit_km
        if not _number(unit) or not 0 < unit <= 1:
            raise ValueError('finite world native_unit_km required')
        api_meters = (frame.get('world_units') or {}).get('native_unit_meters')
        if api_meters is not None and (not _number(api_meters) or api_meters <= 0 or abs(api_meters/1000-unit) > unit*1e-4):
            raise ValueError('world native unit disagrees with current public unit observation')
        expected, returned = expected_request.get('points'), projection.get('points')
        if not isinstance(expected, list) or not isinstance(returned, list) or not 6 <= len(expected) <= 16 or len(returned) != len(expected):
            raise ValueError('at least six bounded owned correspondences required')
        requested = {}
        for point in expected:
            name, position = point.get('name'), point.get('position')
            if (not isinstance(name, str) or not name or name in requested or not isinstance(position, dict) or
                    not all(_number(position.get(a)) and abs(position[a]) < 10000 for a in ('x','y','z'))):
                raise ValueError('unique finite original point definitions required')
            requested[name] = position
        names, identities, native, mapped, evidence = set(), set(), [], [], []
        for point in returned:
            name, position = point.get('name'), point.get('world_position_native')
            if (name not in requested or name in names or not isinstance(position,dict) or
                    not all(_number(position.get(a)) for a in ('x','y','z')) or position != requested[name]):
                raise ValueError('returned native point differs from original request')
            names.add(name)
            sample = point.get('map_position') or {}
            identity = point.get('ui_entity_id')
            if (sample.get('state') != 'observed' or not _positive_id(identity) or identity in identities or
                    type(sample.get('ui_entity_id')) is not int or sample['ui_entity_id'] != identity or
                    sample.get('same_entity_as_screen') is not True or
                    sample.get('source_update_times_available') is not False or not isinstance(point.get('screen'), dict)):
                raise ValueError('unique same-owned-entity screen/map binding required')
            identities.add(identity)
            start, finish = sample.get('read_started_game_clock'), sample.get('read_finished_game_clock')
            uv = sample.get('position') or {}
            if (not _number(start) or not _number(finish) or not projected <= start <= finish <= now_game or
                    now_game-start > max_age_seconds or not all(_number(uv.get(a)) and -.25 <= uv[a] <= 1.25 for a in ('x','y'))):
                raise ValueError('map-position observation expired, future, or invalid')
            native.append((position['x'], position['z']))
            mapped.append((uv['x'], uv['y']))
            evidence.append({'name': name, 'ui_entity_id': identity, 'world_position_native': deepcopy(position),
                'map_position': deepcopy(uv), 'read_started_game_clock': start, 'read_finished_game_clock': finish})
        if names != set(requested):
            raise ValueError('returned point set incomplete')
        xyz, uv = np.asarray(native, dtype=float), np.asarray(mapped, dtype=float)
        if len(np.unique(xyz, axis=0)) < 4 or np.any(np.ptp(xyz,axis=0)*unit < minimum_axis_span_km):
            raise ValueError('independent noncoincident native x/z spans required')
        center = xyz.mean(axis=0)
        scale = float(np.sqrt(np.mean(np.sum((xyz-center)**2,axis=1))))
        design = np.column_stack(((xyz-center)/scale, np.ones(len(xyz))))
        coefficients, _, rank, singular = np.linalg.lstsq(design, uv, rcond=None)
        condition = float(singular[0]/singular[-1]) if singular[-1] > 0 else float('inf')
        if rank != 3 or not isfinite(condition) or condition > max_condition_number:
            raise ValueError('native/map landmarks are collinear or poorly conditioned')
        affine = coefficients[:2,:].T/scale
        if affine[0,0] <= 0 or affine[1,1] >= 0:
            raise ValueError('map axes are swapped, reflected, or not east/north aligned')
        cross = max(abs(affine[0,1]/affine[0,0]), abs(affine[1,0]/affine[1,1]))
        if cross > max_axis_cross_fraction:
            raise ValueError('rotated or sheared map projection is not supported')
        slopes = np.array([np.dot(xyz[:,i]-center[i], uv[:,i]-uv[:,i].mean())/
                           np.dot(xyz[:,i]-center[i], xyz[:,i]-center[i]) for i in (0,1)])
        intercepts = uv.mean(axis=0)-slopes*center
        predicted = xyz*slopes+intercepts
        residuals = np.linalg.norm(predicted-uv, axis=1)
        max_residual = float(residuals.max())
        span = float(np.max(np.linalg.norm(uv-uv.mean(axis=0),axis=1)))
        relative = max_residual/span if span > 0 else float('inf')
        if max_residual > max_map_residual or relative > .01:
            raise ValueError('owned map correspondences have inconsistent residuals')
        dimensions_native = (1/slopes[0], -1/slopes[1])
        width, height = (float(v*unit) for v in dimensions_native)
        if not all(1 <= v <= 200 for v in (width,height)):
            raise ValueError('calibrated dimensions outside the declared 1..200 km envelope')
        origin = (.5-intercepts)/slopes
        own = [s for s in world.ships if s.own]
        raw_own = frame.get('own_ship') or {}
        if (len(own) != 1 or own[0].entity_id != world.own_id or raw_own.get('uiId') != world.own_id or
                own[0].native_xz is None or own[0].map_xy is None or
                not all(_number(v) for v in (*own[0].native_xz,*own[0].map_xy))):
            raise ValueError('observed own native/map correspondence required as an independent check')
        own_predicted = np.asarray(own[0].native_xz)*slopes+intercepts
        own_error = float(np.linalg.norm((own_predicted-np.asarray(own[0].map_xy))*np.array([width,height])))
        if own_error > max_own_crosscheck_km:
            raise ValueError('owned-point map origin disagrees with independent own-ship observation')
        starts = [p['read_started_game_clock'] for p in evidence]
        ends = [p['read_finished_game_clock'] for p in evidence]
        signature = {'capture_id':capture_id,'context':list(context),'build':build,'map_name':world.map_name,
            'scenario':info[0]['scenario'],'request_id':request_id,'source_frame':source,'projection_tick':tick,
            'native_unit_km':unit,'points':evidence}
        return {'state':'candidate','verified':False,'method':'owned_projection_affine_axes',
            'capture_id':capture_id,'context':list(context),'session':context[0],'battle_serial':context[1],
            'build':build,'game_version':version,'map_name':world.map_name,'mapName':world.map_name,
            'scenario':info[0]['scenario'],'own_ui_id':world.own_id,
            'own_parameter_id':(raw_own.get('parameter_binding') or {}).get('parameter_id'),
            'map_key':[context[0],context[1],version,world.map_name,info[0]['scenario']],
            'native_unit_km':unit,'native_unit_source':'world.native_unit_km',
            'width_km':width,'height_km':height,'width_native':float(dimensions_native[0]),'height_native':float(dimensions_native[1]),
            'origin_native':{'x':float(origin[0]),'z':float(origin[1])},
            'origin_native_km':{'x':float(origin[0]*unit),'z':float(origin[1]*unit)},
            'origin_semantics':'native coordinate of normalized minimap (0.5,0.5); centered map origin',
            'top_left_native':{'x':float(origin[0]-dimensions_native[0]/2),'z':float(origin[1]+dimensions_native[1]/2)},
            'affine_native_to_minimap':{'x_coefficients':[float(slopes[0]),0.,float(intercepts[0])],
                                        'y_coefficients':[0.,float(slopes[1]),float(intercepts[1])]},
            'max_absolute_map_residual':max_residual,'max_relative_residual':relative,
            'max_axis_cross_fraction':float(cross),'geometry_condition_number':condition,
            'own_crosscheck_error_km':own_error,'source_frame':source,'request_source_sequence':request_source,
            'world_source_frame':world.sequence,'world_game_clock_unchanged':world.game_clock,
            'projection_tick':tick,'request_id':request_id,'packet_game_clock':stamp,
            'read_started_game_clock':min(starts),'read_finished_game_clock':max(ends),'observed_at':max(ends),
            'samples':len(evidence),'points':evidence,
            'evidence_sha256':hashlib.sha256(json.dumps(signature,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
            'source_update_times_available':False,'uses_map_border_ratio':False,'assumes_square_map':False,
            'collision_geometry_verified':False,'ballistic_occlusion_verified':False,
            'weapon_release_authorized':False,'gameplay_inputs':0}
    except (ValueError,TypeError,KeyError,AttributeError,np.linalg.LinAlgError) as error:
        return _unavailable(str(error))


class MapProjectionCalibrator:
    def __init__(self, capture_id, build=client_profile.build(), required_packets=3, *,
                 consistency_relative_tolerance=.002, origin_tolerance_km=.025):
        if not isinstance(capture_id,str) or not capture_id or not isinstance(build,str) or not build:
            raise ValueError('explicit calibration capture/build required')
        if type(required_packets) is not int or not 2 <= required_packets <= 8:
            raise ValueError('2..8 distinct consistent packets required')
        if (not _number(consistency_relative_tolerance) or not 0 < consistency_relative_tolerance <= .01 or
                not _number(origin_tolerance_km) or not 0 < origin_tolerance_km <= .1):
            raise ValueError('bounded consistency tolerances required')
        self.capture_id,self.build,self.required_packets=capture_id,build,required_packets
        self.relative,self.origin_tolerance=consistency_relative_tolerance,origin_tolerance_km
        self.context=None;self.history=[];self.last_tick=None;self.last_stamp=None;self.last_fingerprint=None
        self.verified_result=None;self.invalidated=False;self.result=_unavailable('not_observed')

    def _consistent(self, first, second):
        if abs(first['native_unit_km']/second['native_unit_km']-1) > 1e-4:
            return False
        if any(abs(first[k]/second[k]-1) > self.relative for k in ('width_native','height_native')):
            return False
        a,b=first['origin_native'],second['origin_native']
        return hypot(a['x']-b['x'],a['z']-b['z'])*second['native_unit_km'] <= self.origin_tolerance

    def observe(self, packet, world, frame, *, now_game, expected_request):
        candidate=fit_owned_map_projection(packet,world,frame,capture_id=self.capture_id,build=self.build,
                                            now_game=now_game,expected_request=expected_request)
        if candidate['state']!='candidate':
            self.history=[];self.result=candidate;return deepcopy(self.result)
        context=tuple(candidate[k] for k in ('session','battle_serial','build','map_name','scenario','own_ui_id'))
        if self.context is None:self.context=context
        if context!=self.context:
            self.history=[];self.result=_unavailable('calibration battle/map/own binding changed')
            self.result['invalidates_previous_verification']=self.verified_result is not None
            return deepcopy(self.result)
        if self.invalidated:
            self.result=_unavailable('previously verified geometry contradicted; explicit new calibration object required')
            self.result['invalidates_previous_verification']=True
            return deepcopy(self.result)
        tick,stamp=candidate['projection_tick'],candidate['observed_at']
        if self.last_tick is not None and tick<=self.last_tick:
            if tick==self.last_tick and candidate['evidence_sha256']==self.last_fingerprint:
                return dict(deepcopy(self.result),duplicate_packet=True,new_consistent_packet=False)
            self.history=[];self.result=_unavailable('projection tick regressed or same tick payload changed')
            return deepcopy(self.result)
        if self.last_stamp is not None and stamp<=self.last_stamp:
            self.history=[];self.result=_unavailable('new projection tick did not provide a newer map read')
            return deepcopy(self.result)
        self.last_tick,self.last_stamp,self.last_fingerprint=tick,stamp,candidate['evidence_sha256']
        if self.verified_result is not None:
            if not self._consistent(candidate,self.verified_result):
                self.invalidated=True;self.history=[];self.result=_unavailable('verified map geometry contradicted by a new packet')
                self.result['invalidates_previous_verification']=True
            else:
                self.result=deepcopy(self.verified_result)
                self.result['latest_consistency_check']={k:candidate[k] for k in ('projection_tick','request_id','source_frame','observed_at')}
            return deepcopy(self.result)
        if self.history and not all(self._consistent(candidate,prior) for prior in self.history):
            self.history=[]
        self.history.append(candidate)
        self.history=self.history[-self.required_packets:]
        self.result=deepcopy(candidate)
        self.result.update(consistent_packets=len(self.history),required_packets=self.required_packets,new_consistent_packet=True)
        if len(self.history)>=self.required_packets:
            # Keep the final actual fit as the result; the other packets are
            # independent consistency evidence, not invented averaged samples.
            self.result.update(state='verified',verified=True,calibrated_at=candidate['observed_at'],
                source='multiple fresh consistent same-owned-entity native/map projection packets',
                source_packets=[{k:p[k] for k in ('projection_tick','request_id','source_frame','request_source_sequence',
                    'packet_game_clock','read_started_game_clock','read_finished_game_clock','evidence_sha256')}
                    for p in self.history],
                calibration_is_static_within_bound_context=True,
                verification_scope='map coordinate transform only; no terrain collision, spawn or ballistic validation')
            self.verified_result=deepcopy(self.result)
        return deepcopy(self.result)

    def status(self):
        return deepcopy(self.result)
