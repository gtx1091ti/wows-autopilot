"""Structured battle decisions and one-input-per-frame arbitration.

No OS imports or implicit execution. The training runner supplies a verified
input backend. Main observation and continuous input ticks have separate entry
points so the host can run them independently of tactical preparation.

Camera state and screen projection are weapon-execution inputs only. Navigation,
threat assessment and target identity must not depend on the current camera view.
"""
from dataclasses import replace,asdict
from collections import deque
from math import hypot
from .world_state import WorldBuilder,component_rows
from .weapon_ui import weapon_subject
from .control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner
from .motion_observer import MotionObserver
from .control_feedback import ControlFeedback, available_controls, navigation_interval, next_axis, ParallelHelmFeedback, helm_axis
from .observation_expiry import ObservationExpired
from .tactics import TacticalEvaluator,select_engagement_target
from .battle_support import BattleSupport
from .fire_control_view import FireControlView
from .torpedo_tracking import TorpedoTracker
from .contact_memory import ContactMemory
from .weapon_preparation_inputs import observed_preparation_inputs
from .weapon_orders import Target,Opportunity,plan_weapon_orders,choose_view_task,NO_MAIN_OVERRIDE
from .weapon_ui import decode_main_ui
from .execution_arbitration import choose_input
from .ammunition_feedback import AmmunitionFeedback
from .training_execution import TrainingExecutionGate, NavigationHandoff, NavigationCheckExpired
from .windows_input import InputPreconditionRejected,InputFocusUnavailable
from .consumable_observation import decode_consumable_observation, CONSUMABLE_BINDINGS
from .combat_instruction import INSTRUCTION, clear_secondary_target
from .navigation_validation import maneuver_only_hold,validate_navigation
from .shore_escape import ShoreEscape
from .platform_fallback import authorize_ranked_terrain_choice
from .main_reload_observation import decode_main_reload
from .static_map_dimensions import load_default_static_maps
from .own_weapon_ranges import decode_own_weapon_ranges
from .ship_identity import profile_matches

def sent_rudder_forecast(model,validation,expected,sent_game):
    return sent_helm_forecast(model,validation,[('rudder',expected,sent_game)],sent_game)


def sent_helm_forecast(model,validation,steps,anchor):
    clock=validation['validation_game_clock']
    applied=Controls(**validation['observed_controls'])
    if not steps or len({axis for axis,_,_ in steps})!=len(steps) or not 0<=anchor-clock<=1:return None
    state=MotionState(**validation['actuation_motion_estimate'])
    if state.obstructed:return None
    for axis,value,stamp in sorted(steps,key=lambda item:item[2])+[(None,None,anchor)]:
        if not clock<=stamp<=anchor:return None
        while stamp-clock>1e-9:
            dt=min(.1,stamp-clock);state=model.advance(state,applied,dt);clock+=dt
        clock=stamp
        if axis is not None:
            bounds={'telegraph':(-1,4),'rudder':(-2,2)}
            if axis not in bounds or type(value) is not int or not bounds[axis][0]<=value<=bounds[axis][1] or abs(value-getattr(applied,axis))!=1:return None
            applied=replace(applied,**{axis:value})
    # Keep enough state in the compact receipt to re-run another control
    # programme from the same instant after the VM discards full telemetry.
    anchor_state=asdict(state)
    points=[]
    for i in range(21):
        points.append(dict(seconds=i*.25,x=state.x,north=state.north,heading=state.heading_deg,
                           speed_knots=state.speed_knots,rudder_fraction=state.rudder_fraction,yaw_rate_deg_s=state.yaw_rate_deg_s))
        if i<20:state=model.advance(state,applied,.25)
    identity=getattr(model,'identity',None) or {}
    return dict(source_frame=validation['source_sequence'],sent_game_clock=anchor,controls=asdict(applied),points=points,
                anchor_state=anchor_state,position_source=validation.get('position_source'),
                motion_identity={k:identity.get(k) for k in ('ship_parameter_id','build','candidate_sha256','profile_sha256')})


def describe_loadout(loadout, profile):
    """Compare the current ship with its bound equipment or a legacy reference."""
    observed = loadout if isinstance(loadout, dict) else {}
    equipment = profile.get('resolved_equipment', [])
    reference = {
        'modernizations': [v['source'] for v in equipment if v['kind'] == 'modernization'],
        'signals': [v['id'] for v in equipment if v['kind'] == 'signal'],
        'commander_skills': profile.get('learned_skills', []),
    }
    result = {'motion_source': profile.get('source','reference_profile')}
    for name, expected in reference.items():
        rows = observed.get(name)
        if not isinstance(rows, list):
            result[name] = 'unknown'
            continue
        try:
            if name == 'commander_skills':
                values = [skill['name'] for row in rows for skill in row if skill['isLearned']]
            else:
                field = 'id' if name == 'signals' else 'iconPath'
                values = [item[field] for item in rows if item is not None]
            result[name] = 'same' if sorted(values) == sorted(expected) else 'different'
        except (KeyError, TypeError):
            result[name] = 'unknown'
    return result


class CombatLoop:
    def __init__(self,profile,arena,catalog,binding,blocked,verify_loadout=True,weapon_coordinator=None,main_executor=None,focus_selector=None,decision_provider=None,ammunition_feedback=None,training_gate=None,navigation_validator=None,allowed_auxiliary_kinds=None,use_live_weapon_ranges=False,navigation_map_validator=None,motion_model=None,require_motion_model=False,independent_controls=False):
        if require_motion_model and motion_model is None:
            raise ValueError('shared motion model required for director execution')
        self.profile=profile;self.arena=arena;self.binding=binding;self.blocked=blocked
        declared_arena=dict(arena,source=arena.get('source','caller_supplied_arena_dimensions'))
        self.verify_loadout=verify_loadout;self.builder=WorldBuilder(map_dimensions=declared_arena,
            static_maps=load_default_static_maps());self.context=None
        self.loadout_status = None
        self.observed_ship_parameter = None
        self.dynamics=motion_model
        self.fleet_models=getattr(decision_provider,'fleet_models',None)
        self.params=motion_model.parameters if motion_model is not None else MotionParameters(**profile['parameters'])
        self.motion=MotionObserver(self.params,arena['width_km'],arena['height_km'],allow_moving_start=use_live_weapon_ranges,dynamics=motion_model)
        self.motion.fleet_models=self.fleet_models
        self.planner=ControlRolloutPlanner(self.params,dynamics=motion_model);self.tactics=TacticalEvaluator(catalog)
        self.shore_escape=ShoreEscape()
        if allowed_auxiliary_kinds is None or 'consumable' in allowed_auxiliary_kinds:
            from .consumable_observation import _tactical_catalog
            _tactical_catalog()  # Keep catalog IO out of the pre-keydown path.
        self.support=BattleSupport(allowed_kinds=allowed_auxiliary_kinds)
        self.independent_controls=independent_controls
        self.resource_frames={}
        self.feedback=ParallelHelmFeedback() if independent_controls else ControlFeedback(recover_initial_throttle=training_gate is not None,replan_missed_input=training_gate is not None);self.executed_frame=None
        self.contact_history={}
        self.view=FireControlView();self.last_navigation_input=float('-inf')
        self.torpedoes=TorpedoTracker()
        self.contact_memory=ContactMemory()
        self.weapons=weapon_coordinator
        self.main_executor=main_executor
        if type(use_live_weapon_ranges) is not bool:raise ValueError('explicit live weapon range flag required')
        self.use_live_weapon_ranges=use_live_weapon_ranges
        self.live_weapon_range_observation=None
        self._live_weapon_range_source=None
        if use_live_weapon_ranges and main_executor is not None:
            main_executor.set_release_blocker('weapon_ranges','fresh_bound_main_range_required')
        self.ammunition_feedback=ammunition_feedback
        if self.ammunition_feedback is None and main_executor is not None:
            self.ammunition_feedback=AmmunitionFeedback(ui_schema=weapon_coordinator.ui_schema if weapon_coordinator else None)
        self.focus_selector=focus_selector
        self.decision_provider=decision_provider
        if use_live_weapon_ranges and decision_provider is not None and not getattr(decision_provider,'use_live_weapon_ranges',False):
            raise ValueError('formal strategic provider must use live weapon ranges')
        self._foundation_execution_required=decision_provider is not None
        if training_gate is not None and (not isinstance(training_gate,TrainingExecutionGate) or decision_provider is None):
            raise ValueError('scoped training requires an explicit strategic provider')
        self.training_gate=training_gate
        self.navigation_validator=navigation_validator
        self.navigation_map_validator=navigation_map_validator
        self.execution_torpedoes=TorpedoTracker()
        self.execution_torpedo_identity=None
        self.execution_torpedo_tracks=[]
        if decision_provider is not None and focus_selector is not None:raise ValueError('one strategic main target owner required')
        if main_executor is not None and (self.weapons is None or self.weapons.structured_main is not main_executor.core):
            raise ValueError('main execution and coordination must share the same core')
        if self.weapons is not None and self.weapons.ui_schema is None:raise ValueError('weapon coordinator needs versioned UI schema')
        self.domain=tuple(Controls(t,r) for t in (-1,0,1,2,3,4) for r in (-2,-1,0,1,2))
        self.execution_failed=False
        self.last_execution_outcome=None

    def _refresh_support_budget(self):
        gate=getattr(self,'training_gate',None)
        if gate is None:return
        budget=gate.scope.budget
        limits=budget.get('consumable_limits',{})
        used=budget.get('consumable_reserved',{})
        self.support.allowed_consumable_names=frozenset(name for name,limit in limits.items()
            if used.get(name,0)<limit and name not in gate.consumable_pending)

    def _require_foundation_execution(self,action,*,decision=None,io=None,fire_mode=None):
        if (not getattr(self,'_foundation_execution_required',False) and
                getattr(self,'decision_provider',None) is None and not (decision or {}).get('offline_only') and
                getattr(self,'training_gate',None) is None):
            return None
        gate=getattr(self,'training_gate',None)
        if not isinstance(gate,TrainingExecutionGate):
            raise ValueError('offline foundation proposals cannot execute without bounded training scope')
        return gate.require(action,decision=decision,io=io,fire_mode=fire_mode)

    def resource_snapshot(self):
        from copy import deepcopy
        return deepcopy(self.support),tuple(self.feedback.pending_commands())

    def update_resource_observation(self,world,frame,now):
        if self.use_live_weapon_ranges:
            observation=decode_own_weapon_ranges(world,frame,world.game_clock+world.age_seconds)
            self.support.secondary_range=observation.get('secondary_range_km') or 0.
        self._refresh_support_budget()
        if world.telegraph is not None and world.rudder_command is not None:
            self.feedback.acknowledge(Controls(world.telegraph,world.rudder_command),world.sequence,now,world.jammed_axes)
        return self.support.update(world,frame,now)

    def prepare(self,frame,now,now_utc=None,*,main_projection_reply=None,main_camera_moving=False,main_final_lead=None,planning_only=False,motion_sample=None,execution_feedback=None,resource_state=None):
        if self.decision_provider is not None and not planning_only:raise ValueError('foundation integration is offline planning only')
        world=self.builder.build(frame,now_utc)
        if planning_only and self.training_gate is not None and not 0<=world.age_seconds<=self.training_gate.scope.max_source_age:
            raise ObservationExpired('planning input already expired')
        info=component_rows(frame,'battleInfo')[0]
        if (frame['game_version'].split(',')[-1]!=self.arena['build'] or self.profile['build']!=self.arena['build'] or
            info['mapName']!=self.arena['map'] or info['scenario']!=self.arena['scenario']):raise ValueError('arena/model context mismatch')
        if self.verify_loadout:
            own = frame['own_ship']
            binding = own.get('parameter_binding') or {}
            parameter = binding.get('parameter_id')
            if not profile_matches(parameter, self.profile['ship_parameter_id'], self.profile['build']):
                raise ValueError('wrong ship')
            if self.observed_ship_parameter is not None and self.observed_ship_parameter != parameter:
                raise ValueError('own ship identity changed within battle')
            self.observed_ship_parameter = parameter
            self.loadout_status = describe_loadout(own.get('loadout'), self.profile)
            self.loadout_status.update(ship_parameter_id=parameter,
                                       profile_parameter_id=self.profile['ship_parameter_id'])
            proof=getattr(self.fleet_models,'proof',None)
            if proof and proof.get('armament'):
                from .fleet_loadout import fire_profile
                from .fleet_weapons import battery
                fitted=fire_profile(proof,frame)
                self.loadout_status.update(hull=fitted['hull'],engine=proof['engine'],
                    main_rotation_deg_s=[round(m['rotation']*fitted['rotationScale']+
                                                fitted['rotationBonus'],4) for m in battery(parameter)['main']],
                    main_period_estimate_s=round(fitted['mainPeriod'],4),
                    torpedo_speed_knots=(fitted['torpedo'] or {}).get('speed'),
                    secondary_reload_factor=round(fitted['secondaryPeriodScale'],5),
                    auxiliary_boost=fitted['auxiliaryActive'])
        key=(world.source_session,world.battle_serial)
        if self.context is not None and key!=self.context:raise ValueError('battle changed while controller active')
        self.context=key
        width,height=self.arena['width_km'],self.arena['height_km']
        if world.map_width_km and abs(world.map_width_km-width)>width*.02:raise ValueError('observed map size contradicts arena')
        if world.map_height_km and abs(world.map_height_km-height)>height*.02:raise ValueError('observed map height contradicts arena')
        world=replace(world,map_width_km=width,map_height_km=height)
        if self.independent_controls:
            support,outstanding=resource_state if resource_state is not None else self.resource_snapshot()
        else:
            support=self.support
            outstanding=()
        range_observation=None
        if self.use_live_weapon_ranges:
            # Only the tactical worker changes BattleSupport. The foreground
            # range observer below owns the main executor and never touches it.
            range_observation=decode_own_weapon_ranges(world,frame,world.game_clock+world.age_seconds)
            support.secondary_range=range_observation.get('secondary_range_km') or 0.
        own=next(s for s in world.ships if s.own)
        if not own.alive or own.hp==0:return {'state':'dead','world':world}
        active_model=self._model_for(world)
        if self.fleet_models is not None and self.planner.dynamics is not active_model:
            self.planner=ControlRolloutPlanner(active_model.parameters,dynamics=active_model)
        state,current=motion_sample.for_world(world) if motion_sample is not None else self.motion.update(world)
        if not self.independent_controls:self.feedback.acknowledge(current,world.sequence,now,getattr(world,'jammed_axes',()))
        assessment=self.tactics.assess(world,frame)
        events=support.update(world,frame,now)
        focus_id=select_engagement_target(world,assessment,support.confirmed_target,support.lock_since,now,
                                         support.dwell,support.secondary_range)
        if self.focus_selector is not None:
            focus_id=self.focus_selector(world,focus_id)
            if focus_id is not None and not any(s.entity_id==focus_id and s.alive and s.team_id!=own.team_id for s in world.ships):
                raise ValueError('global selector returned an ineligible target')
        order={v['entity_id']:i for i,v in enumerate(assessment['enemies'])}
        enemies=sorted((s for s in world.ships if s.alive and s.team_id!=own.team_id and s.map_xy),key=lambda s:order.get(s.entity_id,999))
        contacts=[]
        for s in enemies:
            threat=next((v for v in assessment['enemies'] if v['entity_id']==s.entity_id),{})
            history=self.contact_history.setdefault(s.entity_id,deque())
            history.append((world.game_clock,s.map_xy))
            while len(history)>2 and world.game_clock-history[1][0]>=2:history.popleft()
            elapsed=world.game_clock-history[0][0]
            vel=tuple((s.map_xy[i]-history[0][1][i])/elapsed for i in (0,1)) if elapsed>0 else None
            contacts.append({'id':s.entity_id,'x':s.map_xy[0]*width,'north':(1-s.map_xy[1])*height,'kind':s.kind,
                             'vx':vel[0]*width if vel else 0,'vn':-vel[1]*height if vel else 0,
                             'velocity_known':vel is not None,
                             'torpedo_capable':False if threat.get('torpedo_threat')=='not_in_catalog_configuration' else None})
        self.contact_history={s.entity_id:self.contact_history[s.entity_id] for s in enemies}
        contacts.sort(key=lambda v:v['id']!=focus_id)
        memory_context=(self.context,self.arena['build'],info['mapName'],info['scenario'],width,height)
        retired=[s.entity_id for s in world.ships if not s.alive or s.team_id==own.team_id]
        contacts=self.contact_memory.update(memory_context,world.sequence,world.game_clock,contacts,retired)
        objectives=[c['map_position']['position'] for c in component_rows(frame,'capturePoint') if c.get('active') and c.get('map_position',{}).get('position')]
        goals=[(v['x']*width,(1-v['y'])*height) for v in objectives]
        goals=[g for g in goals if not self.blocked(*g)]
        objective=min(goals,key=lambda g:hypot(g[0]-state.x,g[1]-state.north)) if goals else (width/2,height/2)
        torpedoes=self.torpedoes.update(world,frame,width,height)
        foundation=None;secondary_focus_id=focus_id
        if self.decision_provider is None:
            navigation=self.planner.decide(state,current,objective,contacts,self.blocked,self.domain,torpedoes)
        else:
            observe_execution=getattr(self.decision_provider,'observe_execution',None)
            if callable(observe_execution):observe_execution(execution_feedback)
            commands=outstanding if self.independent_controls else tuple(p for p in [self.feedback.pending_command()] if p)
            self.decision_provider.independent_helm=self.independent_controls
            self.decision_provider.navigation_pending_axes=[dict(axis=ax,value=getattr(ex,ax),sent_sequence=sq,
                age_s=max(0.,now-ts),remaining_s=max(0.,2.-(now-ts))) for ax,ex,sq,ts in commands]
            pending=commands[0] if len(commands)==1 else None
            self.decision_provider.navigation_pending=None
            if pending:
                axis,expected,seq,sent=pending
                self.decision_provider.navigation_pending=dict(axis=axis,value=getattr(expected,axis),
                    sent_sequence=seq,age_s=max(0.,now-sent),remaining_s=max(0.,2.-(now-sent)))
            foundation=self.decision_provider.observe(world,frame,state,current,assessment,objective,focus_id)
            focus_id=foundation['focus_id']
            if focus_id is not None and not any(s.entity_id==focus_id and s.alive and s.team_id!=own.team_id for s in world.ships):
                raise ValueError('foundation returned an ineligible main target')
            contacts.sort(key=lambda c:c['id']!=focus_id)
            navigation={'state':'offline_foundation_proposal','control':foundation['suggested_controls'],
                'risks':{'terrain_or_ship':0.,'torpedo':0.,'broadside':foundation['proposal']['diagnostics']['forecastPressure'] or 0.},
                'risk_semantics':'relative foundation pressure; not calibrated damage or verified path clearance',
                'execute':False,'integration_vetoes':foundation['proposal']['integrationVetoes']}
            if torpedoes and not foundation.get('director_used'):
                navigation=self.planner.decide(state,current,objective,contacts,self.blocked,self.domain,torpedoes)
                navigation['foundation_safety_override']='existing observed-torpedo planner'
        strategy=(foundation or {}).get('proposal',{}).get('strategy',{})
        shore_guard=strategy.get('navigationGuard') or {}
        guard_reason=shore_guard.get('reason')
        if guard_reason in ('reverse_before_steering_out_of_inherited_shore_proxy','reverse_before_steering_out_of_inherited_shore_field') and (foundation or {}).get('public_map'):
            desired,release=self.shore_escape.choose(world.game_clock,current,lambda c:validate_navigation(
                world,frame,state,c,active_model.parameters if active_model else self.params,foundation['public_map'],torpedoes,world.game_clock+world.age_seconds,
                dynamics=active_model,confirmed_contact=True,terrain_binding=getattr(self.decision_provider,'field_binding',None)))
            if asdict(desired)!=navigation['control']:
                navigation['foundation_safety_override']='validated shore release'
            release.update(inherited_obstacles=shore_guard.get('inheritedObstacleIndices',[]),
                           escape_relapse=bool(shore_guard.get('escape_relapse')),relapses=shore_guard.get('relapses',{}))
            if 'inheritedShoreEdges' in shore_guard:release['inherited_shore_edges']=shore_guard['inheritedShoreEdges']
            navigation.update(control=asdict(desired),shore_release=release)
        elif guard_reason=='escape_blocked' and shore_guard.get('relapse_stop'):
            self.shore_escape.reset()
            navigation['shore_release']=dict(reason='escape_blocked',relapse_stop=True,relapses=shore_guard['relapses'],
                                            inherited_obstacles=shore_guard.get('inheritedObstacleIndices',[]))
        else:self.shore_escape.reset()
        # Global tactical output is complete before the view/execution layer
        # inspects projections. The camera never selects the combat objective.
        intent={'focus_id':focus_id,'desired_controls':navigation['control'],'objective_km':objective,
                'risks':navigation['risks'],'observed_enemy_ids':[s.entity_id for s in enemies],
                'remembered_threat_ids':[c['id'] for c in contacts if not c['currently_visible']]}
        if foundation is not None:intent.update(strategy=foundation['proposal']['strategy'],tactical=foundation['proposal']['tactical'],secondary_focus_id=secondary_focus_id)
        if not self.independent_controls:self._refresh_support_budget()
        auxiliary=support.propose(world,frame,assessment,self.binding,now,secondary_focus_id)
        ammunition_report=self.observe_ammunition(world,frame,world.game_clock+world.age_seconds) if not planning_only else None
        weapon_report=None;view_target=intent['focus_id'];reservation=None
        if self.weapons is not None:
            targets,opportunities=observed_preparation_inputs(world,frame,assessment,focus_id,self.weapons.ui_schema)
            mark_limit=None
            strategic_mark_target=None
            allocation={'unified_priority':True} if self.independent_controls else {}
            if foundation is not None:
                selected=weapon_subject(foundation['proposal'])
                line=foundation['proposal']['strategy'].get('engagementLine')
                access=foundation['proposal']['strategy'].get('secondaryAccess') or {}
                if (self.independent_controls and self.focus_selector is None and
                        access.get('source')=='secondary_projectile_arc' and
                        access.get('ship')==getattr(own,'parameter_id',None) and
                        isinstance(access.get('clear'),list)):
                    allowed=set(access['clear'])
                    allocation['secondary_contacts']=tuple(t for t in targets if str(t.id) in allowed)
                if line is not None:
                    permitted=set(line['allowedTargetIds'])
                    targets=[t for t in targets if str(t.id) in permitted]

                # Live battle 9 (339.7 s): the secondary priority mark was put on a battleship 19.7 km away during
                # transit (limit was the main range). A secondary priority beyond secondary range has no use and
                # costs a wide-camera interruption, so the mark is limited to secondary range.
                mark_limit=support.secondary_range
                strategic_mark_target=next((t.id for t in targets if str(t.id)==str(selected)),None)
            if self.focus_selector is not None:
                # An explicit training schedule supplies the main target. Do
                # not let the ordinary urgent-target allocation replace it.
                targets=[t for t in targets if t.id==focus_id]
                opportunities=[o for o in opportunities if o.target_id==focus_id]
            if planning_only:
                priorities=[s.entity_id for s in world.ships if s.secondary_priority is True]
                orders=plan_weapon_orders(targets,opportunities,world.source_session+'/'+str(world.battle_serial),
                    world.sequence,world.game_clock+world.age_seconds,
                    locked_secondary=priorities[0] if len(priorities)==1 else None,secondary_range=support.secondary_range,
                    main_target_override=focus_id if foundation is not None else NO_MAIN_OVERRIDE,
                    strategic_mark_target=strategic_mark_target,mark_limit_km=mark_limit,
                    **allocation)
                view_orders=[o for o in orders if o.weapon=='main'] if getattr(self.weapons,'exclusive_main_view',False) else orders
                weapon_report={'orders':[asdict(o) for o in orders],
                    'view_task':choose_view_task(view_orders,targets,world.game_clock+world.age_seconds),
                    'camera_reservation':None,'input_sent':False,'weapon_release_authorized':False}
            else:
                weapon_report=self.weapons.prepare(world,frame,targets,opportunities,secondary_range=support.secondary_range,
                    now_game=world.game_clock+world.age_seconds,main_projection_reply=main_projection_reply,
                    main_camera_moving=main_camera_moving,structured_final_lead=main_final_lead,main_target_override=focus_id,
                    strategic_mark_target=strategic_mark_target,mark_limit_km=mark_limit,
                    **allocation)
            if foundation is not None:
                secondary_order=next(o for o in weapon_report['orders'] if o['weapon']=='secondary')
                secondary_focus_id=secondary_order['target_id']
                intent['secondary_focus_id']=secondary_focus_id
                auxiliary=support.propose(world,frame,assessment,self.binding,now,secondary_focus_id)
            task=weapon_report['view_task']
            if task:view_target=task['target_id'];reservation=weapon_report['camera_reservation']
            if self.main_executor is not None and not planning_only:
                main_order=next(o for o in weapon_report['orders'] if o['weapon']=='main')
                if task and task['weapon']=='main' and main_order['target_id'] is not None:
                    self.main_executor.synchronize((*key,main_order['target_id']),world.game_clock+world.age_seconds)
                else:self.main_executor.interrupt('global view assigned to another weapon or no target')
        view_action=None if planning_only and (self.main_executor is not None or self.decision_provider is not None) else self.view.propose(world,frame,view_target,now,reservation=reservation)
        if self.feedback.last_departure_miss is not None:
            navigation['last_departure_miss']=self.feedback.last_departure_miss
        return {'state':'engage' if contacts else 'approach','world':world,'motion':state,'current':current,
                'prepared_at':now,
                'navigation':navigation,'auxiliary':auxiliary,'acknowledgments':events,'contacts':contacts,
                'view_action':view_action,'view_status':self.view.status,'focus_id':focus_id,'tactical_intent':intent,'torpedoes':torpedoes,
                'weapon_preparation':weapon_report,
                'foundation':foundation,'offline_only':foundation is not None,
                'ammunition':ammunition_report,
                'live_weapon_ranges':range_observation,
                'statistics':frame.get('battle_statistics'),'own_health':frame['own_ship'].get('health')}

    def observe_ammunition(self,world,frame,now_game):
        """Foreground observation/acknowledgment only; never submits an ammo key."""
        feedback=getattr(self,'ammunition_feedback',None)
        if feedback is None:return None
        report=feedback.observe(world,frame,now_game)
        if report['reload_validation_required'] and not report['pending'] and not report['blocked_reason']:
            try:
                proof=feedback.acknowledge_reload_validation(world,frame,now_game,ammo_id=report['observed_ammo_id'])
                report={**feedback.status(),'events':report['events']+[proof]}
            except ValueError as error:
                report['reload_validation_wait']=str(error)
        blocked=bool(report['pending'] or report['blocked_reason'] or report['reload_validation_required'] or report['observation_problem'])
        if self.main_executor is not None:
            actor_context=self.main_executor.context
            if actor_context is not None and tuple(actor_context[:2])!=(world.source_session,world.battle_serial):
                blocked=True;report['execution_context_mismatch']=True
            self.main_executor.set_release_blocker('ammunition','pending_or_unvalidated_ammunition' if blocked else None)
        report['main_release_blocked_by_ammunition']=blocked
        return report

    def observe_live_weapon_ranges(self,world,frame,now_game):
        """Foreground-only range proof and main-release gate; no support writes."""
        if not getattr(self,'use_live_weapon_ranges',False):return None
        report=decode_own_weapon_ranges(world,frame,now_game)
        self._live_weapon_range_source=(world,frame)
        main=report.get('main_range_km')
        blocked=main is None
        report['main_release_blocked_by_range']=blocked
        report['release_expires_at']=world.game_clock+.75 if not blocked else None
        actor=self.main_executor
        if actor is not None:
            if not blocked:
                old=actor.core.max_engagement_range_km
                if old is not None and abs(old-main)>1e-6:
                    actor.interrupt('observed main weapon range changed')
                actor.core.max_engagement_range_km=main
            actor.set_release_blocker('weapon_ranges','fresh_bound_main_range_required' if blocked else None)
        self.live_weapon_range_observation=report
        return report

    def refresh_main(self,decision,world,frame,reply,now_game,*,anchor_game,anchor_monotonic,allow_final=False):
        """Fast observation path; never runs navigation rollout or selects a new target.

        The host serializes this with prepare and calls tick_main independently.
        A global decision leases its selected target for at most 1.5 game seconds.
        """
        lease=self._require_foundation_execution('camera',decision=decision)
        if self.main_executor is None:raise ValueError('main executor not configured')
        actor=self.main_executor
        ui=decode_main_ui(frame,self.weapons.ui_schema)
        actor.observe_frame(world,frame,ui,now_game)
        range_observation=self.observe_live_weapon_ranges(world,frame,now_game)
        ammunition=self.observe_ammunition(world,frame,now_game)
        if ammunition and ammunition['main_release_blocked_by_ammunition']:
            return {'state':'waiting_for_ammunition_confirmation','ammunition':ammunition,'projection_decision':None}
        report=decision.get('weapon_preparation') or {};view=report.get('view_task')
        old_world=decision['world']
        current_context=(world.source_session,world.battle_serial)
        if (decision['state']=='dead' or current_context!=(old_world.source_session,old_world.battle_serial) or
            not 0<=now_game-old_world.game_clock<=1.5 or not view or view['weapon']!='main'):
            actor.interrupt('main target lease unavailable')
            return {'state':'waiting_for_global_main_order','projection_decision':None}
        order=next(o for o in report['orders'] if o['weapon']=='main')
        if now_game>order['expires_at']:
            actor.interrupt('global main order expired')
            return {'state':'waiting_for_global_main_order','projection_decision':None}
        own=next((s for s in world.ships if s.own and s.alive),None)
        target=next((s for s in world.ships if s.entity_id==order['target_id'] and own and
                     s.team_id!=own.team_id and s.alive and s.hp is not None and s.max_hp and s.distance_km is not None),None)
        if target is None or order['target_id']!=view['target_id']:
            actor.interrupt('global main target no longer eligible')
            return {'state':'waiting_for_visible_global_target','projection_decision':None}
        fast_weapon=None
        if getattr(self.weapons,'require_fast_weapon',False):
            from .fast_weapon_observation import decode_fast_weapon_observation
            fast_weapon=decode_fast_weapon_observation(reply,world,frame,target.entity_id,now_game,
                capture_id=(frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id'),
                ui_schema=self.weapons.ui_schema,lock_decoder=self.weapons.main_lock_decoder,
                ranging_semantics=self.weapons.ranging_semantics,ammo_id=self.weapons.structured_main.ammo_id)
            if fast_weapon.get('state')=='decoded_fast_weapon_observation':ui=fast_weapon['ui']
        deadline=min(order['expires_at'],old_world.game_clock+1.5,
                     lease.effective_expires_at if lease is not None else float('inf'))
        if range_observation and range_observation.get('release_expires_at') is not None:
            deadline=min(deadline,range_observation['release_expires_at'])
        fire_policy=None
        if self.decision_provider is not None:
            fast_bound=(fast_weapon or {}).get('state')=='decoded_fast_weapon_observation'
            timer_frame=fast_weapon['weapon_frame'] if fast_bound else frame
            fire_policy=actor.refresh_fire_policy(decision['foundation']['proposal'],world,ui,now_game,
                target_id=target.entity_id,order_expires_at=deadline,
                reload_observation=decode_main_reload(timer_frame,self.weapons.ui_schema,now_game,
                    fast_ui=ui if fast_bound else None,
                    pending_gun_ids=actor.pending_gun_ids if fast_bound else (),
                    unit_validation=getattr(self,'reload_unit_validation',None),
                    formal_ui=getattr(self.weapons.main_lock_decoder,'formal_ui',None)))
        frozen=actor.synchronize((*current_context,target.entity_id),now_game)
        op=Opportunity('main',target.entity_id,world.sequence,world.source_session+'/'+str(world.battle_serial),
            min(now_game+1,deadline),world.game_clock,
            'fresh observation of leased global main target',ammo_id=order['ammo_id'],mount_ids=tuple(ui['ready_ui_gun_ids']))
        current=self.weapons.prepare(world,frame,[Target(target.entity_id,target.kind,target.distance_km,target.hp/target.max_hp)],
            [op],now_game=now_game,main_projection_reply=reply,structured_final_lead=frozen,main_camera_moving=actor.moving,
            main_target_override=target.entity_id,fast_weapon_observation=fast_weapon)
        current['main_fire_policy']=fire_policy
        current['live_weapon_ranges']=range_observation
        if current['main_preparation']['state'] in ('waiting_for_matching_lock','waiting_for_target',
                                                   'target_model_unavailable','waiting_for_metric_scale','waiting_for_engagement_range'):
            actor.interrupt('current main target state unavailable')
        if reply is not None:
            actor.observe(current['main_preparation'],world,frame,ui,reply['projection_tick'],now_game,
                anchor_game=anchor_game,anchor_monotonic=anchor_monotonic,allow_final=allow_final,
                release_deadline_game_clock=deadline)
        return current

    def tick_main(self,io,now=None):
        """Frequent actuator tick, not subject to one-input-per-world-frame arbitration."""
        self._require_foundation_execution('camera',io=io)
        if self.main_executor is None:return None
        return self.main_executor.tick(io,now)

    def commit_main(self,io,reserve,*,fire_mode='single'):
        lease=self._require_foundation_execution('fire',io=io,fire_mode=fire_mode)
        if lease is not None and (self.main_executor is None or self.main_executor.context is None or
                                  str(self.main_executor.context[2])!=lease.target_id):
            raise ValueError('main executor target differs from strategic lease')
        if self.main_executor is None:raise ValueError('main executor not configured')
        if getattr(self,'use_live_weapon_ranges',False):
            source=self._live_weapon_range_source
            if source is None:return None
            if self.training_gate is not None:
                now_game=self.training_gate.times()['now_game']
                source=(self.training_gate.world,self.training_gate.frame)
            else:
                # No unanchored clock arithmetic can refresh an observed range.
                self.main_executor.set_release_blocker('weapon_ranges','current_scoped_range_clock_required')
                return None
            report=self.observe_live_weapon_ranges(*source,now_game)
            if report['main_release_blocked_by_range']:return None
        return self.main_executor.commit(io,reserve,fire_mode=fire_mode)

    def preview_execution(self,decision,now,*,current_world=None,current_frame=None,allow_navigation=True,allow_auxiliary=True,allow_secondary_lock=True,resource=None,held_helm_axes=()):
        """Select a semantic input using observations; send and reserve nothing.

        The replay adapter can inspect this path without disabling the guards on
        execute/tick/commit/refresh. A preview is never input authorization.
        """
        if getattr(self,'execution_failed',False):raise ValueError('execution stopped after an input failure')
        if decision['state']=='dead':return {'action':None,'state':'dead','execute':False,'offline_only':bool(decision.get('offline_only'))}
        self._refresh_support_budget()
        world=decision['world']
        if not 0<=now-decision['prepared_at'] or world.age_seconds+now-decision['prepared_at']>2:
            raise ObservationExpired('decision expired before input')
        action=decision['auxiliary'];current=decision['current'];view_action=decision['view_action']
        effective_age=world.age_seconds+now-decision['prepared_at']
        if current_world is not None:
            if (current_frame is None or
                (current_world.source_session,current_world.battle_serial)!=(world.source_session,world.battle_serial) or
                (current_frame['session'],current_frame['battle_serial'],current_frame['sequence'])!=
                (current_world.source_session,current_world.battle_serial,current_world.sequence) or
                current_frame.get('game_clock')!=current_world.game_clock):
                raise ValueError('execution refresh context changed')
            world=current_world;current=Controls(world.telegraph,world.rudder_command)
            effective_age=world.age_seconds
            # Screen points and consumables are re-read after slow planning.
            assessment=self.tactics.assess(world,current_frame)
            if resource not in ('navigation','camera'):self.support.update(world,current_frame,now)
            secondary_focus=decision.get('tactical_intent',{}).get('secondary_focus_id',decision['focus_id'])
            # A keep order describes the marker on the decision frame. A
            # newer ACK can legitimately put it on another ship. Do not turn
            # that state change into permission to undo the intervening click.
            accepted=getattr(self.training_gate,'accepted_secondary_order',None) if resource=='secondary_lock' else None
            if (accepted and accepted.get('action') in ('keep_priority','hold')
                    and accepted.get('source_frame',world.sequence)<world.sequence):
                self.support.last_secondary_reason='await_fresh_priority_lock'
                action=None
            else:
                action=(self.support.propose(world,current_frame,assessment,self.binding,now,secondary_focus,resource=resource)
                        if resource else self.support.propose(world,current_frame,assessment,self.binding,now,secondary_focus))
            if resource in (None,'navigation'):self.feedback.acknowledge(current,world.sequence,now,getattr(world,'jammed_axes',()))
            task=(decision.get('weapon_preparation') or {}).get('view_task')
            if resource and resource!='camera':view_action=None
            elif self.main_executor is not None and task and task.get('weapon')=='main':view_action=None
            else:
                view_target=task.get('target_id') if task else decision['focus_id']
                view_action=self.view.propose(world,current_frame,view_target,now)
        if not allow_auxiliary or (action and action['kind']=='secondary_lock' and (effective_age>.15 or not allow_secondary_lock)):action=None
        if action and action['kind']=='consumable' and not action.get('key'):action=None
        if action and action['kind']=='consumable' and getattr(self,'training_gate',None) is not None:
            if current_frame is None or action['name'] not in self.support.allowed_consumable_names:
                action=None
            else:
                observed=decode_consumable_observation(world,current_frame,world.game_clock+effective_age,action['name'],
                    battle_binding=getattr(getattr(getattr(self,'training_gate',None),'scope',None),'battle_binding',None))
                if not observed.get('eligible'):action=None
                elif action['name'] in (INSTRUCTION,'auxiliary_boost'):
                    target_id=clear_secondary_target(decision,world,observed)
                    if target_id is None:action=None
                    else:action['secondary_opportunity_id']=target_id
        if effective_age>.15:view_action=None
        identity=(world.source_session,world.battle_serial,world.sequence)
        if resource and self.resource_frames.get(resource)==identity:return dict(action=None,state='already_consumed',identity=identity)
        if (resource=='navigation' and self.independent_controls and
                all(self.resource_frames.get(('navigation',axis))==identity for axis in ('telegraph','rudder'))):
            return dict(action=None,state='already_consumed',identity=identity)
        if not self.independent_controls and self.executed_frame==identity:raise ValueError('input already consumed this frame')
        if resource:
            if resource!='camera':view_action=None
            if resource in ('navigation','camera'):action=None
        ordered=Controls(**decision['navigation']['control'])
        desired=available_controls(world,current,ordered)
        urgent_navigation=any(decision['navigation']['risks'][k]>0 for k in ('terrain_or_ship','torpedo'))
        cutoff = getattr(getattr(self,'training_gate',None),'navigation_cutoff',None)
        allow_navigation = allow_navigation and (cutoff is None or now < cutoff)
        navigation_due=allow_navigation and desired!=current and now-self.last_navigation_input>=navigation_interval('w' if next_axis(current,desired)=='telegraph' else 'e')
        navigation_key=self.feedback.preview_key(current,desired,world.sequence,now) if navigation_due else None
        keys=[]
        pending_keys=[]
        special=False
        if self.independent_controls and allow_navigation:
            proposal=(decision.get('foundation') or {}).get('proposal') or {}
            execution=proposal.get('execution') or {}
            status=(execution.get('platformSafety') or {}).get('state')
            special=bool(decision['navigation'].get('shore_release') or execution.get('terminalBrake') or status in ('buffer_degraded','collision_predicted'))
            for axis,expected,seq,sent in self.feedback.pending_commands():
                change=getattr(expected,axis)-getattr(current,axis)
                if change:
                    pending_keys.append(('w' if change>0 else 's') if axis=='telegraph' else ('e' if change>0 else 'q'))
            budget=self.training_gate.scope.budget
            remaining=budget['limits']['navigation_inputs']-budget['reserved']['navigation_inputs']
            requested=self.feedback.keys(current,desired,world.sequence,now)
            order_sequence=proposal.get('sourceSequence',decision['world'].sequence)
            requested=[key for key in requested if order_sequence>=
                       (self.feedback.axes[helm_axis(key)].missed_frame or -1)]
            # Filter before applying the shared remaining budget and validating
            # the path, so the reviewed steps match the actual available axes.
            used_axes={axis for axis in ('telegraph','rudder')
                       if self.resource_frames.get(('navigation',axis))==identity}
            keys=[key for key in requested if helm_axis(key) not in held_helm_axes
                  and helm_axis(key) not in used_axes][:max(0,remaining)]
            if special:
                keys=[] if pending_keys or used_axes else [k for k in keys if helm_axis(k)==next_axis(current,desired)]
            navigation_key=keys[0] if keys else None
            navigation_due=bool(keys)
        navigation_validation=None
        if allow_navigation and getattr(self,'training_gate',None) is not None:
            if current_frame is None or current_world is None or not callable(self.navigation_validator):
                raise ValueError('fresh navigation validation is required for strategic training')
            map_validator=getattr(self,'navigation_map_validator',None)
            if callable(map_validator):map_validator(world,current_frame)
            if identity!=self.execution_torpedo_identity:
                self.execution_torpedo_tracks=self.execution_torpedoes.update(world,current_frame,
                    self.arena['width_km'],self.arena['height_km'])
                self.execution_torpedo_identity=identity
            for observed,reviewed in ((world.map_width_km,self.arena['width_km']),
                                      (world.map_height_km,self.arena['height_km'])):
                if observed is not None and abs(observed-reviewed)>reviewed*.02:
                    raise ValueError('latest map scale contradicts reviewed navigation arena')
            metric_world=replace(world,map_width_km=self.arena['width_km'],map_height_km=self.arena['height_km'])
            motion=decision['motion']
            sample=getattr(self,'execution_motion_sample',None)
            if sample is not None and sample.sequence==world.sequence:
                motion,_=sample.for_world(world)
                if getattr(sample,'marker_step_deg',None) is not None and not decision['navigation'].get('shore_release'):
                    # Only a bound same-frame observation may refine the validator's
                    # own heading. Keep the original world and all other ships intact.
                    metric_world=replace(metric_world,ships=tuple(
                        replace(ship,heading_degrees=motion.heading_deg) if ship.own else ship
                        for ship in metric_world.ships))
            elif decision['world'].sequence!=world.sequence and motion.speed_source is not None:
                motion=replace(motion,speed_knots=world.speed_knots,speed_source='hud_provisional',n_points=0,obstructed=False)
            def check_navigation(issue):
                kwargs={'confirmed_contact':True} if decision['navigation'].get('shore_release') else {}
                if issue and self.independent_controls and not special:
                    kwargs['parallel_helm']={'issue':issue,'steps':pending_keys+issue}
                # Committed torpedo evasion (user ruling 2026-12-13): the guard judges the whole remaining program.
                program=((((decision.get('foundation') or {}).get('proposal') or {}).get('execution') or {})
                         .get('torpedoEvasion'))
                if program and program.get('phases') and program.get('state')!='finished':
                    kwargs['torpedo_program']=program
                ram_check=getattr(self.decision_provider,'ram_target',None)
                if callable(ram_check):
                    target=ram_check(decision,metric_world)
                    if target is not None:kwargs['ram_target']=target
                return self.navigation_validator(metric_world,current_frame,motion,ordered,self.execution_torpedo_tracks,
                                                 world.game_clock+effective_age,**kwargs)
            navigation_validation=check_navigation(keys)
            if len(keys)==2 and not navigation_validation['allowed']:
                # A safe single step may still be useful when the combination is vetoed.
                preferred=next_axis(current,desired)
                for k in sorted(keys,key=lambda k:helm_axis(k)!=preferred):
                    single=check_navigation([k])
                    if single['allowed']:
                        keys=[k];navigation_key=k;navigation_validation=single;break
            certificate=(((decision.get('foundation') or {}).get('proposal') or {}).get('execution') or {}).get('platformSafety')
            navigation_validation=authorize_ranked_terrain_choice(navigation_validation,certificate,
                shore_release=bool(decision['navigation'].get('shore_release')),verifier=self._degraded_verifier(world))
            terminal=(((decision.get('foundation') or {}).get('proposal') or {}).get('execution') or {}).get('terminalBrake')
            if terminal and navigation_validation['allowed']:
                from .terminal_clearance import validate_terminal_terrain
                goal=terminal['goal']
                active=getattr(self.decision_provider,'terminal_destination',None)
                valid=(active is not None and all(active.get(k)==goal.get(k) for k in ('x','n'))
                       and active.get('arrival')=='stop' and terminal['sourceSequence']==world.sequence
                       and ordered.telegraph==0 and not self.execution_torpedo_tracks)
                remaining=terminal['remainingHold']-max(0,world.game_clock+effective_age-terminal['issuedAt'])
                proof=validate_terminal_terrain(self._model_for(world),motion,current,decision['foundation']['public_map'],
                    goal,terminal['approachFrom'],terminal['rudder'],max(0,remaining),initial_commit=terminal['initialCommit'],
                    receipt=terminal.get('pending')) if valid else dict(
                    allowed=False,reason='terminal_source_or_intent_changed')
                navigation_validation['terminal_terrain']=proof
                if not proof['allowed']:
                    navigation_validation['allowed']=False
                    navigation_validation['hazards'].append(dict(kind=proof['reason']))
            observe_navigation=getattr(self.decision_provider,'observe_navigation',None)
            if callable(observe_navigation):
                fb=(((decision.get('foundation') or {}).get('proposal') or {}).get('execution') or {}).get('intentFeedback') or {}
                hazards=navigation_validation.get('hazards') or []
                observed_at=(decision.get('execution_acceptance') or {}).get('game_clock')
                planned_at=(((decision.get('foundation') or {}).get('proposal') or {}).get('issuedAt'))
                lag=(observed_at-planned_at if isinstance(observed_at,(int,float)) and
                     isinstance(planned_at,(int,float)) and 0<=observed_at-planned_at<=1.5 else None)
                observe_navigation({'allowed':bool(navigation_validation['allowed']),
                    'acceptanceLag':lag,
                    'reason':None if navigation_validation['allowed'] else ((hazards[0] or {}).get('kind') if hazards else 'navigation_veto'),
                    'sourceSequence':fb.get('sequence')})
            if not navigation_validation['allowed']:
                if terminal and hasattr(self.decision_provider,'cancel_terminal_for_execution'):
                    self.decision_provider.cancel_terminal_for_execution()
                # Live battle 15 (1433-1459 s): a torpedo-path hold dropped every secondary click for 26 s. A Ctrl+click
                # neither moves the hull nor the camera; a navigation hold never withholds it.
                support=action if action and (action['kind']=='secondary_lock' or
                    action['kind']=='consumable' and maneuver_only_hold(navigation_validation)) else None
                return {'state':'navigation_guard_hold','action':support,'world':world,'current':current,'desired':desired,
                    'identity':identity,'prepared_at':now,'execute':False,'navigation_validation':navigation_validation,
                    'valid_until_execution_clock':decision['prepared_at']+max(0,2-decision['world'].age_seconds),
                    'navigation_due':navigation_due,'urgent_navigation':urgent_navigation,'offline_only':True}
        action=choose_input(auxiliary=action,view_action=view_action,navigation_key=navigation_key,
            desired_controls=asdict(desired),navigation_due=navigation_due,urgent_navigation=urgent_navigation)
        if action and action['kind']=='navigation' and self.independent_controls:
            action['keys']=list(keys)
        return {'state':'input_proposal' if action else 'waiting','action':action,'world':world,'current':current,'desired':desired,
            'identity':identity,'prepared_at':now,'valid_until_execution_clock':decision['prepared_at']+max(0,2-decision['world'].age_seconds),
            'execute':False,'offline_only':bool(decision.get('offline_only') or getattr(self,'decision_provider',None) is not None),
            'navigation_due':navigation_due,'urgent_navigation':urgent_navigation,'frame_consumed':False,
            'effective_observation_age':effective_age,'navigation_validation':navigation_validation}

    def _model_for(self,world):
        models=getattr(self,'fleet_models',None)
        return models.for_world(world)[0] if models is not None else getattr(self,'dynamics',None)

    def _degraded_verifier(self,world=None):
        """Independent Python robust terrain bound for a degraded-mode selection."""
        provider=getattr(self,'decision_provider',None);binding=getattr(provider,'field_binding',None)
        if binding is None or binding.source!='field' or self.dynamics is None:return None
        def verify(proof,selected):
            from .control_rollout import MotionState
            from .degraded_robust import certificate
            start=MotionState(**proof['actuation_motion_estimate'])
            current=Controls(**proof['observed_controls'])
            return certificate(self._model_for(world),start,current,Controls(**selected),getattr(provider,'navigation_pending_axes',None) or getattr(provider,'navigation_pending',None),
                               binding,self.arena['width_km'],self.arena['height_km'])
        return verify

    def _dispatch_execution(self,plan,io,now):
        """Shared dispatcher. Native callers must enter via guarded execute()."""
        action=plan['action']
        if not action:return None
        if action.get('kind') not in ('navigation','secondary_lock','camera_track','consumable'):
            raise ValueError('unsupported semantic input action')
        if getattr(self,'execution_failed',False):raise ValueError('execution stopped after an input failure')
        if now<plan['prepared_at'] or now>plan['valid_until_execution_clock']:raise ObservationExpired('input proposal expired')
        slot=(action.get('name') if action['kind']=='consumable' else 'mouse'
              if action['kind'] in ('secondary_lock','camera_track') else action['kind'])
        axis_slots=[]
        if self.independent_controls:
            if self.resource_frames.get(slot)==plan['identity']:return None
            if slot=='navigation' and plan['navigation_validation'].get('authorized_axis_keys'):
                axis_slots=[('navigation',helm_axis(k)) for k in action['keys']]
                if any(self.resource_frames.get(s)==plan['identity'] for s in axis_slots):return None
        elif self.executed_frame==plan['identity']:raise ValueError('input already consumed this frame')
        world=plan['world'];current=plan['current'];desired=plan['desired']
        if action['kind']=='navigation' and not self.independent_controls and self.feedback.preview_key(current,desired,world.sequence,now)!=action['key']:
            raise ValueError('navigation proposal no longer matches current feedback')
        io.check()
        # Reserve before insertion. A possibly partial backend failure must not
        # make the same frame eligible for another input attempt.
        self.executed_frame=plan['identity']
        # The other axis can become eligible later in the same frame.
        # It must still pass a new check including this pending step.
        for resource in axis_slots or (slot,):
            self.resource_frames[resource]=plan['identity']
        self.last_execution_outcome={'state':'reserved','identity':plan['identity'],'action':action}
        try:
            if self.main_executor is not None and action['kind']=='camera_track':
                self.main_executor.interrupt('other input owner: '+action['kind'])
            if action['kind']=='secondary_lock':
                io.click(action['point'],ctrl=True,duration=self.support.marker_hold_seconds(action,world,now))
            elif action['kind']=='camera_track':io.aim_step(*action['delta'])
            elif action['kind']=='navigation' and self.independent_controls and plan['navigation_validation'].get('authorized_axis_keys'):
                retry=bool('w' in action['keys'] and current.telegraph==0 and self.feedback.departure_open
                           and self.feedback.departure_misses and abs(world.speed_knots)<.5)
                plan['helm_receipts']=io.helm_pulses(action['keys'],lambda k,t:self.feedback.submitted(k,current,desired,world.sequence,t),
                                                    opening_retry=retry)
            elif (action['kind']=='navigation' and action['key']=='w' and self.feedback.departure_open
                    and self.feedback.departure_misses):
                io.key_pulse('w',duration=.12)
            else:io.key_pulse(action['key'])
            if action['kind']=='navigation':
                if self.main_executor is not None:self.main_executor.on_navigation_input()
                gate=getattr(io,'gate',None)
                submitted_at=gate.last_navigation_input if gate is not None else now
                if not (self.independent_controls and plan['navigation_validation'].get('authorized_axis_keys')):
                    self.feedback.submitted(action['key'],current,desired,world.sequence,submitted_at)
                # Use the sequencer's actual reservation time. The earlier
                # preview time precedes path validation and can make the next
                # next acknowledged step a few milliseconds too early.
                self.last_navigation_input=submitted_at
            elif action['kind']=='camera_track':self.view.submitted(action,world,now)
            else:self.support.submitted(action,world,now)
        except NavigationHandoff:
            self.last_execution_outcome={'state':'navigation_deferred_for_handoff','identity':plan['identity'],'input_inserted':False}
            return None
        except InputPreconditionRejected as error:
            if action['kind']=='navigation' and isinstance(error.__cause__,ObservationExpired):
                # The last axis was declined before key-down. A previous axis
                # in this group may already have a receipt and a pending ACK.
                io.check()
                if self.independent_controls:
                    sent=[axis for axis,_,seq,_ in self.feedback.pending_commands() if seq==world.sequence]
                    if sent:
                        self.last_navigation_input=io.gate.last_navigation_input
                        if self.main_executor is not None:self.main_executor.on_navigation_input()
                    self.last_execution_outcome=dict(state='navigation_expired_before_press',
                        identity=plan['identity'],submitted_axes=sent,reason=str(error))
                    return None
                raise error.__cause__
            if action['kind'] not in ('secondary_lock','consumable'):raise
            io.check()
            self.last_execution_outcome={'state':'secondary_input_deferred' if action['kind']=='secondary_lock' else 'consumable_input_deferred','identity':plan['identity'],
                'action':action,'reason':str(error),'input_inserted':False}
            return None
        except InputFocusUnavailable:
            self.last_execution_outcome={'state':'waiting_for_game_focus','identity':plan['identity'],'action':action}
            raise
        except Exception as error:
            self.execution_failed=True
            self.last_execution_outcome={'state':'failed_input_outcome_unknown','identity':plan['identity'],'action':action,'error':str(error)}
            if self.main_executor is not None:self.main_executor.stop()
            raise
        self.last_execution_outcome={'state':'submitted_awaiting_observation','identity':plan['identity'],'action':action}
        return action

    def execute(self,decision,io,now,*,current_world=None,current_frame=None,allow_navigation=True,allow_auxiliary=True,allow_secondary_lock=True,navigation_only=False,resource_only=None):
        if not self.independent_controls:
            return self._execute_one(decision,io,now,current_world=current_world,current_frame=current_frame,
                allow_navigation=allow_navigation,allow_auxiliary=allow_auxiliary,allow_secondary_lock=allow_secondary_lock,navigation_only=navigation_only)
        self._refresh_support_budget()
        scope=self.training_gate.scope;budget=scope.budget
        available=lambda key:budget['reserved'][key]<budget['limits'][key]
        resources=['navigation'] if allow_navigation and 'navigation' in scope.allowed_actions and available('navigation_inputs') else []
        if allow_auxiliary and not navigation_only:
            if 'consumable' in self.support.allowed_kinds and 'consumable' in scope.allowed_actions:
                resources.extend(n for n in CONSUMABLE_BINDINGS if n in self.support.allowed_consumable_names)
            if allow_secondary_lock and 'secondary_lock' in self.support.allowed_kinds and 'secondary_lock' in scope.allowed_actions and available('secondary_locks'):resources.append('secondary_lock')
        if not navigation_only and decision.get('view_action'):resources.append('camera')
        if resource_only=='consumables':resources=[r for r in resources if r in CONSUMABLE_BINDINGS]
        elif resource_only=='non_view':resources=[r for r in resources if r not in ('camera','secondary_lock')]
        elif resource_only:resources=[r for r in resources if r==resource_only]
        first=None
        clock=self.training_gate.clock
        start=clock()
        if current_world is not None and decision.get('execution_resource_seq')!=current_world.sequence:
            decision['execution_resource_seq']=current_world.sequence
            decision['execution_resource_ms']={}
        for resource in resources:
            if not self.training_gate.current(decision):break
            elapsed=max(0.,clock()-start)
            fresh=current_world
            if current_world is not None:
                # A previous resource (including a Ctrl+click in another execute
                # call) may have taken >150 ms. Carry the observed controls up
                # to the actual start of this check. Never retime an old proof.
                live_age=self.training_gate.times()['now_game']-current_world.game_clock
                age=max(current_world.age_seconds+elapsed,live_age)
                if not 0<=live_age<=age<=self.training_gate.scope.max_source_age:break
                fresh=replace(current_world,age_seconds=age)
            started=clock()
            try:
                action=self._execute_one(decision,io,now+elapsed,current_world=fresh,current_frame=current_frame,
                    allow_navigation=resource=='navigation',allow_auxiliary=resource not in ('navigation','camera'),
                    allow_secondary_lock=resource=='secondary_lock',resource=resource)
            finally:
                times=decision.setdefault('execution_resource_ms',{})
                times[resource]=round(times.get(resource,0.)+1000*(clock()-started),2)
            if action:first=first or action
        return first

    def _execute_one(self,decision,io,now,*,current_world=None,current_frame=None,allow_navigation=True,allow_auxiliary=True,allow_secondary_lock=True,navigation_only=False,resource=None):
        guarded=(getattr(self,'_foundation_execution_required',False) or
                 getattr(self,'decision_provider',None) is not None or decision.get('offline_only') or
                 getattr(self,'training_gate',None) is not None)
        if guarded:
            # Validate ownership even for a no-input preview. Actual action
            # permission and its budget are checked again by the IO wrapper.
            if resource in CONSUMABLE_BINDINGS:
                # Actual proposals obtain their action-specific permit below. Reading
                # whether a key is needed does not require or consume an input permit.
                if not self.training_gate.current(decision) or getattr(io,'gate',None) is not self.training_gate:return None
            else:self._require_foundation_execution('secondary_lock' if resource=='secondary_lock' else
                'navigation' if allow_navigation else 'camera',decision=decision,io=io)
        held_axes=()
        if allow_navigation and self.independent_controls:
            read_axes=getattr(getattr(io,'raw',None),'held_helm_axes',None)
            if callable(read_axes):
                held_axes=read_axes()
        plan=self.preview_execution(decision,now,current_world=current_world,current_frame=current_frame,
            allow_navigation=allow_navigation,allow_auxiliary=allow_auxiliary,allow_secondary_lock=allow_secondary_lock,
            resource=resource,held_helm_axes=held_axes)
        if plan.get('navigation_validation') is not None:
            decision['navigation']['latest_execution_validation']=plan['navigation_validation']
            hold=plan['state']=='navigation_guard_hold'
            decision['navigation']['execution_hold']=hold
            decision['navigation']['confirmed_hold_forecast']=False
            if hold and plan['navigation_validation'].get('confirmed_controls_projection'):
                feedback=self.feedback
                pending=(feedback.pending_commands() if hasattr(feedback,'pending_commands') else feedback.pending_command())
                decision['navigation']['confirmed_hold_forecast']=not pending
            if self.main_executor is not None:
                self.main_executor.set_release_blocker('navigation_clearance','shared_navigation_observation_unavailable' if hold and not maneuver_only_hold(plan['navigation_validation']) else None)
            if hold:
                # Request a fresh joint proposal; do not silently substitute a
                # different target, firing side or legacy navigation policy.
                if hasattr(self.decision_provider,'cached'):self.decision_provider.cached=None
                self.last_execution_outcome={'state':'navigation_guard_hold','validation':plan['navigation_validation']}
                if plan.get('action') is None:return None
        if navigation_only and (plan.get('action') or {}).get('kind')!='navigation':return None
        if guarded and plan.get('action',{} ) and plan['action']['kind']=='navigation':
            if self.independent_controls and plan['navigation_validation'].get('authorized_axis_keys'):
                try:
                    self.training_gate.authorize_helm(plan['action']['keys'],plan['navigation_validation'])
                except NavigationCheckExpired as error:
                    # No key was authorized. Only the helm proof expired; let
                    # independently checked resources proceed on this frame.
                    proof=plan['navigation_validation']
                    self.resource_frames['navigation']=plan['identity']
                    self.last_execution_outcome=dict(state='navigation_expired_before_authorization',
                        identity=plan['identity'],reason=str(error),input_inserted=False)
                    decision['navigation']['unsent_check']=dict(source_frame=proof['source_sequence'],
                        order_frame=decision['world'].sequence,keys=list(plan['action']['keys']),
                        age_at_check_ms=round(proof['observation_age_seconds']*1000,2),
                        elapsed_ms=round((self.training_gate.times()['now_game']-proof['validation_game_clock'])*1000,2))
                    return None
            else:self.training_gate.authorize_navigation(plan['action']['key'],plan['navigation_validation'])
        if guarded and plan.get('action',{} ) and plan['action']['kind']=='secondary_lock':
            try:
                self.training_gate.authorize_secondary(plan['action'],plan['world'],current_frame,
                    binding=self.binding,secondary_range_km=self.support.secondary_range)
            except InputPreconditionRejected as error:
                io.check()
                self.last_execution_outcome={'state':'secondary_input_deferred','identity':plan['identity'],
                    'action':plan['action'],'reason':str(error),'input_inserted':False}
                return None
        if guarded and plan.get('action',{} ) and plan['action']['kind']=='consumable':
            try:
                self.training_gate.authorize_consumable(plan['action'],plan['world'],current_frame)
            except InputPreconditionRejected as error:
                io.check()
                self.last_execution_outcome={'state':'consumable_input_deferred','identity':plan['identity'],
                    'action':plan['action'],'reason':str(error),'input_inserted':False}
                return None
        inserted=self._dispatch_execution(plan,io,now)
        if inserted and inserted.get('kind')=='navigation' and self.independent_controls:
            nav=decision['navigation'];nav.pop('sent_step_forecast',None)
            pending=self.feedback.pending_commands()
            axes={axis for axis,_,_,_ in pending}
            if axes and axes<={'telegraph','rudder'} and self.dynamics is not None:
                v=plan.get('navigation_validation') or {}
                if v.get('allowed') and v.get('actuation_motion_estimate') and all(v.get('source_sequence')==seq for _,_,seq,_ in pending):
                    receipts={helm_axis(r['key']):r for r in plan.get('helm_receipts') or [] if
                              r['observed_sequence']==v['source_sequence'] and r.get('input_inserted')}
                    if set(receipts)==axes:
                        steps=[(axis,getattr(expected,axis),receipts[axis]['now_game']) for axis,expected,_,_ in pending]
                        forecast=sent_helm_forecast(self._model_for(plan['world']),v,steps,max(t for _,_,t in steps))
                        if forecast:
                            forecast['validation_game_clock']=v['validation_game_clock']
                            forecast['observed_controls']=v['observed_controls'].copy()
                            forecast['steps']=[dict(axis=axis,value=value,sent_game_clock=stamp)
                                               for axis,value,stamp in sorted(steps,key=lambda s:s[2])]
                            nav['sent_step_forecast']=forecast
                            # Archive once per successful group before the host drains the gate's receipts.
                            plan['helm_receipts'][-1]['sent_step_forecast']=forecast
        return inserted

    @staticmethod
    def report(decision):
        world=decision['world'];result={'state':decision['state'],'sequence':world.sequence,'game_clock':world.game_clock}
        if decision['state']!='dead':
            result.update({k:decision[k] for k in ('navigation','auxiliary','acknowledgments','contacts','statistics','own_health','view_action','view_status','focus_id','tactical_intent','torpedoes','weapon_preparation')})
            result['ammunition']=decision.get('ammunition')
            result.update(motion=asdict(decision['motion']),current=asdict(decision['current']))
        return result
