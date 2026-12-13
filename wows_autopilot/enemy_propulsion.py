"""Bounded final-shot motion hypotheses; never used by short-period preaim."""
from dataclasses import dataclass,replace
from math import isfinite,sin,cos,degrees
from .propulsion import PropulsionParameters,PropulsionState,advance
from .path_intercept import TargetPath
from .control_rollout import MotionParameters,MotionState,Controls,step as motion_step

@dataclass(frozen=True)
class EnemySteeringHypothesis:
    parameters: MotionParameters
    initial_rudder_fraction: float
    rudder_commands: tuple
    source: str
    parameters_ship_id: int

    def __post_init__(self):
        p=self.parameters
        if type(self.parameters_ship_id) is not int or self.parameters_ship_id<=0:raise ValueError('steering ship identity required')
        if not self.source or not isfinite(self.initial_rudder_fraction) or not -1<=self.initial_rudder_fraction<=1:
            raise ValueError('explicit steering-state hypothesis required')
        if not 0<=p.full_rudder_speed_loss<1 or min(p.rudder_rate_per_second,p.yaw_tau,p.turning_radius_km)<=0:
            raise ValueError('invalid steering response parameters')
        if not self.rudder_commands or self.rudder_commands[0][0]!=0 or len(self.rudder_commands)>8:
            raise ValueError('bounded rudder program must begin at zero')
        times=[t for t,c in self.rudder_commands]
        if any(not isfinite(t) or not 0<=t<=60 for t in times) or any(b<=a for a,b in zip(times,times[1:])):
            raise ValueError('rudder command times must increase')
        if any(c not in (-2,-1,0,1,2) for t,c in self.rudder_commands):raise ValueError('invalid rudder command')

@dataclass(frozen=True)
class EnemyPropulsionHypothesis:
    name: str
    context: str
    source_frame: int
    target_id: int
    parameters: PropulsionParameters
    state: PropulsionState
    commanded_gear: int
    heading_radians: float
    turn_rate_rad_s: float
    parameters_source: str
    state_source: str
    parameters_ship_id: int
    turn_drag_multiplier: float=1.
    boost_expires_in_s: float | None=None
    parameters_after_boost: PropulsionParameters | None=None
    steering: EnemySteeringHypothesis | None=None
    gear_commands: tuple | None=None

    def __post_init__(self):
        if type(self.parameters_ship_id) is not int or self.parameters_ship_id<=0:raise ValueError('propulsion ship identity required')
        if not self.name or not self.parameters_source or not self.state_source:raise ValueError('hypothesis provenance required')
        if self.commanded_gear not in (-1,0,1,2,3,4):raise ValueError('invalid hypothesized gear')
        if not all(isfinite(v) for v in (self.heading_radians,self.turn_rate_rad_s,self.turn_drag_multiplier)) or self.turn_drag_multiplier<1:
            raise ValueError('invalid heading or turn hypothesis')
        if self.boost_expires_in_s is not None and (not isfinite(self.boost_expires_in_s) or self.boost_expires_in_s<0 or self.parameters_after_boost is None):
            raise ValueError('boost expiry needs explicit subsequent parameters')
        if self.steering is not None and self.turn_drag_multiplier!=1:raise ValueError('cannot apply turning drag twice')
        if self.steering is not None and self.steering.parameters_ship_id!=self.parameters_ship_id:
            raise ValueError('steering and propulsion belong to different ships')
        if self.gear_commands is not None:
            if not self.gear_commands or self.gear_commands[0]!=(0,self.commanded_gear) or len(self.gear_commands)>8:
                raise ValueError('bounded throttle program must start with the initial command')
            times=[t for t,g in self.gear_commands]
            if any(not isfinite(t) or not 0<=t<=60 for t in times) or any(b<=a for a,b in zip(times,times[1:])):
                raise ValueError('throttle command times must increase')
            if any(g not in (-1,0,1,2,3,4) for t,g in self.gear_commands):raise ValueError('invalid throttle program')

def rollout(origin_km,hypothesis,horizon_s=15,step_s=.05,*,propulsion_solver=None):
    if len(origin_km)!=2 or not all(isfinite(v) for v in (*origin_km,horizon_s,step_s)) or not 0<horizon_s<=60 or not .01<=step_s<=.25:
        raise ValueError('invalid bounded rollout geometry/time')
    h=hypothesis;state=h.state;x,z=origin_km;t=0.;points=[(0.,x,z)];states=[(0.,state.speed,state.power)]
    steering_states=[];motion=None
    if h.steering is not None:
        motion=MotionState(x,z,degrees(h.heading_radians),state.speed,h.steering.initial_rudder_fraction,
            degrees(h.turn_rate_rad_s),state.power,state.previous_gear,state.downshift)
    while t<horizon_s-1e-9:
        dt=min(step_s,horizon_s-t);parameters=h.parameters
        gear=h.commanded_gear
        if h.gear_commands:
            gear=next(g for stamp,g in reversed(h.gear_commands) if stamp<=t+1e-9)
            future_gears=[stamp for stamp,g in h.gear_commands if stamp>t+1e-9]
            if future_gears:dt=min(dt,min(future_gears)-t)
        if h.boost_expires_in_s is not None:
            if t>=h.boost_expires_in_s-1e-9:parameters=h.parameters_after_boost
            else:dt=min(dt,h.boost_expires_in_s-t)
        # If a boost expires, existing momentum is retained. It is not clipped
        # instantly to the lower unboosted speed limit.
        if h.steering is None:
            state,travel=(propulsion_solver or advance)(state,gear,parameters,dt,h.turn_drag_multiplier)
            heading=h.heading_radians+h.turn_rate_rad_s*(t+dt*.5)
            x+=travel*sin(heading);z+=travel*cos(heading)
        else:
            commands=h.steering.rudder_commands
            command=next(c for stamp,c in reversed(commands) if stamp<=t+1e-9)
            future=[stamp for stamp,c in commands if stamp>t+1e-9]
            if future:dt=min(dt,min(future)-t)
            motion=motion_step(motion,Controls(gear,command),replace(h.steering.parameters,propulsion=parameters),dt,
                               propulsion_solver=propulsion_solver)
            x,z=motion.x,motion.north
            state=PropulsionState(motion.speed_knots,motion.engine_power,motion.engine_previous_gear,motion.engine_downshift)
        t+=dt
        if horizon_s-t<1e-9:t=horizon_s
        if motion is not None:steering_states.append((t,motion.rudder_fraction,motion.yaw_rate_deg_s,motion.heading_deg))
        points.append((t,x,z));states.append((t,state.speed,state.power))
    return {'path':TargetPath(points),'states':states,'hypothesis':h.name,
        'final_propulsion_state':state,
        'state_source':h.state_source,'parameters_source':h.parameters_source,
        'turn_rate_is_constant_hypothesis':h.steering is None,
        'turn_drag_is_approximation':h.turn_drag_multiplier!=1 or h.steering is not None,
        'steering_states':steering_states,'steering_source':h.steering.source if h.steering else None,
        'input_sent':False,'weapon_release_authorized':False}
