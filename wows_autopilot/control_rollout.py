"""Direct control rollouts: throttle/rudder programs, no route or heading commands.

Motion parameters require calibration. This planner never emits native inputs.
"""
from dataclasses import dataclass,replace
from functools import lru_cache
from math import atan2,cos,copysign,degrees,exp,hypot,radians,sin
from .propulsion import PropulsionParameters,PropulsionState,advance
from .engagement import evaluate_trajectory,defensive_orientations
from .maneuver_fire_window import evaluate_main_window
from .contact_memory import contact_geometry


@dataclass(frozen=True)
class MotionParameters:
    equilibrium_knots: tuple=(-13.5,0,8.44,17.0,25.5,34.1) # indexed by telegraph+1
    acceleration_tau: float=3.0
    braking_tau: float=9.0
    km_per_second_per_knot: float=.0027
    rudder_rate_per_second: float=.095
    yaw_tau: float=3.0
    turning_radius_km: float=.97
    steering_calibrated: bool=False
    acceleration_limit_knots_s: float | None=None
    braking_constant_knots_s: float | None=None
    braking_linear_per_second: float=0.0
    full_rudder_speed_loss: float=0.0
    rudder_exponent: float=1.0
    course_lag_seconds: float=0.0
    propulsion: PropulsionParameters | None=None
    max_rudder_angle_deg: float=30.

    def __post_init__(self):
        if isinstance(self.propulsion,dict):object.__setattr__(self,'propulsion',PropulsionParameters(**self.propulsion))


@dataclass(frozen=True)
class MotionState:
    x: float
    north: float
    heading_deg: float
    speed_knots: float
    rudder_fraction: float
    yaw_rate_deg_s: float
    engine_power: float | None=None
    engine_previous_gear: int=0
    engine_downshift: bool=False
    course_slip_deg: float=0.0
    turn_drag_fraction: float=0.0
    engine_cruising: bool=False
    # Observation provenance. Simulated states and older records may omit it.
    speed_source: str | None=None
    n_points: int=0
    obstructed: bool=False
    contact_velocity: tuple[float,float] | None=None
    # Forecast-relative timer. Zero means power was already converted to the post-boost model.
    boost_remaining_s: float | None=None
    engine_rebuilding: bool=False

    def clearance_speed(self,hud_speed):
        if self.speed_source is None:
            return hud_speed
        if self.speed_source=='five_point':
            return self.speed_knots
        return max((self.speed_knots,hud_speed),key=abs)


@dataclass(frozen=True)
class Controls:
    telegraph: int
    rudder: int

    def __post_init__(self):
        if self.telegraph not in (-1,0,1,2,3,4) or self.rudder not in (-2,-1,0,1,2):
            raise ValueError('invalid discrete control state')


def gear_limited_turn_drag(gear,retention):
    """Quadratic drag needed to cap forward cruise at full-gear speed × retention."""
    return max(1.,(gear/4)/retention)**2 if gear>0 else 1/retention**2


def step(state,controls,parameters,dt,*,propulsion_solver=None):
    if not 0<dt<=1:raise ValueError('bounded integration step required')
    desired_rudder=controls.rudder/2
    maximum=parameters.rudder_rate_per_second*dt
    rudder=state.rudder_fraction+max(-maximum,min(maximum,desired_rudder-state.rudder_fraction))
    target_speed=parameters.equilibrium_knots[controls.telegraph+1]
    # Available propulsion can maintain low telegraph settings while turning;
    # full rudder constrains the attainable maximum, not every speed setting.
    if target_speed>0:
        target_speed=min(target_speed,parameters.equilibrium_knots[-1]*(1-parameters.full_rudder_speed_loss*abs(rudder)))
    accelerating=target_speed*state.speed_knots>=0 and abs(target_speed)>abs(state.speed_knots)
    tau=parameters.acceleration_tau if accelerating else parameters.braking_tau
    delta=(target_speed-state.speed_knots)*(1-exp(-dt/tau))
    if accelerating and parameters.acceleration_limit_knots_s is not None:
        limit=parameters.acceleration_limit_knots_s*dt
        delta=max(-limit,min(limit,delta))
    elif not accelerating and parameters.braking_constant_knots_s is not None:
        limit=(parameters.braking_constant_knots_s+parameters.braking_linear_per_second*abs(state.speed_knots))*dt
        delta=copysign(min(abs(target_speed-state.speed_knots),limit),target_speed-state.speed_knots)
    speed=state.speed_knots+delta
    engine_power=state.engine_power;engine_previous=state.engine_previous_gear;engine_downshift=state.engine_downshift
    formula_travel=None
    if parameters.propulsion is not None:
        if engine_power is None:raise ValueError('propulsion model requires initialized engine-power state')
        retention=1-parameters.full_rudder_speed_loss*abs(rudder)
        engine,formula_travel=(propulsion_solver or advance)(PropulsionState(state.speed_knots,engine_power,engine_previous,engine_downshift,state.engine_cruising,state.engine_rebuilding),
                                     controls.telegraph,parameters.propulsion,dt,1/retention**2)
        speed=engine.speed;engine_power=engine.power;engine_previous=engine.previous_gear;engine_downshift=engine.downshift
    effective_rudder=copysign(abs(rudder)**parameters.rudder_exponent,rudder)
    target_yaw=degrees(speed*parameters.km_per_second_per_knot/parameters.turning_radius_km)*effective_rudder
    yaw=target_yaw+(state.yaw_rate_deg_s-target_yaw)*exp(-dt/parameters.yaw_tau)
    heading=(state.heading_deg+(state.yaw_rate_deg_s+yaw)*.5*dt)%360
    midpoint=state.heading_deg+(state.yaw_rate_deg_s+yaw)*.25*dt
    course=midpoint-(state.yaw_rate_deg_s+yaw)*.5*parameters.course_lag_seconds
    travel=formula_travel if formula_travel is not None else (state.speed_knots+speed)*.5*parameters.km_per_second_per_knot*dt
    return MotionState(state.x+sin(radians(course))*travel,
                       state.north+cos(radians(course))*travel,heading,speed,rudder,yaw,
                       engine_power,engine_previous,engine_downshift,
                       engine_cruising=engine.cruising if parameters.propulsion is not None else state.engine_cruising,
                       engine_rebuilding=engine.rebuilding if parameters.propulsion is not None else state.engine_rebuilding)


def rollout(initial,program,parameters,dt=.25,initial_controls=None,feedback_period=.5,step_function=None,throttle_period=None,initial_input_delay=None):
    if initial_controls is not None and feedback_period<=0:raise ValueError('positive feedback interval required')
    state=initial;elapsed=0;result=[];applied=initial_controls;next_input=throttle_period if throttle_period is not None and applied is not None and program and applied.telegraph!=program[0][0].telegraph else feedback_period
    if initial_input_delay is not None:
        if not 0<=initial_input_delay<=feedback_period:raise ValueError('initial input delay must fit feedback interval')
        next_input=initial_input_delay
    for controls,duration in program:
        if duration<=0:raise ValueError('positive action duration required')
        remaining=duration
        while remaining>1e-9:
            if initial_controls is not None:
                if elapsed>=next_input-1e-9:
                    # Mirror the feedback executor: one telegraph step first,
                    # otherwise one latched rudder step, per confirming frame.
                    if applied.telegraph!=controls.telegraph:
                        applied=Controls(applied.telegraph+(1 if controls.telegraph>applied.telegraph else -1),applied.rudder)
                    elif applied.rudder!=controls.rudder:
                        applied=Controls(applied.telegraph,applied.rudder+(1 if controls.rudder>applied.rudder else -1))
                    next_input=elapsed+(throttle_period if throttle_period is not None and applied.telegraph!=controls.telegraph else feedback_period)
                tick=min(dt,remaining,next_input-elapsed)
            else:
                applied=controls;tick=min(dt,remaining)
            state=step_function(state,applied,tick) if step_function else step(state,applied,parameters,tick)
            elapsed+=tick;remaining-=tick;result.append((elapsed,state))
    return result


class ControlRolloutPlanner:
    def __init__(self,parameters=None,firing_envelope=None,*,cache_motion=True,dynamics=None):
        if dynamics is not None and parameters is not None and parameters!=dynamics.parameters:
            raise ValueError('planner and dynamics must share one parameter profile')
        self.dynamics=dynamics
        self.parameters=dynamics.parameters if dynamics is not None else parameters or MotionParameters();self.firing_envelope=firing_envelope
        self.cache_motion=cache_motion

    @staticmethod
    def _emergency_choice(initial,current_controls,candidates):
        """WP8: every candidate collides. Pick from the escape set instead of braking.

        User rule (2026-12-07): above gear-1 speed the escape is a full-rudder turn, holding
        the current gear or reducing to half speed; an island contact stops the ship anyway,
        so the turn that postpones contact longest buys the most replanning time. Stopping
        or reversing remains the response only in low-speed close quarters.
        """
        from .escape_set import HALF_GEAR,STOP_ESCAPE_MAX_KNOTS
        if abs(initial.speed_knots)<=STOP_ESCAPE_MAX_KNOTS:
            braking=[v for v in candidates if v[1][0][0].telegraph<=0] or candidates
            return min(braking,key=lambda v:(v[4]['speed_knots'],v[1][0][0].telegraph!=0,-v[4]['seconds'],v[0][1:4])),'low_speed_brake'
        gear=max(1,current_controls.telegraph)
        gears={gear,min(gear,HALF_GEAR)}
        def held_turn(v):
            program=v[1];head=program[0][0]
            return abs(head.rudder)==2 and head.telegraph in gears and all(c==head for c,_ in program)
        turns=[v for v in candidates if held_turn(v)]
        if not turns:
            braking=[v for v in candidates if v[1][0][0].telegraph<=0] or candidates
            return min(braking,key=lambda v:(v[4]['speed_knots'],v[1][0][0].telegraph!=0,-v[4]['seconds'],v[0][1:4])),'no_escape_turn_in_domain'
        return max(turns,key=lambda v:(v[4]['seconds'],-v[4]['speed_knots'],-v[0][1],-v[0][2])),'escape_turn'

    def decide(self,initial,current_controls,objective,contacts=(),blocked=None,control_domain=None,torpedoes=(),
               main_window=None,fire_path_clear=None,continuation_program=None,audit_candidates=False):
        if objective is None and not contacts:
            return {'state':'need_tactical_objective','execute':False}
        candidates=[]
        # Exact-value, single-decision caches only. No quantization, fewer
        # candidates, larger integration step, or previous-frame reuse.
        # Mirrored turns can share propulsion even when positions differ.
        cached_propulsion=lru_cache(maxsize=65536)(advance) if self.cache_motion and self.dynamics is None else None
        transition=None
        if self.dynamics is not None:
            transition=lru_cache(maxsize=65536)(self.dynamics.advance) if self.cache_motion else self.dynamics.advance
        elif self.cache_motion:
            transition=lru_cache(maxsize=65536)(lambda state,controls,dt:
                step(state,controls,self.parameters,dt,propulsion_solver=cached_propulsion))
        orientation_choices=defensive_orientations(initial,contacts)
        withdrawing=bool(contacts) and not orientation_choices
        visible_contacts=[c for c in contacts if c.get('currently_visible',True)]
        programs=[]
        for throttle in (-1,0,1,2,3,4):
            for rudder in (-2,-1,0,1,2):
                head=Controls(throttle,rudder)
                if control_domain is not None and head not in control_domain:continue
                batch=[[(head,4),(head,26)],[(head,4),(Controls(0,0),26)]]
                if self.firing_envelope is not None and rudder:
                    # Explicit open/counter-steer/center alternatives; the next
                    # observation still replans rather than blindly replaying them.
                    # Reversing latched rudder takes time; equal opening and
                    # counter-steer durations do not cancel the hull's turn.
                    for opening in (4,6,8):
                        for recovery_extra in (0,4,6):
                            counter=opening+recovery_extra
                            batch.append([(head,opening),(Controls(throttle,-rudder),counter),
                                             (Controls(throttle,0),30-opening-counter)])
                programs.extend(batch)
        if continuation_program is not None:
            carry=list(continuation_program)
            if not carry or any(not isinstance(c,Controls) or not 0<d<=30 for c,d in carry):
                raise ValueError('invalid continuation program')
            total=sum(d for _,d in carry)
            if total>30:raise ValueError('continuation exceeds planning horizon')
            if total<30:carry.append((carry[-1][0],30-total))
            if control_domain is None or all(c in control_domain for c,_ in carry):programs.insert(0,carry)
        for program in programs:
            throttle,rudder=program[0][0].telegraph,program[0][0].rudder
            # Compare holding the control versus an early brake/center maneuver.
            trajectory=rollout(initial,program,self.parameters,initial_controls=current_controls,step_function=transition)
            collision=exposure=unobserved_exposure=torpedo_ship=torpedo_hits=0.0
            first_collision=None
            for elapsed,state in trajectory:
                if blocked and blocked(state.x,state.north):
                    collision+=.25
                    if first_collision is None:first_collision={'seconds':elapsed,'speed_knots':abs(state.speed_knots),'kind':'terrain_prediction'}
                for torpedo in torpedoes:
                    known=torpedo.get('velocity_known',False)
                    tx=torpedo['x']+(torpedo['vx']*elapsed if known else 0)
                    tn=torpedo['north']+(torpedo['vn']*elapsed if known else 0)
                    ax,an=sin(radians(state.heading_deg)),cos(radians(state.heading_deg))
                    dx,dn=tx-state.x,tn-state.north
                    along=max(-.3,min(.3,dx*ax+dn*an))
                    clearance=hypot(dx-along*ax,dn-along*an)
                    uncertainty=torpedo.get('uncertainty_km',.05)+(.01*elapsed if known else min(.4*elapsed,1.))
                    if clearance<.1+uncertainty:torpedo_hits+=.25
                for contact in contacts:
                    region=contact_geometry(state,contact,elapsed)
                    distance=region['nearest_possible_distance_km']
                    if distance<.45:
                        collision+=.25
                        if first_collision is None:first_collision={'seconds':elapsed,'speed_knots':abs(state.speed_knots),
                            'kind':'possible_ship_region_overlap' if region['position_uncertainty_km'] else 'ship_prediction'}
                    broadside=region['worst_axis_angle_degrees']
                    if contact['kind']=='Battleship' and distance<12:
                        value=max(0,(broadside-55)/35)*.25
                        if contact.get('currently_visible') is False:unobserved_exposure+=value
                        else:exposure+=value
                    if contact.get('torpedo_capable') is not False and contact['kind'] in ('Destroyer','Cruiser','Submarine'):
                        torpedo_ship+=max(0,6-distance)*.25
            end=trajectory[-1][1]
            if visible_contacts:
                focus=visible_contacts[0]
                desired=9.5
                target_x=focus['x']+focus.get('vx',0)*trajectory[-1][0]
                target_n=focus['north']+focus.get('vn',0)*trajectory[-1][0]
                # A useful engagement band prevents tiny range/velocity
                # fluctuations from reversing throttle on every frame.
                progress=max(0,abs(hypot(end.x-target_x,end.north-target_n)-desired)-.5)
                if withdrawing:
                    progress=sum(max(0,14-contact_geometry(end,c,30)['nearest_possible_distance_km']) for c in contacts if c['kind']=='Battleship')
            elif contacts:
                # No spotted attack target: do not close on a remembered point
                # to earn range-band utility. Prefer separation from its region.
                progress=sum(max(0,(14 if c['kind']=='Battleship' else 6)-contact_geometry(end,c,30)['nearest_possible_distance_km']) for c in contacts)
            else:
                progress=hypot(end.x-objective[0],end.north-objective[1])
            changes=abs(throttle-current_controls.telegraph)+abs(rudder-current_controls.rudder)
            # No collision response model exists yet. Predictions past
            # contact cannot earn a fictitious firing/positioning reward.
            valid_trajectory=[point for point in trajectory if first_collision is None or point[0]<first_collision['seconds']]
            engagement=evaluate_trajectory(valid_trajectory,contacts,self.firing_envelope) if valid_trajectory else {
                'secondary_nominal_access_fraction':0,'main_horizontal_access_fraction':0,
                'side_exposure_pressure':0,'enemy_pressure':{},'damage_prediction_verified':False,'weapon_release_authorized':False}
            utility=progress+.12*changes
            recovery_missed=0
            if self.firing_envelope is not None:
                utility+=3*engagement['side_exposure_pressure']-.75*engagement['secondary_nominal_access_fraction']
            if main_window is not None:
                window=evaluate_main_window(valid_trajectory,contacts,self.firing_envelope,main_window,fire_path_clear)
                engagement['main_fire_window']=window
                if not main_window.seek_fire:
                    recovery_missed=int(window.get('steering_settled_in_model') is not True)
                # One conditional salvo opportunity, never a per-frame
                # reward for remaining broadside. Recovery must also fit.
                if window['conditional_window_supported'] or (not main_window.seek_fire and window['recovery_confirmed_in_model']):utility-=.75
                elif not main_window.seek_fire and window.get('steering_settled_in_model'):
                    # Lost enemy motion prevents claiming a defensive angle,
                    # but does not erase the own-ship need to stop rotating.
                    utility-=.25
            # Preserve collision/torpedo/currently tracked broadside priorities.
            # A worst-case bearing somewhere in an unseen region is reported and
            # minimized after the explicit own-rudder recovery deadline. It is
            # not an observed broadside state and must not silently postpone it.
            score=(collision,torpedo_hits,exposure,torpedo_ship,recovery_missed,unobserved_exposure,utility)
            candidates.append((score,program,trajectory,engagement,first_collision))
        if not candidates:raise ValueError('empty control domain')
        no_collision_free=all(v[4] is not None for v in candidates)
        emergency=None
        if no_collision_free:
            chosen,emergency=self._emergency_choice(initial,current_controls,candidates)
        else:chosen=min(candidates,key=lambda v:v[0])
        score,program,trajectory,engagement,first_collision=chosen
        admissible=sum(all(v[0][i]==0 for i in (0,1,2,5)) for v in candidates)
        main_supported=sum(v[3].get('main_fire_window',{}).get('conditional_window_supported',False) for v in candidates)
        work={'cache_enabled':self.cache_motion,'cache_scope':'one_decision','exact_state_keys':True}
        if transition and self.cache_motion:
            work['motion_cache']=transition.cache_info()._asdict()
            if cached_propulsion:work['propulsion_cache']=cached_propulsion.cache_info()._asdict()
        if self.dynamics is not None:work['shared_motion_model']=True
        result={'state':'candidate_selected','control':{'telegraph':program[0][0].telegraph,'rudder':program[0][0].rudder},
                'commit_seconds':1.0,'score':score,'predicted_end':trajectory[-1][1].__dict__,
                'tail_controls':program[min(1,len(program)-1)][0].__dict__,'candidate_count':len(candidates),
                'control_transition_model':'one confirmed telegraph/rudder step per 0.5 seconds',
                'risks':{'terrain_or_ship':score[0],'torpedo':score[1],'broadside':score[2]+score[5],
                         'tracked_broadside':score[2],'unobserved_region_broadside':score[5],
                         'recovery_deadline_missed_in_model':bool(score[4])},
                'score_priority':['terrain_or_ship','torpedo','tracked_broadside','near_torpedo_ship',
                                  'own_steering_recovery_deadline','unobserved_region_broadside','position_and_fire_utility'],
                'engagement':engagement,'tactical_mode':(('emergency_escape_turn' if emergency=='escape_turn' else 'emergency_deceleration') if no_collision_free
                                                         else 'withdraw_from_crossfire' if withdrawing else 'engage'),
                'emergency_choice':emergency,
                'defensive_orientation_count':len(orientation_choices),
                'admissible_candidate_count':admissible,
                'conditional_main_window_candidate_count':main_supported,
                'planning_work':work,
                'remembered_threat_ids':[c['id'] for c in contacts if c.get('currently_visible') is False],
                'uncertainty_model':'possible-position disks with provisional speed bounds; not collision/damage probabilities',
                'outcome':'admissible_candidate' if admissible else 'no_admissible_candidate',
                'search_completeness_proven':False,
                'first_predicted_collision':first_collision,
                'physical_prediction_valid_until_seconds':first_collision['seconds'] if first_collision else trajectory[-1][0],
                'program':[{'controls':c.__dict__,'seconds':d} for c,d in program],
                'execute':False,'unverified':['motion outside calibrated maneuvers','weapon/ballistic simulation',
                                            'terrain collision model','enemy maneuver hypotheses']}
        if audit_candidates:
            result['candidate_audit']=[{'score':v[0],'program':[{'controls':c.__dict__,'seconds':d} for c,d in v[1]],
                'steering_settled_in_model':v[3].get('main_fire_window',{}).get('steering_settled_in_model',False)} for v in candidates]
        return result
