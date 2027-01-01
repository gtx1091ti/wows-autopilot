"""Compose global weapon allocation and aim preparation, without game inputs."""
from dataclasses import asdict
from .main_fire_control import MainFireControl,motion_prediction
from .weapon_orders import plan_weapon_orders,choose_view_task,NO_MAIN_OVERRIDE
from .world_state import number
from .weapon_ui import decode_main_ui
from .target_motion import TargetMotionEstimator
from .shot_aim_event import ShotAimDispatcher
from .world_state import component_rows
from .aim_feedback import extract_query


class WeaponCoordinator:
    def __init__(self,feedback_config,ui_schema=None,main_lock_decoder=None,ranging_semantics=None,*,structured_main=None,
                 require_fast_weapon=False,exclusive_main_view=False):
        self.main=MainFireControl(feedback_config,ranging_semantics)
        self.ui_schema=ui_schema
        self.main_lock_decoder=main_lock_decoder
        self.structured_main=structured_main;self.ranging_semantics=ranging_semantics
        self.require_fast_weapon=require_fast_weapon
        self.exclusive_main_view=exclusive_main_view
        self.motion=None if structured_main is not None else TargetMotionEstimator(stable_constant_velocity=True,scoring_horizon=6)
        self.motion_identity=None;self.motion_estimates={}
        self.shot_aim=ShotAimDispatcher()

    def choose_view(self,orders,targets,now):
        eligible=[o for o in orders if o.weapon=='main'] if self.exclusive_main_view else orders
        return choose_view_task(eligible,targets,now)

    def prepare(self,world,frame,targets,opportunities,*,main_lock=None,
                main_prediction=None,secondary_range=12.5,now_game=None,
                main_aim_event=None,main_ship_dimensions=None,main_camera_moving=False,
                main_final_predictions=None,final_prediction_spread_m=None,
                main_projection_reply=None,structured_aim_part='auto',structured_final_lead=None,
                main_target_override=NO_MAIN_OVERRIDE,fast_weapon_observation=None,strategic_mark_target=None,mark_limit_km=None,unified_priority=False,secondary_contacts=None):
        """Opportunity estimates belong to global tactics, not camera state.

        Supplied target assessments cannot resurrect a currently unseen, dead
        or friendly ship. Unknown fire prerequisites stay unknown in the orders.
        This is a decision-core composition; it does not send keyboard/mouse IO.
        An explicit main target (including None for hold) belongs to the global
        decision owner; independent secondary allocation remains unchanged.
        """
        context=world.source_session+'/'+str(world.battle_serial)
        if (frame.get('session')!=world.source_session or frame.get('battle_serial')!=world.battle_serial or
            frame.get('sequence')!=world.sequence or frame.get('game_clock')!=world.game_clock):
            self.main.feedback.reset();self.main.intent_key=None
            raise ValueError('world/frame identity mismatch')
        now=world.game_clock if now_game is None else now_game
        if not number(now) or not 0<=now-world.game_clock<=self.main.feedback.config.max_age_s:
            self.main.feedback.reset();self.main.intent_key=None
            raise ValueError('stale or invalid game clock')
        own=next((s for s in world.ships if s.own and s.alive),None)
        eligible={s.entity_id for s in world.ships if own is not None and s.alive and s.team_id!=own.team_id}
        current_targets=tuple(t for t in targets if t.id in eligible)
        identity=(world.source_session,world.battle_serial,world.sequence)
        if self.structured_main is None and identity!=self.motion_identity:
            self.motion_estimates=self.motion.update(world);self.motion_identity=identity
        priority=[s.entity_id for s in world.ships if s.entity_id in eligible and s.secondary_priority is True]
        secondary_lock=priority[0] if len(priority)==1 else None
        orders=plan_weapon_orders(current_targets,opportunities,context,world.sequence,now,
                                  locked_secondary=secondary_lock,secondary_range=secondary_range,
                                  secondary_contacts=None if secondary_contacts is None else tuple(t for t in secondary_contacts if t.id in eligible),
                                  main_target_override=main_target_override,strategic_mark_target=strategic_mark_target,mark_limit_km=mark_limit_km,unified_priority=unified_priority)
        main_order=next(o for o in orders if o.weapon=='main')
        if main_lock is None and self.main_lock_decoder is not None:
            main_lock=self.main_lock_decoder.observe(frame)
        if self.structured_main is not None:
            if any(v is not None for v in (main_prediction,main_final_predictions,main_aim_event)):
                raise ValueError('legacy predictions/events cannot override structured aim')
            if self.require_fast_weapon and fast_weapon_observation is None:
                from .fast_weapon_observation import waiting
                fast_weapon_observation=waiting('fast_weapon_observation_required')
            return self._prepare_structured(world,frame,current_targets,orders,main_order,main_lock,now,
                main_projection_reply,structured_aim_part,structured_final_lead,main_camera_moving,fast_weapon_observation)
        estimate=self.motion_estimates.get(main_order.target_id)
        if main_prediction is None:main_prediction=motion_prediction(world,main_order.target_id,estimate)
        if main_final_predictions is not None:
            preparation=self.main.prepare_candidates(world,frame,main_order,main_final_predictions,
                max_spread_m=final_prediction_spread_m,lock=main_lock,now_game=now,
                planned_fire_at=main_aim_event.fire_at_game_clock if main_aim_event else None)
        else:
            preparation=self.main.prepare(world,frame,main_order,lock=main_lock,prediction=main_prediction,now_game=now)
        # Geometric convergence must not promote the planner's solution-valid
        # flag: target part, dispersion, readiness and obstruction are separate.
        view=self.choose_view(orders,current_targets,now)
        aim_request=None
        if view and view['weapon']=='main' and preparation.get('request_kind')=='world_aim_point':
            aim_request={'target_id':main_order.target_id,'context':context,'source_frame':world.sequence,
                         'expires_at':main_order.expires_at,'coordinate_frame':preparation['coordinate_frame'],
                         'position_km':preparation['next_aim_position_km']}
            if preparation.get('next_aim_height_native') is not None:
                aim_request.update(height_native=preparation['next_aim_height_native'],height_coordinate_frame='native_world_y',
                                   height_reference_id=preparation['height_reference_id'])
        reservation=None
        if (view and view['weapon']=='main' and main_lock is not None and main_lock.semantics_verified and
            main_lock.context==context and main_lock.source_frame==world.sequence and
            main_lock.target_id==main_order.target_id==view['target_id']):
            reservation={'purpose':'main_aim','context':context,'source_frame':world.sequence,
                         'target_id':main_order.target_id,'issued_at':now,'expires_at':main_order.expires_at}
        result={'orders':[asdict(o) for o in orders],'view_task':view,'main_preparation':preparation,
                'world_aim_request':aim_request,'camera_reservation':reservation,
                'world_aim_request_is_prediction_only':True,
                'shot_aim_dispatch':{'state':'waiting_for_explicit_shot_event','camera_command':None,'input_sent':False,'weapon_release_authorized':False},
                'target_motion_estimate':dict(asdict(estimate),coordinated_turn_radius_km=estimate.coordinated_turn_radius_km,
                    radius_is_derived_hypothesis=True) if estimate is not None else None,
                'input_sent':False,'weapon_release_authorized':False}
        if main_aim_event is not None:
            if main_aim_event.target_id!=main_order.target_id:
                result['shot_aim_dispatch']['state']='event_global_order_mismatch'
            else:
                aims=component_rows(frame,'aimAssist')
                flight=aims[0].get('collisionTime') if len(aims)==1 else None
                result['shot_aim_dispatch']=self.shot_aim.prepare(main_aim_event,world,estimate,main_ship_dimensions,now,
                    locked_target_id=reservation['target_id'] if reservation else None,
                    flight_time=flight,flight_time_source_frame=world.sequence,movement_in_progress=main_camera_moving,
                    final_feedback=preparation if main_final_predictions is not None else None)
        if self.ui_schema is not None:
            # Observation only. Do not turn UI-ready state into a complete
            # solution, or promote the unverified target-bit inference.
            result['observed_main_ui']=decode_main_ui(frame,self.ui_schema)
        return result

    def _prepare_structured(self,world,frame,targets,orders,order,lock,now,reply,part,lead,camera_moving,fast_weapon_observation=None):
        flight=None
        if fast_weapon_observation is not None:
            if fast_weapon_observation.get('state')=='decoded_fast_weapon_observation':
                lock=fast_weapon_observation['lock']
                flight=fast_weapon_observation['flight_time_s']
        elif lock is not None and lock.target_id==order.target_id:
            query=extract_query(frame,order.target_id,lock.target_id,ranging_semantics=self.ranging_semantics)
            if query['query'] is not None:flight=query['query'].flight_time_game_s
        preparation=self.structured_main.prepare(world,frame,order.target_id,reply,lock,flight,now,
            aim_part=part,frozen_lead=lead,allow_part_update=not camera_moving,
            fast_weapon_observation=fast_weapon_observation)
        view=self.choose_view(orders,targets,now);reservation=request=None
        if (view and view['weapon']=='main' and lock is not None and lock.semantics_verified and
            lock.context==world.source_session+'/'+str(world.battle_serial) and
            lock.source_frame==world.sequence and lock.target_id==order.target_id):
            reservation={'purpose':'main_aim','context':order.context,'source_frame':world.sequence,
                'target_id':order.target_id,'issued_at':now,'expires_at':order.expires_at}
            if preparation['state']=='structured_aim_ready':
                point=preparation['position_native']
                request={'target_id':order.target_id,'context':order.context,'source_frame':world.sequence,
                    'expires_at':min(order.expires_at,preparation['measurement']['observed_game_clock']+.15),
                    'coordinate_frame':'native_world_km_xz',
                    'position_km':(point[0]*world.native_unit_km,point[2]*world.native_unit_km),
                    'height_native':point[1],'height_coordinate_frame':'native_world_y',
                    'height_reference_id':preparation['lead']['aim_part'],
                    'error_ui_pixels':preparation['error_ui_pixels']}
        return {'orders':[asdict(o) for o in orders],'view_task':view,'main_preparation':preparation,
            'world_aim_request':request,'camera_reservation':reservation,
            'projection_decision':preparation['projection_decision'],
            'world_aim_request_is_prediction_only':True,'target_motion_estimate':preparation['motion'],
            'shot_aim_dispatch':{'state':'structured_decision_requires_continuous_executor',
                'camera_command':None,'input_sent':False,'weapon_release_authorized':False},
            'observed_main_ui':fast_weapon_observation['ui'] if fast_weapon_observation is not None and
                fast_weapon_observation.get('state')=='decoded_fast_weapon_observation' else
                (decode_main_ui(frame,self.ui_schema) if self.ui_schema else None),
            'input_sent':False,'weapon_release_authorized':False}
