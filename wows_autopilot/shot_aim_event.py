"""Shot preparation -> low-rate relative aim revisions, independent of frame rate."""
from dataclasses import dataclass
from math import isfinite,hypot
from .coarse_aim_points import PARTS,ship_offset_to_world
from .moving_aim_request import moving_points

@dataclass(frozen=True)
class ShotAimEvent:
    context: tuple
    sequence: int
    target_id: int
    part: str
    fire_at_game_clock: float
    reason: str='prepare_shot'

    def __post_init__(self):
        if (type(self.sequence) is not int or self.sequence<0 or self.part not in PARTS or
            not isfinite(self.fire_at_game_clock) or self.reason not in ('prepare_shot','revise_shot','final_shot_check')):
            raise ValueError('invalid explicit shot aim event')

class ShotAimDispatcher:
    def __init__(self,preparation_window_seconds=2,refresh_interval_seconds=.8,minimum_change_m=2):
        if not isfinite(preparation_window_seconds) or not .1<=preparation_window_seconds<=5:raise ValueError('invalid preparation window')
        if not isfinite(refresh_interval_seconds) or refresh_interval_seconds<.8:raise ValueError('aim refresh must be at least 0.8 seconds apart')
        if not isfinite(minimum_change_m) or minimum_change_m<0:raise ValueError('invalid aim deadband')
        self.window=preparation_window_seconds;self.context=None;self.last_issued_sequence=-1
        self.interval=refresh_interval_seconds;self.minimum_change_m=minimum_change_m
        self.last_review_at=None;self.last_offset=None;self.revision=0;self.last_target_part=None

    def prepare(self,event,world,motion,dimensions,now_game,*,locked_target_id,flight_time,
                flight_time_source_frame,projection_delay=.1,movement_in_progress=False,final_feedback=None,
                allow_nominal_final=False):
        context=(world.source_session,world.battle_serial)
        base={'input_sent':False,'weapon_release_authorized':False,'camera_command':None}
        if event.context!=context:return dict(base,state='event_context_mismatch')
        if not isfinite(now_game) or not 0<=now_game-world.game_clock<=1:return dict(base,state='waiting_for_fresh_world')
        if self.context!=context:
            self.context=context;self.last_issued_sequence=-1;self.last_review_at=None;self.last_offset=None;self.last_target_part=None
        if event.sequence<self.last_issued_sequence:return dict(base,state='hold_existing_aim')
        same_event=event.sequence==self.last_issued_sequence
        if same_event and (event.target_id,event.part)!=self.last_target_part:return dict(base,state='target_or_part_requires_new_event')
        if same_event and now_game<self.last_review_at+self.interval:
            return dict(base,state='hold_existing_aim',next_review_at=self.last_review_at+self.interval)
        if movement_in_progress:return dict(base,state='wait_for_current_camera_movement')
        until_fire=event.fire_at_game_clock-now_game
        if until_fire>self.window:return dict(base,state='prediction_only_until_preparation_window')
        if until_fire<projection_delay:return dict(base,state='fire_time_requires_new_decision')
        if motion is None or dimensions is None:return dict(base,state='waiting_for_motion_and_dimensions')
        if event.target_id!=motion.target_id or locked_target_id!=event.target_id:return dict(base,state='waiting_for_matching_target_lock')
        if not isinstance(flight_time,(int,float)) or isinstance(flight_time,bool) or not isfinite(flight_time) or flight_time<=0:
            return dict(base,state='waiting_for_flight_time')
        if event.reason=='final_shot_check' and final_feedback is None:return dict(base,state='waiting_for_final_motion_candidates')
        if final_feedback is not None:
            agreement=final_feedback.get('candidate_agreement') or {}
            nominal=final_feedback.get('estimated_final_motion') or {}
            nominal_allowed=(allow_nominal_final and nominal.get('state')=='nominal_estimate_selected' and
                nominal.get('all_candidate_agreement_claimed') is False and
                (nominal.get('context'),nominal.get('source_frame'),nominal.get('target_id'))==
                (world.source_session+'/'+str(world.battle_serial),world.sequence,event.target_id))
            agreed=bool(agreement) and agreement['maximum_spread_m']<=agreement['allowed_spread_m']
            if 'next_aim_position_km' not in final_feedback or not (agreed or nominal_allowed):
                return dict(base,state='waiting_for_final_candidate_agreement')
            if (final_feedback.get('source_frame')!=world.sequence or final_feedback.get('target_id')!=event.target_id or
                final_feedback.get('context')!=world.source_session+'/'+str(world.battle_serial)):
                return dict(base,state='final_candidate_identity_mismatch')
            if abs(final_feedback.get('aim_request_fire_at_game_clock',-1)-event.fire_at_game_clock)>1e-6:
                return dict(base,state='final_fire_schedule_mismatch')
            relative=final_feedback.get('desired_reticle_offset_ship_km');height=final_feedback.get('next_aim_height_native')
            expected_reference=f'coarse:{dimensions.parameter_id}:{event.part}'
            if (relative is None or len(relative)!=2 or height is None or
                not all(isfinite(v) for v in (*relative,height)) or final_feedback.get('height_reference_id')!=expected_reference):
                return dict(base,state='waiting_for_final_part_reference')
            if (motion.context[:2]!=context or motion.source_frame!=world.sequence or motion.heading_radians is None or
                not 0<=now_game-motion.observed_at<=1 or not isinstance(world.native_unit_km,(int,float)) or
                not isfinite(world.native_unit_km) or world.native_unit_km<=0):
                return dict(base,state='waiting_for_fresh_target_reference')
            # Final physics determines the relative lead at release. Reanchor
            # it at projection time, NOT at the end of the mouse trajectory:
            # native lock will already follow translation during that movement.
            reference_delay=now_game+projection_delay-motion.observed_at
            center=motion.at(reference_delay);unit=world.native_unit_km
            offset_native=(relative[0]/unit,height,relative[1]/unit)
            projected_offset=ship_offset_to_world(offset_native,motion.heading_at(reference_delay))
            world_relative=final_feedback['desired_reticle_offset_km']
            decision={'target_id':event.target_id,'source_frame':world.sequence,'issued_at_game_clock':now_game,
                'projection_reference_game_clock':now_game+projection_delay,'planned_fire_at_game_clock':event.fire_at_game_clock,
                'points':{event.part:(center[0]/unit+projected_offset[0],height,center[1]/unit+projected_offset[2])},
                'relative_offsets_native_world_axes':{event.part:(world_relative[0]/unit,height,world_relative[1]/unit)},
                'relative_offsets_native_ship_axes':{event.part:offset_native},
                'source':'final_nominal_motion_estimate' if nominal_allowed else 'final_propulsion_candidate_agreement',
                'candidate_agreement':agreement or None,'estimated_final_motion':nominal if nominal_allowed else None,
                'flight_time_game_seconds':flight_time,'weapon_release_authorized':False}
        else:
            decision=moving_points(world,motion,dimensions,now_game,projection_delay=projection_delay,
                flight_time=flight_time,locked_target_id=locked_target_id,flight_time_source_frame=flight_time_source_frame,
                planned_fire_at_game_clock=event.fire_at_game_clock)
        offset=tuple(v*world.native_unit_km for v in decision['relative_offsets_native_ship_axes'][event.part])
        self.last_review_at=now_game
        if same_event and self.last_offset is not None and hypot(*(offset[i]-self.last_offset[i] for i in range(3)))*1000<=self.minimum_change_m:
            return dict(base,state='relative_aim_change_inside_deadband',next_review_at=now_game+self.interval)
        self.revision=self.revision+1 if same_event else 0
        self.last_issued_sequence=event.sequence
        self.last_offset=offset;self.last_target_part=(event.target_id,event.part)
        return dict(base,state='single_placement_requested',camera_command={
            'context':context,'event_sequence':event.sequence,'target_id':event.target_id,'part':event.part,
            'aim_revision':self.revision,'refresh_interval_seconds':self.interval,
            'reason':event.reason,'source_frame':world.sequence,'decision':decision,
            'execution_policy':'single_placement_then_hold',
            'projected_error_reference':'current_reticle_center; do not add the full lead again',
            'automatic_per_frame_retargeting':False,'weapon_release_authorized':False})
