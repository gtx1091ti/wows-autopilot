"""Reconstruct a typed battlefield from actual ModsAPI telemetry.

Native coordinates stay explicit until distance calibration is observed. Ship
speed in UI knots is never silently substituted for game-world coordinate speed.
"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from math import cos, degrees, hypot, isfinite, radians, sin
from collections import deque
from .map_scale import MapScaleEstimator
from .sampled_speed import trace_rows
from .surface_course import CourseFix, SurfaceCourse


def number(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and isfinite(value)


def vector(value, axes):
    if not isinstance(value,dict) or not all(number(value.get(axis)) for axis in axes):
        return None
    return tuple(float(value[axis]) for axis in axes)


def allied_course(samples, clock, east, north, heading):
    """Causal velocity in map km/s for both navigation consumers.

    Several distinct HUD frames may contain a single minimap fix. Keep
    their timestamps: differentiating only the last pair turns a steady
    ally into alternating stationary and 50+ knot obstacles.
    """
    if not all(number(v) for v in (clock,east,north)):
        samples.clear()
        return None
    if samples and not 0 < clock-samples[-1][0] <= 1.5:
        samples.clear()
    samples.append((clock,east,north))
    # Four seconds stabilises the minimap publication cadence; a 1.5 s
    # uninterrupted prefix is sufficient to start using the estimate.
    while samples and clock-samples[0][0]>4:
        samples.popleft()
    if len(samples)<4 or clock-samples[0][0]<1.5:
        return None
    middle=sum(t for t,_,_ in samples)/len(samples)
    scale=sum((t-middle)**2 for t,_,_ in samples)
    vx=sum((t-middle)*(x-east) for t,x,_ in samples)/scale
    vn=sum((t-middle)*(n-north) for t,_,n in samples)/scale
    speed=hypot(vx,vn)
    if speed>65*.0026854:
        samples.clear()
        return None
    if number(heading) and speed>.0026854:
        sx,sn=sin(radians(heading)),cos(radians(heading))
        forward=sx*vx+sn*vn
        if abs(forward)>.94*speed:
            # Reduce lag through modest turns. Retain a cross-track
            # component, and preserve astern motion and large slips.
            vx+=.7*(forward*sx-vx)
            vn+=.7*(forward*sn-vn)
    return vx,vn


def component_rows(frame,name):
    rows=frame.get('components',{}).get('global',{}).get(name,[])
    return [row['data'] for row in rows if isinstance(row,dict) and isinstance(row.get('data'),dict)] if isinstance(rows,list) else []


@dataclass(frozen=True)
class ShipState:
    entity_id: int
    team_id: int
    own: bool
    kind: str | None
    alive: bool
    hp: float | None
    max_hp: float | None
    native_xz: tuple[float,float] | None
    map_xy: tuple[float,float] | None
    heading_degrees: float | None
    native_velocity_xz: tuple[float,float] | None
    distance_km: float | None
    secondary_priority: bool | None
    screen_xy: tuple[float,float] | None
    metric_xz_km: tuple[float,float] | None = None
    map_velocity_xy: tuple[float,float] | None = None
    metric_velocity_xz_km_s: tuple[float,float] | None = None
    parameter_id: int | None = None
    replicated_entity_id: int | None = None
    allied_course_km_s: tuple[float,float] | None = None
    reacquired_course_km_s: tuple[float,float] | None = None
    reacquired_uncertainty_km: float = 0.


@dataclass(frozen=True)
class Battlefield:
    source_session: str
    battle_serial: int
    sequence: int
    game_clock: float
    age_seconds: float
    map_name: str | None
    mode: str | None
    own_id: int | None
    speed_knots: float | None
    telegraph: int | None
    rudder_command: int | None
    rudder_radians: float | None
    native_unit_km: float | None
    ships: tuple[ShipState,...]
    consumables: tuple[dict,...]
    issues: tuple[str,...]
    map_width_km: float | None = None
    map_height_km: float | None = None
    map_calibration: dict | None = None
    jammed_axes: frozenset = frozenset()
    collision_warning_level: int | None = None
    native_position_samples: tuple = ()
    mobility: tuple = ()
    damaged_axes: frozenset = frozenset()


def jammed_controls(frame):
    """Raw damage flags, including controls which still work at reduced rate."""
    return frozenset(('telegraph','rudder')[r['type']] for r in component_rows(frame,'cruise')
                     if type(r.get('type')) is int and r['type'] in (0,1) and r.get('jammed') is True)


def blocked_controls(frame,damaged):
    """A soft critical changes capability, not input ownership.

    The cruise component reports each axis separately. A missing capability,
    duplicate axis or unreadable detent must not grant control.
    """
    if not damaged:
        return damaged
    blocked=set(damaged)
    for ix,name in enumerate(('telegraph','rudder')):
        if name not in damaged:
            continue
        group=[r for r in component_rows(frame,'cruise')
               if type(r.get('type')) is int and r['type']==ix]
        if len(group)!=1:
            continue
        row=group[0]
        if (row.get('softCriticalEnabled') is True and row.get('jammed') is True
                and type(row.get('state')) is int and number(row.get('value'))
                and row['state'] in (range(-1,5) if ix==0 else range(-2,3))):
            blocked.discard(name)
    return frozenset(blocked)


class SettledMapAnchor:
    """Bind a local translation from two independent, stationary ship samples.

    Scale and orientation always come from the build and current map crop. This
    does not certify the map or replace the later independent projection.
    """
    def __init__(self):
        self.key=self.previous=self.bound=None

    def observe(self,proof,entity,native,marker,unit,stopped):
        context=proof['context']
        bounds=proof['bounds_native']
        key=(entity,context['session'],context['battle_serial'],context['map'],context['scenario'],
             proof['width_km'],proof['height_km'],bounds['xmin'],bounds['zmax'])
        if key!=self.key:
            self.key=key;self.previous=self.bound=None
        if (not number(unit) or unit<=0 or
                abs(proof['width_native']*unit-proof['width_km'])>.001 or
                abs(proof['height_native']*unit-proof['height_km'])>.001):
            self.previous=self.bound=None
            return
        if self.bound is not None:
            proof['settled_anchor']=self.bound.copy()
            return
        if not stopped or not native or not marker or type(entity) is not int:
            self.previous=None
            return
        width,height=proof['width_km'],proof['height_km']
        x,n=marker[0]*width,(1-marker[1])*height
        if (not 0<x<width or not 0<n<height or
                hypot((native[0]-bounds['xmin'])*unit-x,(native[1]-bounds['zmax'])*unit+marker[1]*height)>.002):
            self.previous=None
            return
        seq=context['source_frame'];t=context['game_clock']
        old=self.previous
        self.previous=(seq,t,native,marker)
        if (old is None or seq!=old[0]+1 or not 0<t-old[1]<=1 or
                hypot(native[0]-old[2][0],native[1]-old[2][1])*unit>.001 or
                hypot((marker[0]-old[3][0])*width,(marker[1]-old[3][1])*height)>.001):
            return
        self.bound=dict(own_ui_id=entity,source_frame=seq,first_frame=old[0],
            native_unit_km=unit,native_xz=native,marker_xy=marker)
        proof['settled_anchor']=self.bound.copy()


def own_navigation_position(world,own,width,height):
    """Arena east/north km. Keep raw map_xy untouched for independent calibration.

    mapPosition is a rendered marker that can repeat for several observations.
    Use the native coordinate only under the verified transform for this battle.
    """
    proof=getattr(world,'map_calibration',None) or {}
    unit=getattr(world,'native_unit_km',None)
    origin=vector(proof.get('origin_native_km'),('x','z'))
    native=getattr(own,'native_xz',None)
    if (proof.get('verified') is True and proof.get('state')=='verified' and
            proof.get('method')=='owned_projection_affine_axes' and origin and
            native and len(native)==2 and all(number(v) for v in native) and
            proof.get('context')==[world.source_session,world.battle_serial] and
            proof.get('map_name')==world.map_name and proof.get('own_ui_id')==own.entity_id and own.own and
            number(unit) and unit>0 and number(proof.get('native_unit_km')) and
            abs(proof['native_unit_km']/unit-1)<=1e-4 and
            all(number(proof.get(k)) and abs(proof[k]-d)<=.01 for k,d in (('width_km',width),('height_km',height)))):
        return (width/2+native[0]*unit-origin[0],height/2+native[1]*unit-origin[1],'native_affine')
    anchor=proof.get('settled_anchor')
    if anchor and proof.get('method')=='static_map_current_frame_dimensions':
        ctx=proof['context']
        if (proof.get('scope')=='current_frame' and ctx['source_frame']==world.sequence and
                ctx['session']==world.source_session and ctx['battle_serial']==world.battle_serial and
                ctx['map']==world.map_name and anchor['own_ui_id']==own.entity_id and own.own and
                anchor['source_frame']<=world.sequence and number(unit) and unit>0 and
                abs(unit/anchor['native_unit_km']-1)<=1e-4 and
                abs(proof['width_km']-width)<=.001 and abs(proof['height_km']-height)<=.001 and
                native and len(native)==2 and all(number(v) for v in native)):
            x0,z0=anchor['native_xz'];u,v=anchor['marker_xy']
            return (u*width+(native[0]-x0)*unit,(1-v)*height+(native[1]-z0)*unit,'native_settled')
    return (width*own.map_xy[0],height*(1-own.map_xy[1]),'map_marker')


class WorldBuilder:
    def __init__(self,max_age=2.0,*,map_dimensions=None,static_maps=None):
        self.max_age=max_age
        self.static_maps=static_maps
        self._map_dimensions=None
        if map_dimensions is not None:
            if not isinstance(map_dimensions,dict):
                raise ValueError('context-bound map dimension declaration required')
            if any(not isinstance(map_dimensions.get(k),str) or not map_dimensions[k].strip()
                   for k in ('build','map','scenario','source')):
                raise ValueError('map declaration needs build/map/scenario/source')
            if any(not number(map_dimensions.get(k)) or not 1<=map_dimensions[k]<=200
                   for k in ('width_km','height_km')):
                raise ValueError('finite declared map dimensions within 1–200 km required')
            self._map_dimensions={k:map_dimensions[k] for k in ('build','map','scenario','source','width_km','height_km')}
        self.context=None
        self._projection_map=None
        self.last_sequence=-1
        self.history={}
        self.map_history={}
        self.contact_courses={}
        self.collision_fixes={}
        self.ally_samples={}
        self.map_scale=MapScaleEstimator()
        self.native_unit=None
        self.map_motion_anchor=None
        self._settled_anchor=SettledMapAnchor()
        self.settled_samples=0

    def accept_map_projection_calibration(self,proof):
        """Cache a verified same-battle static transform; never renew its source time."""
        from copy import deepcopy
        if (not isinstance(proof,dict) or proof.get('state')!='verified' or proof.get('verified') is not True or
                proof.get('method')!='owned_projection_affine_axes' or self.context is None or
                tuple(proof.get('map_key',()))!=self.context or
                any(not number(proof.get(k)) or not 1<=proof[k]<=200 for k in ('width_km','height_km')) or
                not number(proof.get('native_unit_km')) or proof['native_unit_km']<=0 or
                not isinstance(proof.get('source_packets'),list) or len(proof['source_packets'])<2):
            raise ValueError('verified same-context owned map projection required')
        self._projection_map=deepcopy(proof)

    def build(self,frame,now_utc=None):
        if frame.get('schema')!=2:
            raise ValueError('telemetry schema 2 required')
        now_utc=now_utc or datetime.now(timezone.utc)
        captured=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        age=(now_utc-captured).total_seconds()
        if not 0<=age<=self.max_age:
            self.history.clear()
            self.map_history.clear()
            self.contact_courses.clear()
            self.collision_fixes.clear()
            self.ally_samples.clear()
            raise ValueError('stale or future telemetry')
        battle_info=component_rows(frame,'battleInfo')
        info=battle_info[0] if len(battle_info)==1 else {}
        context=(frame.get('session'),frame.get('battle_serial'),frame.get('game_version'),
                 info.get('mapName'),info.get('scenario'))
        if not context[0] or type(context[1]) is not int:
            raise ValueError('missing telemetry session identity')
        if context!=self.context:
            self.context=context
            self._projection_map=None
            self.history.clear()
            self.map_history.clear()
            self.contact_courses.clear()
            self.collision_fixes.clear()
            self.ally_samples.clear()
            self.last_sequence=-1
            self.native_unit=None
            self.map_motion_anchor=None
            self._settled_anchor=SettledMapAnchor()
            self.settled_samples=0
            self.map_scale.reset(context)
        sequence=frame['sequence'];clock=frame['game_clock']
        if type(sequence) is not int or sequence<=self.last_sequence or not number(clock):
            raise ValueError('duplicate/out-of-order telemetry or invalid game clock')
        self.last_sequence=sequence
        if not frame.get('battle_started'):
            self.history.clear()
            self.map_history.clear()
            self.contact_courses.clear()
            self.collision_fixes.clear()
            self.ally_samples.clear()
            raise ValueError('not in active battle')
        own=frame.get('own_ship') or {}
        own_id=own.get('uiId')
        entities=frame.get('components',{}).get('visible_entities',{})
        candidates=list(frame.get('visible_ships',[]))
        if own_id is not None and not any(v.get('uiId')==own_id for v in candidates):
            candidates.append(own)
        ships=[];calibrations=[];seen=set();issues=[]
        own_map=vector(entities.get(str(own_id),{}).get('mapPosition',{}).get('position'),('x','y'))
        # mapBorder.ratio is a UI scale, not evidence of a square physical map.
        # Width and height must be independently solved or explicitly declared
        # for this exact build/map/scenario; one range cannot recover two axes.
        for raw in candidates:
            identity=raw.get('uiId');team=raw.get('teamId')
            if type(identity) is not int or type(team) is not int:
                issues.append('invalid ship identity/team');continue
            if identity in seen:
                raise ValueError('duplicate ship identity')
            seen.add(identity)
            components=entities.get(str(identity),{})
            position=vector(raw.get('position'),('x','z'))
            map_position=components.get('mapPosition',{})
            yaw=map_position.get('yaw')
            hp=(raw.get('health') or {}).get('health');maximum=(raw.get('health') or {}).get('maxHealth')
            if not(number(hp) and number(maximum)):
                hp=components.get('health',{}).get('value')
                maximum=components.get('health',{}).get('max')
            if not(number(hp) and number(maximum) and 0<=hp<=maximum and maximum>0):
                hp=maximum=None
            velocity=None
            previous=self.history.get(identity)
            if position and previous and 0<clock-previous[0]<=self.max_age:
                elapsed=clock-previous[0]
                velocity=((position[0]-previous[1][0])/elapsed,(position[1]-previous[1][1])/elapsed)
            if position:
                self.history[identity]=(clock,position)
            map_xy=vector(map_position.get('position'),('x','y'))
            map_velocity=None
            previous_map=self.map_history.get(identity)
            if map_xy and previous_map and 0<clock-previous_map[0]<=self.max_age:
                dt=clock-previous_map[0]
                map_velocity=((map_xy[0]-previous_map[1][0])/dt,(map_xy[1]-previous_map[1][1])/dt)
            if map_xy:
                self.map_history[identity]=(clock,map_xy)
            distance=components.get('distance',{}).get('distanceToShip')
            native_distance=components.get('distance',{}).get('distanceToShipBW')
            if identity!=own_id and number(distance) and number(native_distance) and distance>0 and native_distance>0:
                calibrations.append(distance/native_distance)
            if identity!=own_id and own_map and map_xy and number(distance) and distance>0 and info.get('mapName'):
                self.map_scale.add(context,(sequence,identity),map_xy[0]-own_map[0],map_xy[1]-own_map[1],distance)
            target=components.get('target',{}).get('atbaPriorityTarget')
            screen=components.get('screenPosition',{})
            replicated=components.get('vehicle',{}).get('id')
            replicated=int(replicated) if number(replicated) and replicated>0 and replicated==int(replicated) else None
            ships.append(ShipState(identity,team,identity==own_id,raw.get('subtype'),bool(raw.get('alive')),
                         hp,maximum,position,map_xy,
                         degrees(yaw)%360 if number(yaw) else None,velocity,
                         float(distance) if number(distance) else None,
                         target if isinstance(target,bool) else None,
                         vector(screen.get('position'),('x','y')) if screen.get('behindCamera') is False else None,
                         map_velocity_xy=map_velocity,replicated_entity_id=replicated,
                         parameter_id=raw.get('parameter_binding',{}).get('parameter_id') if type(raw.get('parameter_binding',{}).get('parameter_id')) is int else None))
        self.history={k:v for k,v in self.history.items() if k in seen}
        self.map_history={k:v for k,v in self.map_history.items() if k in seen}
        unit=self.native_unit
        api_unit=frame.get('world_units',{}).get('native_unit_meters')
        if number(api_unit) and api_unit>0:
            unit=api_unit/1000
        if calibrations:
            if max(calibrations)-min(calibrations)<=max(calibrations)*.01:
                unit=sum(calibrations)/len(calibrations)
            else:
                unit=None
                issues.append('inconsistent coordinate/distance scale')
        self.native_unit=unit
        if unit is None:
            issues.append('native coordinate unit not yet calibrated from visible target distance')
        own_native=vector(own.get('position'),('x','z'))
        speed_rows=[row for row in component_rows(frame,'cruise') if row.get('type')==0]
        stopped=len(speed_rows)==1 and number(speed_rows[0].get('value')) and abs(speed_rows[0]['value'])<.05
        self.settled_samples=self.settled_samples+1 if stopped else 0
        # Native position and rendered map position update at different instants.
        # Own-motion calibration uses settled endpoints, not biased moving samples.
        if self.settled_samples>=2 and own_native and own_map and unit and info.get('mapName'):
            if self.map_motion_anchor is None:
                self.map_motion_anchor=(own_native,own_map)
            else:
                anchor_native,anchor_map=self.map_motion_anchor
                native_delta=hypot(own_native[0]-anchor_native[0],own_native[1]-anchor_native[1])
                self.map_scale.add(context,('own_motion',sequence),own_map[0]-anchor_map[0],
                                   own_map[1]-anchor_map[1],native_delta*unit)
        map_calibration=self.map_scale.solve(confirmed_square=False)
        independently_solved=map_calibration['width_km'] is not None and map_calibration['height_km'] is not None
        declaration=self._map_dimensions
        declared_context_matches=bool(declaration and
            declaration['build']==str(frame.get('game_version','')).split(',')[-1].strip() and
            declaration['map']==info.get('mapName') and declaration['scenario']==info.get('scenario'))
        map_calibration.update(independently_measured=independently_solved,ui_ratio_used_for_aspect=False,
                               declaration_context_matches=declared_context_matches)
        if independently_solved and declared_context_matches:
            # Preserve the independent solution for navigation diagnostics.
            # A stateful marker observer also needs an invariant coordinate
            # system while that preliminary estimate is converging.
            map_calibration['declaration']=dict(declaration)
        if not independently_solved and declared_context_matches:
            map_calibration={'map_key':context,'samples':map_calibration['samples'],
                'width_km':float(declaration['width_km']),'height_km':float(declaration['height_km']),
                'method':'declared_context_bound_dimensions','source':declaration['source'],
                'declaration':dict(declaration),'independently_measured':False,
                'ui_ratio_used_for_aspect':False,'declaration_context_matches':True,
                'max_relative_residual':None,'independent_solution':map_calibration}
        if self.static_maps is not None and str(frame.get('game_version','')).split(',')[-1].strip()==self.static_maps.build:
            try:
                static=self.static_maps.resolve(info.get('mapName'),frame=frame)
                if static.get('scope')=='current_frame':
                    map_calibration=dict(static,method='static_map_current_frame_dimensions',map_key=context,
                        independently_measured=False,independent_distance_solution=map_calibration)
                    if self._projection_map is None:
                        self._settled_anchor.observe(map_calibration,own_id,own_native,own_map,unit,stopped)
                elif static.get('scope')=='nominal':
                    map_calibration['static_nominal_dimensions']=static
            except (ValueError,OSError) as error:
                issues.append('static map dimensions unavailable: '+str(error))
        proof=self._projection_map
        if proof is not None:
            capture=(frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')
            if (proof.get('capture_id')!=capture or unit is None or abs(unit/proof['native_unit_km']-1)>1e-4):
                raise ValueError('verified map projection capture or native unit changed')
            map_calibration=dict(proof,independently_measured=True,ui_ratio_used_for_aspect=False,
                independent_distance_solution=map_calibration,declaration_context_matches=declared_context_matches)
        map_width=map_calibration['width_km'];map_height=map_calibration['height_km']
        if map_width is None or map_height is None:
            issues.append('map width/height calibration incomplete')
        from dataclasses import replace
        rebuilt=[]
        courses={}
        # No phantom contacts. Keep only a short-lived velocity reference
        # for exact identity matches when a marker becomes visible again.
        visible_ids={s.entity_id for s in ships}
        fixes={key:fix for key,fix in self.collision_fixes.items()
               if key[0] not in visible_ids and 0<clock-fix.time<=min(1.5,self.max_age)
               and (key not in self.contact_courses or self.contact_courses[key].samples[-1][0]==fix.time)}
        allied={}
        for ship in ships:
            metric=None;velocity=None
            if not ship.own and ship.team_id!=own.get('teamId'):
                # Never let the one-frame difference of a held map marker
                # become a velocity in collision prediction or in tactics.
                estimate=None
                if ship.alive and ship.hp!=0 and ship.map_xy and map_width and map_height:
                    key=(ship.entity_id,ship.replicated_entity_id,ship.parameter_id,ship.team_id,
                         round(map_width,2),round(map_height,2))
                    track=courses[key]=self.contact_courses.get(key) or SurfaceCourse()
                    east=(ship.map_xy[0]-.5)*map_width
                    north=(.5-ship.map_xy[1])*map_height
                    measured=track.observe(clock,east,north,ship.heading_degrees,
                                           max_gap=min(self.max_age,1.5))
                    if measured is not None:
                        estimate=(measured[0]/map_width,-measured[1]/map_height)
                        if number(ship.heading_degrees) and ship.replicated_entity_id and ship.parameter_id:
                            fixes[key]=CourseFix(clock,east,north,ship.heading_degrees,measured)
                    elif key in self.collision_fixes:
                        previous=self.collision_fixes[key]
                        # A fresh fit replacing a missing marker is distinct
                        # from a live track reset by a jump or invalid velocity.
                        start=track.samples[0][0] if track.samples else None
                        if (start is not None and 0<start-previous.time<=min(self.max_age,1.5)
                                and clock-previous.time<=3.):
                            # A first point can still be on the previous HUD
                            # tick. Keep the reference, never that point's
                            # rejected estimate, until the new fit is ready.
                            fixes[key]=previous
                            match=previous.corroborate(clock,east,north,ship.heading_degrees)
                            if match is not None:
                                ship=replace(ship,reacquired_course_km_s=match[0],
                                             reacquired_uncertainty_km=match[1])
                ship=replace(ship,map_velocity_xy=estimate)
            if ship.native_xz and unit:
                metric=(ship.native_xz[0]*unit,ship.native_xz[1]*unit)
            elif ship.map_xy and own_map and own_native and unit and map_width:
                metric=(own_native[0]*unit+(ship.map_xy[0]-own_map[0])*map_width,
                        own_native[1]*unit-(ship.map_xy[1]-own_map[1])*map_height)
            if ship.native_velocity_xz and unit:
                velocity=tuple(v*unit for v in ship.native_velocity_xz)
            elif ship.map_velocity_xy and map_width:
                velocity=(ship.map_velocity_xy[0]*map_width,-ship.map_velocity_xy[1]*map_height)
            course=None
            if (not ship.own and ship.alive and ship.team_id==own.get('teamId') and
                    ship.map_xy and map_width and map_height):
                key=ship.entity_id,ship.replicated_entity_id,ship.parameter_id,map_width,map_height
                samples=allied[key]=self.ally_samples.get(key,deque(maxlen=32))
                course=allied_course(samples,clock,ship.map_xy[0]*map_width,
                                     (1-ship.map_xy[1])*map_height,ship.heading_degrees)
            rebuilt.append(replace(ship,metric_xz_km=metric,metric_velocity_xz_km_s=velocity,
                                   allied_course_km_s=course))
        self.ally_samples=allied
        self.contact_courses=courses
        self.collision_fixes=fixes
        ships=rebuilt
        speed=telegraph=rudder_command=rudder=None
        for row in component_rows(frame,'cruise'):
            if row.get('type')==0:
                speed=row.get('value') if number(row.get('value')) else None
                telegraph=row.get('state') if type(row.get('state')) is int else None
            elif row.get('type')==1:
                rudder=row.get('value') if number(row.get('value')) else None
                rudder_command=row.get('state') if type(row.get('state')) is int else None
        battle_info=component_rows(frame,'battleInfo')
        info=battle_info[0] if len(battle_info)==1 else {}
        # Keep raw source-tagged state numbers until each API enum is calibrated.
        from .fleet_motion import observed_mobility
        damaged=jammed_controls(frame)
        jammed=blocked_controls(frame,damaged)
        consumables=tuple(dict(item,source='Ship.getConsumablesState',num=-1 if item.get('num')==float('inf') else item.get('num'))
                          for item in own.get('consumables',[]))
        from .collision_state import collision_danger_snapshot,warning_level
        return Battlefield(context[0],context[1],sequence,clock,age,info.get('mapName'),info.get('battleType'),
                           own_id,speed,telegraph,rudder_command,rudder,unit,tuple(ships),consumables,tuple(issues),
                           map_width,map_height,map_calibration,
                           jammed,
                           warning_level(collision_danger_snapshot(frame)),
                           trace_rows(frame.get('own_motion_samples')),observed_mobility(own,damaged),damaged)
