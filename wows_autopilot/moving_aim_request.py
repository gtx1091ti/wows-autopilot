"""Decision-side moving world points and one-use projection replies; no inputs."""
from math import isfinite
from copy import deepcopy
from .coarse_aim_points import predicted_anchors,world_offset_to_ship,ship_offset_to_world

def moving_points(world,motion,dimensions,now_game,*,projection_delay=.1,flight_time=0.,
                  locked_target_id=None,flight_time_source_frame=None,dimension_to_native=1/15,
                  planned_fire_at_game_clock=None):
    if motion.context[:2]!=(world.source_session,world.battle_serial) or motion.source_frame!=world.sequence:
        raise ValueError('motion estimate does not belong to this observation')
    if not all(isfinite(v) for v in (now_game,projection_delay,flight_time)) or not 0<=projection_delay<=.5 or not 0<=flight_time<=30:
        raise ValueError('invalid projection/flight timing')
    age=now_game-motion.observed_at
    if not 0<=age<=1:raise ValueError('motion estimate expired')
    if flight_time>0 and (locked_target_id!=motion.target_id or flight_time_source_frame!=world.sequence):
        raise ValueError('flight time requires current matching target lock')
    reference_time=now_game+projection_delay
    fire_time=reference_time if planned_fire_at_game_clock is None else planned_fire_at_game_clock
    if not isfinite(fire_time) or not reference_time<=fire_time<=now_game+30:
        raise ValueError('planned fire time must follow projection and remain bounded')
    if planned_fire_at_game_clock is not None and locked_target_id!=motion.target_id:
        raise ValueError('preparing a held relative offset requires matching lock')
    # Lock follows target translation while we wait to fire. Only displacement
    # DURING flight belongs in the held lead. Including reload waiting travel
    # here would add that displacement again when native tracking moves us.
    current=predicted_anchors(dimensions,motion,age+projection_delay,world.native_unit_km,dimension_to_native)
    future=predicted_anchors(dimensions,motion,fire_time-motion.observed_at+flight_time,world.native_unit_km,dimension_to_native)
    reference_center=motion.at(reference_time-motion.observed_at)
    fire_center=motion.at(fire_time-motion.observed_at)
    offsets={name:(p[0]-fire_center[0]/world.native_unit_km,p[1],p[2]-fire_center[1]/world.native_unit_km) for name,p in future.items()}
    local_offsets={name:world_offset_to_ship(p,motion.heading_at(fire_time-motion.observed_at)) for name,p in offsets.items()}
    reference_native=(reference_center[0]/world.native_unit_km,0.,reference_center[1]/world.native_unit_km)
    placed={name:tuple(reference_native[i]+v for i,v in enumerate(ship_offset_to_world(p,motion.heading_at(reference_time-motion.observed_at))))
            for name,p in local_offsets.items()}
    points=dict(placed,body=current['upper_belt'])
    return {'target_id':motion.target_id,'source_frame':world.sequence,'issued_at_game_clock':now_game,
        'projection_reference_game_clock':reference_time,'planned_fire_at_game_clock':fire_time,
        'impact_reference_game_clock':fire_time+flight_time,
        'flight_time_game_seconds':flight_time,'prediction_model':motion.selected_model,
        'relative_offsets_native_world_axes':offsets,
        'relative_offsets_native_ship_axes':local_offsets,
        'waiting_displacement_compensated_by_native_lock':True,
        'held_frame_semantics_live_verified':False,
        'points':points,'weapon_release_authorized':False}

class ProjectionExchange:
    def __init__(self,capture_id):
        self.capture_id=capture_id;self.serial=0;self.pending=None;self.last_latency=None

    def request(self,world,decision,now_game,lifetime=.4):
        if not .05<=lifetime<=1 or not isfinite(now_game):raise ValueError('invalid projection request lifetime')
        if decision['source_frame']!=world.sequence:raise ValueError('decision frame differs')
        context=(world.source_session,world.battle_serial,decision['target_id'])
        if self.pending and self.pending['context']==context and now_game<=self.pending['request']['expires_at_game_clock']:
            return None
        self.serial+=1;identity=self.capture_id+':p'+str(self.serial)
        request={'capture_id':self.capture_id,'session':world.source_session,'battle_serial':world.battle_serial,
            'source_sequence':world.sequence,'request_id':identity,'expires_at_game_clock':now_game+lifetime,
            'points':[{'name':name,'position':dict(zip(('x','y','z'),point))} for name,point in decision['points'].items()]}
        if decision.get('include_target_reference') is True:
            request['target_reference_ui_id']=decision['target_id']
        self.pending={'context':context,'request':request,'decision':decision,'issued_at':now_game}
        return request

    def accept(self,packet,now_game):
        if self.pending is None:return None
        pending=self.pending;request=pending['request']
        if now_game>request['expires_at_game_clock']:self.pending=None;return None
        if (packet.get('capture_id')!=self.capture_id or packet.get('session')!=request['session'] or
            packet.get('battle_serial')!=request['battle_serial']):return None
        projection=packet.get('projection') or {};stamp=packet.get('game_clock')
        if projection.get('request_id')!=request['request_id'] or projection.get('state')!='projected_observations':return None
        if not isinstance(stamp,(int,float)) or not pending['issued_at']<=stamp<=now_game or now_game-stamp>.25:return None
        expected={p['name']:p['position'] for p in request['points']}
        returned=projection.get('points',[])
        if len(returned)!=len(expected) or {p.get('name') for p in returned}!=set(expected):return None
        if any(p.get('world_position_native')!=expected[p['name']] for p in returned):return None
        reference=projection.get('target_reference')
        if 'target_reference_ui_id' in request:
            if not isinstance(reference,dict):return None
            if reference.get('state')=='observed' and reference.get('target_ui_id')!=request['target_reference_ui_id']:return None
        self.pending=None;self.last_latency=stamp-pending['issued_at']
        return {'context':pending['context'],'decision':pending['decision'],'projection':projection,'projection_tick':packet['projection_tick'],
                'capture_id':packet['capture_id'],'session':packet['session'],'battle_serial':packet['battle_serial'],
                'source_frame':packet.get('source_frame'),'game_clock':stamp,
                'own_weapon':deepcopy(packet.get('own_weapon')),
                'projected_at_game_clock':stamp,'observed_latency_seconds':self.last_latency,
                'same_request_may_be_reused_for_calibration':False}
