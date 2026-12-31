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
    """One published request and at most one still-live predecessor.

    The handoff carries calibration coordinates only. Every accepted tick
    must have its own observed camera, target and weapon at the client.
    """
    # At 20 Hz allow a missed callback during a double tap, one callback
    # to install the new components, and the next one to read them.
    RENEW_BEFORE_S = .17

    def __init__(self,capture_id):
        self.capture_id=capture_id
        self.serial=0
        self.pending=None
        self.accepted_request=None
        self.last_latency=None

    def request(self,world,decision,now_game,lifetime=.4,*,stream=False):
        if not .05<=lifetime<=1 or not isfinite(now_game):raise ValueError('invalid projection request lifetime')
        if decision['source_frame']!=world.sequence:raise ValueError('decision frame differs')
        context=(world.source_session,world.battle_serial,decision['target_id'])
        old=self.pending
        previous=None
        if old and old['context']==context:
            req=old['request']
            left=req['expires_at_game_clock']-now_game
            if left>=0:
                if not stream:return None
                if 0<=world.sequence-req['source_sequence']<=1:
                    if decision.get('include_target_reference') is True:
                        old['next_decision']=decision
                    if (old.get('previous') or 'last_tick' not in old or
                            left>min(self.RENEW_BEFORE_S,lifetime*.5) or
                            req.get('target_reference_ui_id')!=context[-1] or
                            decision.get('include_target_reference') is not True):
                        return None
                    previous=old
        self.serial+=1
        request={'capture_id':self.capture_id,'session':world.source_session,'battle_serial':world.battle_serial,
            'source_sequence':world.sequence,'request_id':self.capture_id+':p'+str(self.serial),
            'expires_at_game_clock':now_game+lifetime,
            'points':[{'name':name,'position':dict(zip(('x','y','z'),point))} for name,point in decision['points'].items()]}
        if decision.get('include_target_reference') is True:
            request['target_reference_ui_id']=decision['target_id']
        current={'context':context,'request':request,'decision':decision,'issued_at':now_game,'lifetime':lifetime}
        if previous is not None:
            request['handover_from']=previous['request']['request_id']
            current['previous']=previous
            # These are rejection floors, never stored measurements.
            for key in ('after_input','last_tick','last_stamp'):
                if key in previous:current[key]=previous[key]
        self.pending=current
        return request

    def renew(self, world, context, now_game):
        """Service a live point lease between sensor ticks, never cold start it."""
        pending=self.pending
        if (not pending or pending['context']!=context or pending.get('previous') or
                (world.source_session,world.battle_serial)!=context[:2] or
                not 0<=now_game-pending.get('last_stamp',float('-inf'))<=.15):
            return None
        request=pending['request']
        remaining=request['expires_at_game_clock']-now_game
        if not 0<=remaining<=self.RENEW_BEFORE_S:return None
        decision=pending.get('next_decision',pending['decision'])
        if decision['source_frame']!=world.sequence or decision['target_id']!=context[-1]:
            return None
        return self.request(world,decision,now_game,lifetime=pending['lifetime'],stream=True)

    def after_press(self, context, completed):
        """Both point sets need fresh measurements after the shared input."""
        pending=self.pending
        if (not pending or pending.get('context')!=context or not isinstance(completed,(int,float))
                or not isfinite(completed)):
            return False
        request=pending.get('request') or {}
        if (request.get('target_reference_ui_id')!=context[-1] or
                request.get('capture_id')!=self.capture_id or
                (request.get('session'),request.get('battle_serial'))!=context[:2] or
                request.get('expires_at_game_clock',0.)<=completed):
            return False
        pending['after_input']=max(pending.get('after_input',float('-inf')),completed)
        return True

    def accept(self,packet,now_game,*,tracking_frame=None):
        self.accepted_request=None
        current=self.pending
        if current is None:return None
        if type(now_game) not in (int,float) or not isfinite(now_game):return None
        if now_game>current['request']['expires_at_game_clock']:
            self.pending=None
            return None
        if (packet.get('capture_id')!=self.capture_id or
                (packet.get('session'),packet.get('battle_serial'))!=current['context'][:2]):
            return None
        projection=packet.get('projection') or {}
        if not isinstance(projection,dict) or projection.get('state')!='projected_observations':return None
        identity=projection.get('request_id')
        source=current
        if identity!=current['request']['request_id']:
            source=current.get('previous')
            if (type(tracking_frame) is not int or not source or source['context']!=current['context']
                    or identity!=source['request']['request_id'] or now_game>source['request']['expires_at_game_clock']):
                return None
        request=source['request']
        stamp=packet.get('game_clock')
        if type(stamp) not in (int,float) or not source['issued_at']<=stamp<=now_game or now_game-stamp>.25:return None
        if stamp<=current.get('after_input',float('-inf')):return None
        tick=packet.get('projection_tick')
        if type(tick) is not int or tick<=current.get('last_tick',-1) or stamp<=current.get('last_stamp',float('-inf')):
            return None
        tracking=type(tracking_frame) is int
        if tracking and (packet.get('source_frame')!=tracking_frame or
                         not 0<=tracking_frame-request['source_sequence']<=1):
            return None
        if (projection.get('source_sequence',request['source_sequence'])!=request['source_sequence'] or
                projection.get('projection_sequence',packet.get('source_frame'))!=packet.get('source_frame')):
            return None
        weapon=packet.get('own_weapon')
        if isinstance(weapon,dict) and (
                weapon.get('request_id',identity)!=identity or
                weapon.get('request_source_sequence',request['source_sequence'])!=request['source_sequence'] or
                any(weapon.get(k,packet.get(k))!=packet.get(k)
                    for k in ('projection_tick','capture_id','session','battle_serial','source_frame'))):
            return None
        expected={p['name']:p['position'] for p in request['points']}
        returned=projection.get('points')
        if (not isinstance(returned,list) or len(returned)!=len(expected) or
                any(not isinstance(p,dict) or not isinstance(p.get('name'),str) for p in returned) or
                {p['name'] for p in returned}!=set(expected)):return None
        if any(p.get('world_position_native')!=expected[p['name']] for p in returned):return None
        reference=projection.get('target_reference')
        if 'target_reference_ui_id' in request:
            if not isinstance(reference,dict):return None
            if reference.get('state')=='observed' and reference.get('target_ui_id')!=request['target_reference_ui_id']:return None
        follow=(tracking and 'target_reference_ui_id' in request and reference.get('state')=='observed'
                and isinstance(packet.get('own_weapon'),dict))
        if source is not current and not follow:return None
        if follow:
            current.update(last_tick=tick,last_stamp=stamp)
            if source is current:
                current.pop('previous',None)
        else:
            self.pending=None
        self.accepted_request=request
        self.last_latency=stamp-source['issued_at']
        return {'context':source['context'],'decision':source['decision'],'projection':projection,'projection_tick':tick,
                 'capture_id':packet['capture_id'],'session':packet['session'],'battle_serial':packet['battle_serial'],
                 'source_frame':packet.get('source_frame'),'game_clock':stamp,
                 'own_weapon':deepcopy(packet.get('own_weapon')),
                 'projected_at_game_clock':stamp,'observed_latency_seconds':self.last_latency,
                 'same_request_may_be_reused_for_calibration':False}
