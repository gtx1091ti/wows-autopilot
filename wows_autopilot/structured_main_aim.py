"""Shared structural fire-control decisions; no clock polling or OS input.

Global orders supply target identity. A request-bound projection supplies camera
geometry. Continuous trajectories and shot insertion belong to the executor.
"""
from dataclasses import dataclass
from copy import deepcopy
from math import hypot,isfinite,isclose,pi
from .coarse_aim_points import world_offset_to_ship,region_anchors
from .projection_geometry import calibration_points, reconstruct_target, project_native_point, CameraCalibrationRejected
from .structured_target_motion import StructuredTargetMotion, MotionFitRejected, final_history_ready
from .structured_lead import relative_lead, place_relative_lead
from .fire_freshness import ShotFreshness
from .observation_expiry import ObservationExpired
from .impact_aim_policy import impact_pose,select_impact_region,candidate_groups,cruiser_he_region
from .fast_weapon_observation import FAST_STATE, WAIT_STATE, release_observation_matches


MIN_OBSERVED_AFTER_INPUT_S=.03  # one game frame after the last mouse input (feedback.md 33)

@dataclass(frozen=True)
class StructuredAimModel:
    dimensions: object
    max_speed_knots: float
    armor_selector: object = None
    coarse_dimensions_only: bool = False
    provenance: object = None
    motion_estimator_supported: bool = True

    def __post_init__(self):
        if type(self.coarse_dimensions_only) is not bool or type(self.motion_estimator_supported) is not bool:
            raise ValueError('explicit boolean model scope required')
        if self.coarse_dimensions_only and self.armor_selector is not None:
            raise ValueError('coarse dimensions cannot claim an armor selector')


class StructuredMainAim:
    def __init__(self, models, *, build='13699633', ammo_id=4171219760,max_engagement_range_km=None,visibility=None):
        if not models or any(key != model.dimensions.parameter_id for key, model in models.items()):
            raise ValueError('parameter-bound ship models required')
        self.models = dict(models)
        self.build, self.ammo_id = build, ammo_id
        self.ammo_type='AP'
        self.cruiser_he=False
        self.destroyer_he=False
        self.installed_battery=None
        self.he_fit='standard'
        self.battery_parameter=None
        self.ammunition_profiles={}
        self.visibility = visibility
        self.ui_tolerance = 4.
        if max_engagement_range_km is not None and (not isfinite(max_engagement_range_km) or max_engagement_range_km<=0):
            raise ValueError('positive engagement range required')
        self.max_engagement_range_km=max_engagement_range_km
        self.managed_observation=False
        self.observation_subject=None
        self.reset()

    def observe_ammunition(self,frame):
        """Change ballistics only on a matching, selected main shell observation."""
        if not self.ammunition_profiles:return False
        own=frame.get('own_ship') or {}
        if (own.get('parameter_binding') or {}).get('parameter_id')!=self.battery_parameter:return False
        if self.cruiser_he or self.destroyer_he:
            from .fleet_loadout import he_profile
            self.he_fit=he_profile(self.installed_battery,frame)
        fc=own.get('fire_control') or {}
        ammo_id=(fc.get('selected_ammo_ids') or {}).get('main')
        if type(ammo_id) is not int or ammo_id==self.ammo_id:return False
        profile=self.ammunition_profiles.get(ammo_id)
        detail=(fc.get('ammo_parameters') or {}).get('main') or {}
        if not profile or detail.get('id')!=ammo_id or detail.get('ammoType')!=profile[0]:
            return False
        self.ammo_id=ammo_id
        self.ammo_type,self.models,self.visibility=profile
        if self.model is not None:
            self.model=self.models.get(self.model.dimensions.parameter_id)
        self.selection=None
        self.selection_at=float('-inf')
        return True

    def select_observation(self,subject):
        """One active contact per firing cycle. No history survives a switch or a shot."""
        if self.managed_observation and subject==self.observation_subject:return
        self.managed_observation=True
        self.observation_subject=subject
        self.projection_tracks.clear()
        self.global_tracks.clear()
        self.context=self.model=self.track=None
        self.selection=None;self.selection_at=float('-inf')

    def reset(self):
        self.observation_binding = None
        self.projection_tracks = {}
        self.global_tracks = {}
        self.global_observation = None
        self.context = self.model = self.track = None
        self.selection = None
        self.selection_at = float('-inf')

    def _bind_observation(self, world, frame, now):
        if ((frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),frame.get('game_clock')) !=
                (world.source_session,world.battle_serial,world.sequence,world.game_clock)):
            self.reset()
            raise ValueError('structured aim world/frame mismatch')
        if now-world.game_clock>1:raise ObservationExpired('structured aim world expired')
        if not 0 <= now-world.game_clock <= 1:raise ValueError('invalid structured aim clock')
        if str(frame['game_version']).split(',')[-1] != self.build:
            self.reset()
            raise ValueError('structured aim model build changed')
        info=((frame.get('components') or {}).get('global') or {}).get('battleInfo') or []
        scenario=(info[0].get('data') or {}).get('scenario') if len(info)==1 else None
        binding=(world.source_session,world.battle_serial,self.build,
                 ((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id'),
                 world.own_id,world.map_name,scenario)
        if binding != self.observation_binding:
            self.reset()
            self.observation_binding=binding

    def observe_world(self, world, frame, now):
        """Observe every visible hostile independently of target, camera or lease.

        These 2 Hz histories seed preaim and can extend a separately registered
        projected track for this target. Their original
        clock is retained; no hidden contacts, camera geometry or final release
        authorization is produced here. The runtime calls this before leases.
        """
        self._bind_observation(world,frame,now)
        # The live director owns map tracks. Its 2 Hz observations are not
        # interchangeable with the high-rate selected-contact projections.
        if self.managed_observation:
            return dict(state='director_owns_map_tracks',observed_target_ids=[],
                        preaim_only=True,weapon_release_authorized=False,input_sent=False)
        if self.global_observation and world.sequence==self.global_observation['source_frame']:
            return deepcopy(self.global_observation)
        if self.global_observation and world.sequence<self.global_observation['source_frame']:
            raise ValueError('global motion frame regressed')
        result={'state':'global_motion_observed','source_frame':world.sequence,'observed_at':world.game_clock,
                'observed_target_ids':[],'preaim_only':True,'weapon_release_authorized':False,'input_sent':False}
        own=next((s for s in world.ships if s.own and s.alive),None)
        width,height=world.map_width_km,world.map_height_km
        unit=world.native_unit_km
        if (own is None or any(type(v) not in (int,float) or not isfinite(v) or v<=0 for v in (width,height,unit))):
            self.global_tracks.clear()
            result['state']='global_motion_metric_unavailable'
            self.global_observation=result
            return deepcopy(result)
        visible={s.get('uiId') for s in frame.get('visible_ships',[]) if s.get('alive') in (True,1)}
        observed=set()
        for target in world.ships:
            model=self.models.get(target.parameter_id)
            if (target.entity_id not in visible or target.own or not target.alive or target.team_id==own.team_id or
                    model is None or not model.motion_estimator_supported or
                    type(model.max_speed_knots) not in (int,float) or not 1<=model.max_speed_knots<=70 or
                    target.map_xy is None or target.heading_degrees is None):continue
            if not all(type(v) in (int,float) and isfinite(v) for v in (*target.map_xy,target.heading_degrees)):continue
            key=(target.parameter_id,width,height,unit)
            entry=self.global_tracks.get(target.entity_id)
            if (entry is None or entry['geometry'][0]!=key[0] or
                    any(not isclose(a,b,rel_tol=1e-6,abs_tol=1e-9) for a,b in zip(entry['geometry'][1:],key[1:]))):
                entry={'geometry':key,'track':StructuredTargetMotion(model.max_speed_knots)}
                self.global_tracks[target.entity_id]=entry
            measurement={'target_ui_id':target.entity_id,'observed_game_clock':world.game_clock,
                'position_native':[(target.map_xy[0]-.5)*width/unit,0.,(.5-target.map_xy[1])*height/unit]}
            entry['track'].update(measurement,target.heading_degrees*pi/180,
                context=(world.source_session,world.battle_serial),sequence=world.sequence,native_unit_km=unit)
            entry['last_seen_frame']=world.sequence
            observed.add(target.entity_id)
        # A disappeared/dead target is not propagated through unseen time.
        self.global_tracks={k:v for k,v in self.global_tracks.items() if k in observed}
        self.projection_tracks={k:v for k,v in self.projection_tracks.items()
            if v['track'].latest is None or world.game_clock-v['track'].latest['game_clock']<=10}
        if len(self.projection_tracks)>64:
            keep=sorted(self.projection_tracks,key=lambda k:self.projection_tracks[k]['track'].latest['game_clock']
                        if self.projection_tracks[k]['track'].latest else float('-inf'),reverse=True)[:64]
            self.projection_tracks={k:self.projection_tracks[k] for k in keep}
        result['observed_target_ids']=sorted(observed)
        self.global_observation=result
        return deepcopy(result)

    def _global_preaim_seed(self, target_id, measurement, heading, now):
        entry=self.global_tracks.get(target_id)
        if (entry is None or self.global_observation is None or
                entry['last_seen_frame']!=self.global_observation['source_frame']):return None
        track=entry['track'];stamp=track.latest['game_clock']
        if not 0<=now-stamp<=.75:return None
        try:state=track.estimate(stamp,allow_preaim=True)
        except ValueError:return None
        if state is None:return None
        unit=track.unit
        state.update(model_kind='global_map_preaim_seed',final_fire_eligible=False,
            position_km=(measurement['position_native'][0]*unit,measurement['position_native'][2]*unit),
            observed_at=measurement['observed_game_clock'],heading_radians=heading,
            kinematics_observed_at=stamp,kinematics_source_frame=track.latest['sequence'],
            kinematics_age_seconds=now-stamp,
            net_longitudinal_acceleration_km_s2=0.,
            acceleration_evidence={'state':'map_preaim_only','acceleration_supported':False},
            source='visible normalized minimap history for preaim; current center from calibrated projection',
            source_update_times_verified=False,weapon_release_authorized=False)
        return state

    def prepare(self, world, frame, target_id, reply, lock, flight_time, now, *,
                aim_part='auto', frozen_lead=None, allow_part_update=True,observe_only=False,
                fast_weapon_observation=None):
        self.observe_world(world,frame,now)
        context = (world.source_session, world.battle_serial, target_id)
        if self.managed_observation and context!=self.observation_subject:
            return dict(state='observation_inactive',target_id=target_id,projection_decision=None,
                        input_sent=False,weapon_release_authorized=False)
        if context != self.context:
            self.context = context
            self.model=self.track=None
            self.selection,self.selection_at=None,float('-inf')
        result = {'state': 'waiting_for_target', 'target_id': target_id,
                  'context': context[:2], 'source_frame': world.sequence,
                  'motion': None, 'input_sent': False, 'weapon_release_authorized': False,
                  'engine': 'structured_main_aim', 'projection_decision': None}
        if (frame.get('session'), frame.get('battle_serial'), frame.get('sequence')) != (
                world.source_session, world.battle_serial, world.sequence):
            self.reset()
            raise ValueError('structured aim world/frame mismatch')
        if now-world.game_clock>1:raise ObservationExpired('structured aim world expired')
        if not 0 <= now-world.game_clock <= 1:raise ValueError('invalid structured aim clock')
        if str(frame['game_version']).split(',')[-1] != self.build:
            raise ValueError('structured aim model build changed')
        if self.visibility is not None:
            self.visibility.bind(world)
        own = next((s for s in world.ships if s.own and s.alive), None)
        target = next((s for s in world.ships if s.entity_id == target_id and s.alive
                       and own and not s.own and s.team_id != own.team_id), None)
        if target is None:
            self.model=self.track=None
            return result
        model = self.models.get(target.parameter_id)
        if model is None:
            self.model=self.track=None
            return dict(result, state='target_model_unavailable')
        result.update(target_model_scope='coarse_dimensions_only' if model.coarse_dimensions_only else 'detailed_model',
                      target_model_provenance=deepcopy(model.provenance),
                      armor_geometry_available=model.armor_selector is not None)
        if (not model.motion_estimator_supported or not isinstance(model.max_speed_knots,(int,float)) or
                not isfinite(model.max_speed_knots) or not 1<=model.max_speed_knots<=70):
            # Keep the surface dimensions available to acquisition/global
            # planning, but do not clamp a special-event ship into a calibrated
            # motion envelope or let tracker construction abort the controller.
            self.model,self.track=model,None
            return dict(result,state='target_motion_model_unsupported',
                        reason='declared_speed_bound_outside_structured_motion_scope',
                        declared_speed_bound_knots=model.max_speed_knots,
                        supported_speed_bound_knots=[1,70],degraded_target_only=True)
        if model is not self.model:
            key=(target_id,target.parameter_id)
            entry=self.projection_tracks.get(key)
            if entry is None or entry['model'] is not model:
                entry={'model':model,'track':StructuredTargetMotion(model.max_speed_knots,sample_period=.12,
                    high_rate=True,rolling_only=self.managed_observation)}
                self.projection_tracks[key]=entry
            self.model,self.track=model,entry['track']
            self.selection, self.selection_at = None, float('-inf')
        fast_required=fast_weapon_observation is not None and not observe_only
        weapon_observation=None
        if fast_required and fast_weapon_observation.get('state')==FAST_STATE:
            candidate=fast_weapon_observation.get('release_observation')
            if reply is not None and release_observation_matches(candidate,world,frame,target_id,now,
                                                                  reply=reply,ammo_id=self.ammo_id):
                weapon_observation=deepcopy(candidate)
                lock=fast_weapon_observation['lock']
                flight_time=weapon_observation['flight_time_s']
        matching_lock=(lock is not None and lock.semantics_verified and lock.target_id == target_id and
                lock.source_frame == world.sequence and lock.context == world.source_session+'/'+str(world.battle_serial))
        if not observe_only and not matching_lock and not fast_required:
            return dict(result, state='waiting_for_matching_lock')
        if not fast_required and frame['own_ship']['fire_control']['selected_ammo_ids'].get('main') != self.ammo_id:
            raise ValueError('structured aim ammunition changed')
        if world.native_unit_km is None or target.metric_xz_km is None or target.distance_km is None:
            return dict(result, state='waiting_for_metric_scale')
        if self.max_engagement_range_km is not None and target.distance_km>self.max_engagement_range_km:
            return dict(result,state='waiting_for_engagement_range')
        unit = world.native_unit_km
        center = (target.metric_xz_km[0]/unit, 0., target.metric_xz_km[1]/unit)
        span = min(20., max(2., target.distance_km/unit/10))
        result['projection_decision'] = {'target_id': target_id, 'source_frame': world.sequence,
            'points': calibration_points(center, span), 'include_target_reference': True,
            'issued_at_game_clock': now}
        fast_wait=fast_required and (weapon_observation is None or not matching_lock)
        if fast_required and not fast_wait:
            result['weapon_observation']=weapon_observation
        if reply is None:
            return dict(result, state=WAIT_STATE if fast_required else 'waiting_for_new_projection',
                        waiting_reasons=['fast_weapon_reply_missing'] if fast_required else [])
        if (tuple(reply.get('context', ())) != context or
                reply['decision']['target_id'] != target_id):
            raise ValueError('projection reply belongs to another battle or target')
        # Acquisition shares the same calibrated observations with fire control.
        try:
            measurement = reconstruct_target(reply['projection'],allow_wide=observe_only)
        except CameraCalibrationRejected as error:
            if observe_only:return dict(result,state='acquisition_motion_unavailable',reason=str(error))
            return dict(result,state=WAIT_STATE if fast_required else 'waiting_for_new_projection',
                        waiting_reasons=['geometry_unavailable: '+str(error)])
        except ValueError as error:
            if fast_wait:
                return dict(result,state=WAIT_STATE,
                            waiting_reasons=(fast_weapon_observation.get('reasons') or [])+['geometry_unavailable: '+str(error)])
            if not observe_only:raise
            return dict(result,state='acquisition_motion_unavailable',reason=str(error))
        if measurement['target_ui_id'] != target_id:
            raise ValueError('projection reference target changed')
        ref = reply['projection']['target_reference']
        self.track.update(measurement, ref['map_position']['yaw'], context=context[:2],
                          sequence=reply['projection_tick'], native_unit_km=unit)
        try:
            state = self.track.estimate(now,allow_preaim=True)
        except MotionFitRejected as error:
            reason = 'motion_fit_rejected: ' + str(error)
            if observe_only:
                return dict(result,state='acquisition_motion_unavailable',reason=reason)
            return dict(result,state=WAIT_STATE if fast_required else 'warming_motion_history',
                        waiting_reasons=[reason])
        if (not observe_only and not fast_wait and matching_lock
                and not (state or {}).get('final_fire_eligible')):
            brief=self.track.brief_projection_fit(now,flight_time)
            if brief is not None:state=brief
        map_entry=self.global_tracks.get(target_id)
        if not observe_only and map_entry and map_entry['last_seen_frame']==world.sequence and not (state or {}).get('final_fire_eligible'):
            combined=self.track.with_map_history(map_entry['track'],now,flight_time,state)
            if combined is not None:state=combined
        if state is None or state.get('model_kind')=='short_window_constant_velocity':
            seed=self._global_preaim_seed(target_id,measurement,ref['map_position']['yaw'],now)
            if seed is not None:state=seed
        result.update(measurement=measurement, motion=state, native_unit_km=unit,
                      target_parameter_id=target.parameter_id,target_kind=target.kind,
                      firing_origin_km=tuple(ref['own_position_native'][a]*unit for a in ('x','z')),
                      aim_selection_mode='auto' if aim_part=='auto' else 'explicit')
        if observe_only:
            return dict(result,state='acquisition_motion_ready' if state else 'warming_motion_history')
        if fast_wait:
            # Geometry/target motion belongs to its own observation domain.
            # An unavailable gun/lock/hoop sample must not erase valid motion,
            # but it cannot borrow old weapon data to produce a fire solution.
            return dict(result,state=WAIT_STATE,
                        waiting_reasons=fast_weapon_observation.get('reasons') or ['fast_weapon_binding_unavailable'])
        if state is None:
            return dict(result, state='warming_motion_history')
        if flight_time is None:
            return dict(result, state='waiting_for_flight_time')
        result['flight_time_game_s'] = flight_time
        if frozen_lead is not None:
            if (tuple(frozen_lead['context']) != context[:2] or frozen_lead['target_id'] != target_id):
                raise ValueError('frozen lead belongs to another battle or target')
            lead = frozen_lead
        else:
            if aim_part == 'auto':
                if allow_part_update and now-self.selection_at >= .8:
                    pose=self._impact_pose(result,flight_time,final=False)
                    self.selection=self._region(target.kind,pose,self.selection['selected_part'] if self.selection else None)
                    self.selection_at = now
                if self.selection is None or self.selection['selected_part'] is None:
                    return dict(result, state='waiting_for_armor_reference')
                aim_part = self.selection['selected_part']
            lead = self.make_lead(result, flight_time, aim_part=aim_part)
        result.update(armor_selection=lead.get('impact_selection',self.selection), armor_selection_at=self.selection_at)
        return self.project_solution(result, lead, now)

    def _he_region(self,kind,pose):
        if self.ammo_type!='HE':return None
        if self.destroyer_he:
            from .destroyer_he import region
            return region(kind,pose,self.model.dimensions,ammo_id=self.ammo_id,build=self.build,
                          fit=self.he_fit,battery_parameter=self.battery_parameter)
        elif self.cruiser_he:
            region=cruiser_he_region
        else:
            return None
        return region(kind,pose,self.model.dimensions,ammo_id=self.ammo_id,build=self.build,fit=self.he_fit)

    def _region(self,kind,pose,previous):
        selected=self._he_region(kind,pose)
        if selected is not None:return selected
        return select_impact_region(kind,pose,self.model.armor_selector,previous_part=previous,
            coarse_dimensions_only=self.model.coarse_dimensions_only,ammo_type=self.ammo_type)

    def _impact_pose(self,preparation,flight_time,*,final):
        pose=impact_pose(preparation['motion'],preparation['firing_origin_km'],flight_time,final=final)
        if preparation['target_kind']=='Battleship' and self.model.coarse_dimensions_only:
            half=region_anchors(self.model.dimensions)['forward_waterline_belt'][2]
            pose['half_anchor_km']=half*preparation['native_unit_km']/15
        return pose

    def make_lead(self, preparation, flight_time, *, final=False, aim_part='upper_belt',reselect=False):
        self._require_current_target(preparation)
        state=preparation['motion']
        if final and not final_history_ready(state,flight_time):
            return None
        selection=None
        automatic=preparation.get('aim_selection_mode')=='auto'
        he=automatic and self.ammo_type=='HE' and (self.destroyer_he or
            self.cruiser_he and preparation.get('target_kind')!='Destroyer')
        if (reselect or he) and automatic:
            pose=self._impact_pose(preparation,flight_time,final=final)
            selection=self._region(preparation['target_kind'],pose,aim_part)
            aim_part=selection['selected_part']
            if aim_part is None:return None
            if reselect:
                self.selection=selection
                self.selection_at=preparation['motion']['observed_at']
        lead=relative_lead(preparation['motion'], self.model.dimensions, flight_time,
                             native_unit_km=preparation['native_unit_km'], final=final, aim_part=aim_part,
                             anchor_m=(selection or {}).get('anchor_m'))
        lead.update(motion_model_kind=state['model_kind'],motion_final_fire_eligible=state['final_fire_eligible'])
        if preparation.get('aim_selection_mode')=='auto':
            lead.update(aim_selection_mode='auto',impact_selection=selection or self.selection)
            pose=(lead['impact_selection'] or {}).get('impact_pose') or {}
            if (not self.destroyer_he and self.model.coarse_dimensions_only and preparation.get('target_kind')=='Battleship'
                    and aim_part=='superstructure' and 40<pose.get('aspect_degrees',0)<=45):
                # Keep the superstructure reference above deck at the aspect
                # boundary. Preserve the original height when end-on.
                fraction=(pose['aspect_degrees']-40.)/5.
                height=lead['aim_height_m']
                lower=self.model.dimensions.deck_height+1.
                adjusted=height-fraction*max(0.,height-lower)
                x,_,z=lead['offset_native_world']
                lead.update(aim_height_m=adjusted,offset_native_world=(x,adjusted/15,z),
                            original_height_m=height)
        return lead

    def _require_current_target(self, preparation):
        if (self.model is None or tuple(preparation['context']) != self.context[:2] or
                preparation['target_id'] != self.context[2] or
                preparation['target_parameter_id'] != self.model.dimensions.parameter_id):
            raise ValueError('preparation target/model context changed')

    def project_solution(self, preparation, lead, now):
        self._require_current_target(preparation)
        if tuple(lead['context']) != self.context[:2] or lead['target_id'] != self.context[2]:
            raise ValueError('lead target context changed')
        measurement = preparation['measurement']
        point = place_relative_lead(measurement, lead, now)
        pixel = project_native_point(measurement, point, now)
        return dict(preparation, state='structured_aim_ready', lead=lead,
                    armor_selection=lead.get('impact_selection',preparation.get('armor_selection')),
                    position_native=point, screen_ui_pixels=pixel,
                    error_ui_pixels=[pixel[i]-measurement['principal_ui_pixels'][i] for i in (0, 1)])

    def check_release(self, preparation, world, frame, flight_time, now, *,
                      trajectory_complete, settled_seconds, final_started_at, ready_gun_ids):
        self._require_current_target(preparation)
        if (tuple(preparation['context']) != (world.source_session, world.battle_serial) or
                preparation['source_frame'] != world.sequence or
                (frame['session'], frame['battle_serial'], frame['sequence']) !=
                (world.source_session, world.battle_serial, world.sequence)):
            raise ValueError('release observation frame changed')
        lead, measurement = preparation['lead'], preparation['measurement']
        weapon=preparation.get('weapon_observation')
        if weapon is not None and (not release_observation_matches(weapon,world,frame,preparation['target_id'],now,ammo_id=self.ammo_id) or
                                   abs(flight_time-weapon['flight_time_s'])>1e-9):
            return {'conditions':{'fast_weapon_binding':False},'hoop_ray_error_ui_pixels':None,
                    'aim_error_ui_pixels':hypot(*preparation['error_ui_pixels']),
                    'motion_offset_change_game_m':None,'weapon_release_authorized':False}
        fresh = self.make_lead(preparation, flight_time, final=True, aim_part=lead['aim_part'])
        if fresh is None:
            return {'conditions':{'final_motion_history':False},'hoop_ray_error_ui_pixels':None,
                    'aim_error_ui_pixels':hypot(*preparation['error_ui_pixels']),
                    'motion_offset_change_game_m':None,'weapon_release_authorized':False}
        drift = hypot(*(fresh['offset_native_world'][i]-lead['offset_native_world'][i]
                        for i in (0, 2)))*world.native_unit_km*1000
        view = weapon['hoop'] if weapon is not None else frame['own_ship']['fire_control']['hoop']
        hoop = view['hitPos']
        hoop_xy = project_native_point(measurement, [hoop[a] for a in ('x', 'y', 'z')], now)
        ray_error = hypot(*(hoop_xy[i]-preparation['screen_ui_pixels'][i] for i in (0, 1)))
        error = hypot(*preparation['error_ui_pixels'])
        conditions = {'final_motion_history':True,'final_plan': lead['final'] is True,
            'complete_trajectory': trajectory_complete, 'aim_error': error <= self.ui_tolerance, 'hoop_ray': ray_error <= self.ui_tolerance,
            'fresh_weapon_frame': 0 <= now-(weapon['observed_at'] if weapon is not None else world.game_clock) <= .15,
            # feedback.md 33: fire the first frame the crosshair reaches the latest final point. The observation
            # only has to be read after the last mouse input (one game frame), not after a fixed settle wait.
            'settled_inputs': settled_seconds >= MIN_OBSERVED_AFTER_INPUT_S,
            'fresh_flight_time': abs(flight_time-lead['flight_time_s']) <= .15,
            'motion_consistent': drift <= 10, 'ready_main_turret': bool(ready_gun_ids),
            'final_observed': now >= final_started_at}
        visibility = None
        if self.visibility is not None:
            # Check the final projected game point, never the water behind it.
            unit = world.native_unit_km
            eye = view.get('gunPos') or {}
            origin = preparation['firing_origin_km']
            has_eye = all(type(eye.get(axis)) in (float,int) and isfinite(eye[axis]) for axis in ('x','z'))
            if has_eye:
                origin = (eye['x']*unit,eye['z']*unit)
            endpoint = tuple(preparation['position_native'][i]*unit for i in (0,2))
            if hasattr(self.visibility,'review_solution'):
                visibility = self.visibility.review_solution(world,origin,endpoint,view,preparation['position_native'])
                if has_eye and all(conditions.values()) and hasattr(self.visibility,'review_mounts'):
                    visibility = self.visibility.review_mounts(world,origin,endpoint,ready_gun_ids,
                                                               self.battery_parameter,self.ammo_id,visibility)
            else:
                visibility = self.visibility.review(world,origin,endpoint)
            # Compact display provenance. A later camera sample can belong to
            # another target or another frame even while this is the latest check.
            if visibility.get('source')=='shell_arc_terrain_boxes':
                visibility=dict(visibility,source_frame=world.sequence,target=str(preparation['target_id']),
                    origin_game_km=list(origin),endpoint_game_km=list(endpoint),
                    view_seconds=flight_time)
            # An unbound map leaves the strategy's explicitly degraded check in force.
            if visibility['clear'] is not None:
                conditions['game_curve_clear'] = visibility['clear']
        if lead.get('aim_selection_mode')=='auto':
            pose=self._impact_pose(preparation,flight_time,final=True)
            region=self._he_region(preparation['target_kind'],pose)
            groups=region['candidate_groups'] if region else candidate_groups(preparation['target_kind'],pose,self.ammo_type)
            allowed={p for group in groups for p in group}
            conditions['impact_region_consistent']=lead['aim_part'] in allowed
        if self.max_engagement_range_km is not None:
            target=next(s for s in world.ships if s.entity_id==preparation['target_id'])
            pose=impact_pose(preparation['motion'],preparation['firing_origin_km'],flight_time,final=True)
            conditions['within_engagement_range']=(target.distance_km is not None and
                target.distance_km<=self.max_engagement_range_km and pose['range_km']<=self.max_engagement_range_km)
        return {'conditions': conditions, 'hoop_ray_error_ui_pixels': ray_error,
                'game_visibility':visibility,
                'aim_error_ui_pixels': error, 'motion_offset_change_game_m': drift,
                'weapon_observation_domain':'own_weapon_fast' if weapon is not None else 'full_frame',
                'weapon_observed_at':weapon['observed_at'] if weapon is not None else world.game_clock,
                'weapon_release_authorized': False}

    @staticmethod
    def freshness(preparation, world, anchor_game, anchor_monotonic):
        weapon=preparation.get('weapon_observation')
        return ShotFreshness(anchor_game, anchor_monotonic, weapon['observed_at'] if weapon is not None else world.game_clock,
                             preparation['measurement']['read_started_game_clock'],
                             preparation['motion']['observed_at'], preparation['lead']['observed_at'])
