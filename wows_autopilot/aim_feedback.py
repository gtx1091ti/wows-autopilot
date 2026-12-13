"""Game-time query feedback for main-gun preparation, without game inputs.

Convergence is a geometric candidate, not a hit prediction or firing authority.
All positions are native world coordinates converted to kilometres, not pixels.
"""
from dataclasses import dataclass
from math import hypot,isfinite
from .world_state import component_rows,number,vector
from .weapon_ui import observed_weapon_mode
from .ranging_validation import assess_ranging
from .coarse_aim_points import world_offset_to_ship,ship_offset_to_world

@dataclass(frozen=True)
class AimQuery:
    context: str
    source_frame: int
    observed_at: float
    weapon_type: int
    ammo_id: int
    locked_target_id: int
    flight_time_game_s: float
    gun_position_km: tuple[float,float]
    hit_position_km: tuple[float,float]
    hoop_ready: bool
    gun_height_native: float | None=None
    hit_height_native: float | None=None

@dataclass(frozen=True)
class FeedbackConfig:
    spatial_tolerance_m: float
    stable_samples: int
    max_age_s: float
    aim_update_latency_s: float
    fire_input_latency_s: float
    max_updates: int=20
    height_tolerance_native: float | None=None

    def __post_init__(self):
        if not all(isfinite(v) for v in (self.spatial_tolerance_m,self.max_age_s,self.aim_update_latency_s,self.fire_input_latency_s)):raise ValueError('finite feedback parameters required')
        if self.spatial_tolerance_m<=0 or self.stable_samples<2 or self.max_age_s<=0 or min(self.aim_update_latency_s,self.fire_input_latency_s)<0 or self.max_updates<self.stable_samples:raise ValueError('invalid aim feedback config')
        if self.height_tolerance_native is not None and (not number(self.height_tolerance_native) or self.height_tolerance_native<=0):raise ValueError('positive native height tolerance required')

def extract_query(frame,target_id,verified_locked_target_id=None,*,ranging_semantics=None):
    """Old distance/time-only snapshots remain insufficient, never invented."""
    own=frame.get('own_ship') or {};control=own.get('fire_control') or {};hoop=control.get('hoop') or {}
    times=component_rows(frame,'aimAssist')
    unit=(frame.get('world_units') or {}).get('native_unit_meters')
    ammo=control.get('selected_ammo_ids',{}).get('main')
    gun=vector(hoop.get('gunPos'),('x','z'));hit=vector(hoop.get('hitPos'),('x','z'))
    missing=[]
    if not isinstance(frame.get('session'),str) or not frame['session'] or type(frame.get('battle_serial')) is not int:missing.append('battle_context')
    if type(frame.get('sequence')) is not int or not number(frame.get('game_clock')):missing.append('frame_clock')
    if len(times)!=1 or not number(times[0].get('collisionTime')) or times[0]['collisionTime']<=0:missing.append('flight_time')
    mode=observed_weapon_mode(frame,allow_legacy=True)
    if mode!=0:missing.append('selected_main_weapon')
    for name in ('aimAssist','selfVehicle'):
        rows=frame.get('components',{}).get('global',{}).get(name,[])
        if (type(own.get('uiId')) is not int or not isinstance(rows,list) or len(rows)!=1 or
            not isinstance(rows[0],dict) or rows[0].get('entity_id')!=own['uiId']):missing.append(name+'_owner')
    if type(ammo) is not int or ammo<=0:missing.append('selected_ammo_id')
    if gun is None:missing.append('gun_position')
    if hit is None:missing.append('predicted_hit_position')
    if not number(unit) or unit<=0:missing.append('world_unit_scale')
    if verified_locked_target_id!=target_id:missing.append('verified_main_target_lock')
    if hoop.get('isReady') not in (True,1):missing.append('ranging_not_ready')
    consistency=assess_ranging(frame)
    reviewed_locked_pair=(verified_locked_target_id==target_id and target_id is not None and
        ranging_semantics is not None and ranging_semantics.supports(frame,target_id))
    if not consistency['consistent'] and not (consistency['state']=='ranging_sources_disagree' and reviewed_locked_pair):
        missing.append(consistency['state'])
    if missing:return {'query':None,'missing':missing,'usable_for_fire_feedback':False}
    query=AimQuery(frame['session']+'/'+str(frame['battle_serial']),frame['sequence'],frame['game_clock'],
                   mode,ammo,verified_locked_target_id,times[0]['collisionTime'],
                   tuple(v*unit/1000 for v in gun),tuple(v*unit/1000 for v in hit),hoop.get('isReady') in (True,1),
                   (hoop.get('gunPos') or {}).get('y'),(hoop.get('hitPos') or {}).get('y'))
    return {'query':query,'missing':[],'usable_for_fire_feedback':True,
            'range_diagnostic':consistency,'reviewed_locked_pair':reviewed_locked_pair,
            'pairing_source':'collisionTime + hoop trajectory; UI distance retained separately' if reviewed_locked_pair else 'range agreement check'}

class AimFeedback:
    def __init__(self,config):self.config=config;self.reset()

    def reset(self):
        """Called when a global fire window is cancelled/completed/replaced."""
        self.key=None;self.last_frame=None;self.last_observed_at=None;self.stable=0;self.updates=0
        self.last_adjustable_frame=None;self.last_submitted_frame=None
        self.height_key=None

    def record_adjustment(self,context,source_frame,target_id,ammo_id):
        """Call only after an actuator actually sends the current aim request."""
        if ((context,target_id,ammo_id)!=self.key or source_frame!=self.last_adjustable_frame or
            source_frame==self.last_submitted_frame):raise ValueError('adjustment does not match current unsent request')
        self.updates+=1;self.last_submitted_frame=source_frame

    def update(self,query,target_id,ammo_id,target_position_at,now,*,prediction_observed_at=None,
               target_height_native=None,height_reference_id=None,impact_position_at=None,planned_fire_at=None,heading_at=None):
        """Prediction callback takes seconds since prediction_observed_at.

        By default its epoch is the query observation, for legacy callers.
        A newer query does not refresh an older target trajectory's timestamp.
        """
        key=(query.context,target_id,ammo_id)
        height_key=(height_reference_id,target_height_native)
        if key!=self.key or height_key!=self.height_key:
            self.reset();self.key=key;self.height_key=height_key
        base={'weapon_release_authorized':False,'input_sent':False,'stable_samples':self.stable}
        if query.source_frame==self.last_frame:return dict(base,state='duplicate_ignored')
        if self.last_frame is not None and query.source_frame<self.last_frame:
            self.stable=0;self.last_adjustable_frame=None;return dict(base,state='out_of_order',stable_samples=0)
        self.last_frame=query.source_frame
        self.last_adjustable_frame=None
        if self.last_observed_at is not None:
            gap=query.observed_at-self.last_observed_at
            if gap<=0:
                self.stable=0;return dict(base,state='query_clock_not_advancing',stable_samples=0)
            if gap>self.config.max_age_s:self.stable=0
        self.last_observed_at=query.observed_at
        age=now-query.observed_at
        if not isfinite(age) or not 0<=age<=self.config.max_age_s:
            self.stable=0;return dict(base,state='stale_query',stable_samples=0)
        if query.weapon_type!=0 or query.ammo_id!=ammo_id:
            self.stable=0;return dict(base,state='weapon_or_ammo_changed',stable_samples=0)
        if query.locked_target_id!=target_id:
            self.stable=0;return dict(base,state='target_lock_changed',stable_samples=0)
        if not query.hoop_ready or not isfinite(query.flight_time_game_s) or query.flight_time_game_s<=0:
            self.stable=0;return dict(base,state='wait_for_valid_query',stable_samples=0)
        height_requested=target_height_native is not None or height_reference_id is not None
        height_error=None
        if height_requested:
            if (not height_reference_id or not number(target_height_native) or
                not number(query.hit_height_native) or self.config.height_tolerance_native is None):
                self.stable=0;return dict(base,state='height_reference_unavailable',stable_samples=0)
            height_error=target_height_native-query.hit_height_native
        prediction_epoch=query.observed_at if prediction_observed_at is None else prediction_observed_at
        if not number(prediction_epoch) or not 0<=now-prediction_epoch<=self.config.max_age_s:
            self.stable=0;return dict(base,state='stale_prediction',stable_samples=0)
        if self.updates>=self.config.max_updates:return dict(base,state='adjustment_budget_exhausted')
        # The value is already game seconds: no ballistic compression is applied.
        flight=query.flight_time_game_s
        prediction_age=now-prediction_epoch
        impact_position_at=impact_position_at or target_position_at
        fire_horizon=prediction_age+self.config.fire_input_latency_s
        next_fire_horizon=prediction_age+self.config.aim_update_latency_s+self.config.fire_input_latency_s
        if planned_fire_at is not None:
            if not number(planned_fire_at) or planned_fire_at<now+self.config.aim_update_latency_s+self.config.fire_input_latency_s:
                self.stable=0;return dict(base,state='insufficient_time_for_scheduled_aim',stable_samples=0)
            fire_horizon=next_fire_horizon=planned_fire_at-prediction_epoch
        try:
            at_query=target_position_at(query.observed_at-prediction_epoch)
            at_fire=target_position_at(fire_horizon)
            desired=impact_position_at(fire_horizon+flight)
            next_reference=target_position_at(prediction_age+self.config.aim_update_latency_s)
            next_fire=target_position_at(next_fire_horizon)
            next_impact=impact_position_at(next_fire_horizon+flight)
        except (ValueError,OverflowError):
            self.stable=0;return dict(base,state='prediction_unavailable',stable_samples=0)
        if not all(isfinite(v) for v in (*at_query,*at_fire,*desired,*next_reference,*next_fire,*next_impact,*query.hit_position_km)):
            self.stable=0;return dict(base,state='invalid_prediction',stable_samples=0)
        # With native target lock the reticle preserves its target-relative
        # offset as the target translates. Evaluate v*T(r)-r (or the curved-path
        # displacement equivalent), not a stale absolute hit point against a
        # future target position. Tracking already covers pre-fire latency.
        current_offset=tuple(query.hit_position_km[i]-at_query[i] for i in (0,1))
        desired_offset=tuple(desired[i]-at_fire[i] for i in (0,1))
        relative_error=tuple(desired_offset[i]-current_offset[i] for i in (0,1))
        next_aim=tuple(next_reference[i]+next_impact[i]-next_fire[i] for i in (0,1))
        current_ship_offset=desired_ship_offset=None;release_heading=None
        residual_frame='locked_target_relative_world_xz'
        if heading_at is not None:
            try:
                query_heading=heading_at(query.observed_at-prediction_epoch);release_heading=heading_at(fire_horizon)
                current_local=world_offset_to_ship((current_offset[0],0.,current_offset[1]),query_heading)
                desired_local=world_offset_to_ship((desired_offset[0],0.,desired_offset[1]),release_heading)
                current_ship_offset=(current_local[0],current_local[2]);desired_ship_offset=(desired_local[0],desired_local[2])
                relative_error=tuple(desired_ship_offset[i]-current_ship_offset[i] for i in (0,1))
                next_delta=(next_impact[0]-next_fire[0],0.,next_impact[1]-next_fire[1])
                next_local=world_offset_to_ship(next_delta,heading_at(next_fire_horizon))
                next_world=ship_offset_to_world(next_local,heading_at(prediction_age+self.config.aim_update_latency_s))
                next_aim=(next_reference[0]+next_world[0],next_reference[1]+next_world[2])
                residual_frame='locked_target_ship_xz'
            except (ValueError,OverflowError):
                self.stable=0;return dict(base,state='heading_prediction_unavailable',stable_samples=0)
        residual=hypot(*relative_error)*1000
        horizontal_met=residual<=self.config.spatial_tolerance_m
        height_met=abs(height_error)<=self.config.height_tolerance_native if height_requested else None
        self.stable=self.stable+1 if horizontal_met and (height_met if height_requested else True) else 0
        converged=self.stable>=self.config.stable_samples
        if converged:self.updates=0
        self.last_adjustable_frame=query.source_frame
        return dict(base,state='geometric_candidate_converged' if converged else 'adjust',stable_samples=self.stable,
                    flight_time_game_s=flight,spatial_residual_m=residual,
                    aim_request_fire_at_game_clock=prediction_epoch+next_fire_horizon,
                    query_age_s=age,prediction_age_s=prediction_age,
                    desired_impact_position_km=desired,next_aim_position_km=next_aim,
                    current_reticle_offset_km=current_offset,desired_reticle_offset_km=desired_offset,
                    relative_aim_error_km=relative_error,residual_coordinate_frame=residual_frame,
                    current_reticle_offset_ship_km=current_ship_offset,desired_reticle_offset_ship_km=desired_ship_offset,
                    release_reference_heading_radians=release_heading,
                    prediction_update_is_not_camera_command=True,
                    geometry_dimensions=3 if height_requested else 2,
                    horizontal_tolerance_met=horizontal_met,height_tolerance_met=height_met,
                    height_error_native=height_error,next_aim_height_native=target_height_native,
                    height_reference_id=height_reference_id,
                    required_additional_checks=['muzzle/target height and projection','current mount readiness',
                                                'terrain and target-part validity','global fire-window and risk approval'])
