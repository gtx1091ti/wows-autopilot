"""Stateless ship-motion prediction shared by steering and tactical planners.

No target selection, heading-goal state, or native input authority lives here.
The configured profile and empirical terms are fixed for a model instance.
"""
from dataclasses import replace
from math import copysign,cos,degrees,exp,pi,sin
from types import MappingProxyType
from .control_rollout import step,gear_limited_turn_drag
from .propulsion import advance as advance_propulsion


def turn_drag_target(rudder, speed_fraction, exponent, width):
    """Finite slope near neutral at high speed, with the calibrated full-helm loss."""
    legacy=rudder**exponent
    if not width or speed_fraction<=.75 or not 0.<rudder<1.:
        return legacy
    width2=width*width
    # The multiplier pins f(1)=1 and f'(1)=0. The normalized speed blend
    # keeps the former low-speed estimate through the third detent.
    slope=(exponent+width2)/(1+width2)
    smooth=rudder*((1+width2)/(rudder*rudder+width2))**((1-exponent)*.5)
    smooth*=1+slope*rudder*rudder*(1-rudder)
    blend=min(1.,(speed_fraction-.75)/.15)
    return legacy+blend*(smooth-legacy)


class ShipMotionModel:
    def __init__(self,parameters,kinematics=None):
        self.parameters=parameters
        self.after_boost=None
        self.kinematics=MappingProxyType(dict(kinematics or {}))

    def alternative_platform(self,controls,nominal_endpoint_kn):
        if (getattr(self,'identity',None) or {}).get('basis') in ('resource_motion_prior','structural_fleet_response'):return None
        if abs(controls.rudder)!=2:return None
        if controls.telegraph==2:return (2,15.75,1.0)
        if controls.telegraph==3:
            return max(((3,21.30,.945),(3,25.77,.968)),key=lambda p:abs(p[1]-nominal_endpoint_kn))
        return None

    def advance(self,state,controls,dt,platform=None):
        remaining=state.boost_remaining_s
        if remaining is not None and self.after_boost is not None:
            if not 0<dt<=1 or not 0<=remaining<float('inf'):
                raise ValueError('invalid boost integration interval')
            if remaining<=dt:
                after=self.after_boost
                if remaining==0:
                    return after.advance(state,controls,dt,platform)
                middle=self.advance(replace(state,boost_remaining_s=None),controls,remaining,platform)
                field='power_forward' if middle.engine_power>=0 else 'power_reverse'
                ratio=getattr(after.parameters.propulsion,field)/getattr(self.parameters.propulsion,field)
                middle=replace(middle,engine_power=middle.engine_power*ratio,boost_remaining_s=0.)
                return after.advance(middle,controls,dt-remaining,platform) if dt-remaining>1e-9 else middle
            remaining-=dt
        p=self.parameters;k=self.kinematics or {};solver=None;drag_fraction=state.turn_drag_fraction
        if k.get('turn_drag_tau_s'):
            maximum=p.rudder_rate_per_second*dt
            next_r=state.rudder_fraction+max(-maximum,min(maximum,controls.rudder/2-state.rudder_fraction))
            fraction=min(1.,abs((state.rudder_fraction+next_r)*.5))
            width=k.get('regularized_turn_drag')
            desired=(turn_drag_target(fraction,abs(state.speed_knots)/p.propulsion.max_forward,
                                     k['turn_drag_exponent'],width) if width else fraction**k['turn_drag_exponent'])
            drag_fraction=desired+(state.turn_drag_fraction-desired)*exp(-dt/k['turn_drag_tau_s'])
            loss=k.get('full_ahead_turn_drag_loss',k['turn_drag_loss']) if controls.telegraph==4 else k['turn_drag_loss']
            retention=1-loss*(state.turn_drag_fraction+drag_fraction)*.5
            def solver(initial,gear,parameters,duration,_multiplier):
                cap_mode=k.get('turn_drag_gear_cap') and gear>0
                multiplier=gear_limited_turn_drag(gear,retention) if cap_mode else 1/retention**2
                compensation=k.get('cruise_turn_compensation')
                return advance_propulsion(initial,gear,parameters,duration,multiplier,
                                          cruise_turn_compensation=0. if cap_mode and compensation is not None else compensation,
                                          braking_turn_drag_fraction=k.get('braking_turn_drag_fraction',1.),
                                          allow_turn_cruise_snap=k.get('allow_turn_cruise_snap',True),
                                          require_balanced_cruise_snap=k.get('require_balanced_cruise_snap',False),
                                          preserve_power_reversal=k.get('preserve_power_reversal',False),
                                          downshift_from_speed=k.get('downshift_from_speed',False),
                                          brake_release_fraction=k.get('brake_release_fraction',0.))
        nxt=step(state,controls,p,dt,propulsion_solver=solver)
        alternate=platform is not None and controls.telegraph==platform[0] and abs(controls.rudder)==2
        if alternate:
            target_speed=platform[1]
            tau=p.acceleration_tau if state.speed_knots<target_speed else p.braking_tau
            converged=target_speed+(state.speed_knots-target_speed)*exp(-dt/tau)
            fraction=abs((state.rudder_fraction+nxt.rudder_fraction)*.5)
            nxt=replace(nxt,speed_knots=nxt.speed_knots+fraction*(converged-nxt.speed_knots))
        speed=(state.speed_knots+nxt.speed_knots)*.5
        rudder=(state.rudder_fraction+nxt.rudder_fraction)*.5
        exponent=k.get('rudder_exponent_at_full_speed',p.rudder_exponent)+k.get('additional_low_speed_exponent',0)*(1-min(abs(speed)/k.get('normalization_speed_knots',p.equilibrium_knots[-1]),1))
        scale=k.get('km_per_second_per_knot',p.km_per_second_per_knot)
        radius=k.get('turning_radius_km',p.turning_radius_km);tau=k.get('yaw_tau_s',p.yaw_tau)
        if alternate:radius=platform[2]
        target_yaw=degrees(speed*scale/radius)*copysign(abs(rudder)**exponent,rudder)
        shape=k.get('fleet_response')
        if shape:
            u=min(1.6,abs(speed)/shape['reference_speed'])
            gain=min(1.,u/.60)**shape['low_power']*(shape['peak']-shape['drop']/(1+exp((.785-u)*20)))
            # At high inflow a partial rudder retains more yaw authority
            # than linear scaling of the saturated full helm would predict.
            fraction=abs(rudder)
            amount=1/(1+exp((.69-u)*19))
            target_yaw*=gain*(1+(1-fraction)*(shape['partial_gain']+.13*amount))
            full=shape['drift_deg']/(1+exp((shape['drift_center']-u)*shape['drift_slope']))+3.065104*u**1.016968
            response=shape.get('transient',0.)
            drift_limit=full*min(1.,u/.25)*(1+.0284*response)
            if response:
                target_yaw*=1-response*(.0802*(1-fraction)+.0461/(1+exp((.81-u)*20)))
                transient=max(-.6,min(.6,rudder-state.course_slip_deg/max(degrees(.05),drift_limit)))
                target_yaw+=degrees(speed*scale/radius)*shape['feedback']*transient*min(1.,u/.68)
        if k.get('yaw_gain_saturation_knots'):
            target_yaw*=min(1.,abs(speed)/k['yaw_gain_saturation_knots'])**k['low_speed_yaw_power']
        yaw=target_yaw+(state.yaw_rate_deg_s-target_yaw)*exp(-dt/tau)
        average=(state.yaw_rate_deg_s+yaw)*.5
        h=state.heading_deg+average*dt
        slip=average*k.get('course_lag_s',p.course_lag_seconds)
        next_slip=slip
        if k.get('course_slip_tau_s'):
            if shape:
                desired_slip=drift_limit*rudder
            else:
                lag=k['course_lag_base_s']+k['course_lag_at_30kn_s']*(abs(speed)/30.)**k['course_lag_speed_power']
                desired_slip=average*lag
            next_slip=desired_slip+(state.course_slip_deg-desired_slip)*exp(-dt/k['course_slip_tau_s'])
            slip=(state.course_slip_deg+next_slip)*.5
        course=state.heading_deg+average*dt*.5-slip
        travel=speed*scale*dt
        return replace(nxt,x=state.x+sin(course*pi/180)*travel,north=state.north+cos(course*pi/180)*travel,
                       heading_deg=h%360,yaw_rate_deg_s=yaw,course_slip_deg=next_slip,turn_drag_fraction=drag_fraction,
                       boost_remaining_s=remaining)

