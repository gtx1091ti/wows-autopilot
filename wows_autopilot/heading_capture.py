"""Predictive heading capture: build yaw, center early, then trim if needed.

Pure decision/model code. No input authority. Neutral-return prediction includes
rudder travel, current yaw, speed response and discrete command latency.
"""
from math import isfinite,copysign

from .control_rollout import Controls
from .motion_dynamics import ShipMotionModel


def signed(angle):return (angle+180)%360-180


class HeadingCaptureController:
    def __init__(self,parameters,*,kinematics=None,tolerance_deg=1.,input_delay_s=.12,command_interval_s=.5):
        if not .1<=tolerance_deg<=5 or not 0<=input_delay_s<=1 or not 0<command_interval_s<=2:
            raise ValueError('bounded heading-control tolerances required')
        self.motion=ShipMotionModel(parameters,kinematics)
        self.parameters=self.motion.parameters;self.kinematics=self.motion.kinematics
        self.tolerance=tolerance_deg;self.input_delay=input_delay_s;self.command_interval=command_interval_s
        self.target=None;self.phase='idle';self.direction=1;self.transitions=[]
        self.last_heading=None;self.remaining_error=None

    def set_target(self,heading_deg,current_heading):
        if not all(isfinite(v) for v in (heading_deg,current_heading)):raise ValueError('finite headings required')
        self.target=heading_deg%360;self.phase='turn'
        delta=signed(self.target-current_heading)
        # At exactly half a turn both routes are equally short. Preserve the
        # caller's requested sign instead of silently mapping +180 to -180.
        if abs(abs(delta)-180.)<1e-7:delta=copysign(180.,heading_deg-current_heading)
        self.direction=1 if delta>=0 else -1
        self.last_heading=current_heading;self.remaining_error=delta
        self.transitions=[]

    def advance(self,state,controls,dt):
        return self.motion.advance(state,controls,dt)

    def neutral_prediction(self,state,current):
        p=self.parameters;k=self.kinematics or {};tau=k.get('yaw_tau_s',p.yaw_tau)
        horizon=min(30.,max(15.,abs(state.rudder_fraction)/p.rudder_rate_per_second+6*tau+2))
        now=0.;next_command=self.input_delay;s=state;applied=current;turned=0.
        while now<horizon-1e-9:
            if now>=next_command-1e-9:
                r=applied.rudder
                applied=Controls(applied.telegraph,r-(1 if r>0 else -1) if r else 0)
                next_command=now+self.command_interval
            dt=min(.1,horizon-now,next_command-now)
            nxt=self.advance(s,applied,dt);turned+=signed(nxt.heading_deg-s.heading_deg);s=nxt;now+=dt
        return {'turn_deg':turned,'final_heading_deg':s.heading_deg,'final_yaw_deg_s':s.yaw_rate_deg_s,
                'horizon_s':horizon,'speed_changes_modelled':True,'discrete_rudder_return_modelled':True}

    def delayed_neutral_prediction(self,state,current,wanted):
        """One more actuator interval toward wanted, followed by neutral return."""
        now=0.;state_now=state;applied=current;turned=0.;sent=False
        while now<self.command_interval-1e-9:
            if not sent and now>=self.input_delay-1e-9:
                r=applied.rudder
                applied=Controls(applied.telegraph,r+(1 if wanted>r else -1) if wanted!=r else r)
                sent=True
            dt=min(.1,self.command_interval-now)
            if not sent and self.input_delay>now:dt=min(dt,self.input_delay-now)
            nxt=self.advance(state_now,applied,dt);turned+=signed(nxt.heading_deg-state_now.heading_deg);state_now=nxt;now+=dt
        after=self.neutral_prediction(state_now,applied)
        return {**after,'turn_deg':turned+after['turn_deg'],'horizon_s':self.command_interval+after['horizon_s']}

    def update(self,state,current,now):
        if self.target is None:raise ValueError('a target heading must be set')
        # Unwrap measured motion from the original command. A small initial
        # wrong-way yaw must not flip a 180-degree request across the branch cut.
        self.remaining_error-=signed(state.heading_deg-self.last_heading)
        self.last_heading=state.heading_deg
        error=self.remaining_error;forecast=self.neutral_prediction(state,current)
        before=self.phase
        quiet=abs(state.rudder_fraction)<.025 and abs(state.yaw_rate_deg_s)<.12
        if self.phase=='settled' and abs(error)>self.tolerance*1.5:
            self.phase='trim';self.direction=1 if error>=0 else -1
        speed_sign=-1 if state.speed_knots<-.5 or abs(state.speed_knots)<=.5 and current.telegraph<0 else 1
        delayed=None
        if self.phase in ('turn','trim'):
            wanted=self.direction*speed_sign*(1 if self.phase=='trim' else 2)
            delayed=self.delayed_neutral_prediction(state,current,wanted)
            remaining=self.direction*(error-forecast['turn_deg'])
            next_remaining=self.direction*(error-delayed['turn_deg'])
            # Compare discrete feasible return times instead of adding an
            # arbitrary early-return margin on top of modeled input latency.
            def cost(residual):return residual**2*(1.5 if residual<0 else 1.)
            reversing=self.direction*state.yaw_rate_deg_s<-.12 and self.direction*error>self.tolerance
            if not reversing and (remaining<=0 or cost(remaining)<=cost(next_remaining)):
                self.phase='center'
        if self.phase=='center' and quiet:
            if abs(error)<=self.tolerance:self.phase='settled'
            else:self.phase='trim';self.direction=1 if error>=0 else -1
        rudder=0 if self.phase in ('center','settled') else self.direction*speed_sign*(1 if self.phase=='trim' else 2)
        if before!=self.phase:self.transitions.append({'at':now,'phase':self.phase,'error_deg':error,
                                                     'predicted_neutral_turn_deg':forecast['turn_deg']})
        return {'target_heading_deg':self.target,'error_deg':error,'phase':self.phase,'rudder_command':rudder,
                'neutral_prediction':forecast,'delayed_neutral_prediction':delayed,'settled':self.phase=='settled' and quiet,
                'needs_motion':abs(state.speed_knots)<.5 and abs(error)>self.tolerance,
                'execute':False,'forecast_is_not_observation':True}
