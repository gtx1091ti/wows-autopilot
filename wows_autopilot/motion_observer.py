"""Observed kinematics plus continuously propagated hidden engine-power state."""
from collections import deque
from dataclasses import dataclass,replace
from math import atan2,degrees,hypot,isfinite,pi
from .control_rollout import MotionState,Controls,step
from .position_speed import PositionSpeed
from .sampled_speed import estimate, blend_speed, spool_adjustment, PowerResidual
from .world_state import own_navigation_position

@dataclass(frozen=True)
class MotionSample:
    session: str
    battle_serial: int
    sequence: int
    game_clock: float
    state: MotionState
    controls: Controls
    marker_step_deg: float | None = None
    sampled_speed_delta: float = 0.
    sampled_power_delta: float = 0.
    residual_power_delta: float = 0.

    def for_world(self,world):
        if ((world.source_session,world.battle_serial,world.sequence,world.game_clock)!=(
                self.session,self.battle_serial,self.sequence,self.game_clock) or
                self.controls!=Controls(world.telegraph,world.rudder_command)):
            raise ValueError('motion sample does not belong to tactical observation')
        return self.state,self.controls


def align_yaw_rate(previous, sample, model):
    """Blend the lagging marker derivative with one causal model step.

    Preserve the observed rudder, heading, hidden power and speed, and
    don't feed a corrected yaw back into the next independent sample.
    """
    dt=sample.game_clock-previous.game_clock
    a,b=previous.state,sample.state
    if ((previous.session,previous.battle_serial,previous.sequence+1)!=
            (sample.session,sample.battle_serial,sample.sequence) or
            not .1<=dt<=.8 or min(a.speed_knots,b.speed_knots)<5 or
            a.obstructed or b.obstructed or a.engine_power is None):
        return sample
    expected=model.advance(a,previous.controls,dt)
    yaw=expected.yaw_rate_deg_s
    if not isfinite(yaw) or abs(yaw)>10 or abs(yaw-b.yaw_rate_deg_s)>6:
        return sample
    return replace(sample,state=replace(b,yaw_rate_deg_s=(yaw+b.yaw_rate_deg_s)*.5))


def marker_turn_step(previous, current, model):
    """One interval only, from an unchanged marker and independent native travel."""
    if not previous or model is None:return None
    last,marker,raw_heading=previous
    sample,latest,heading=current
    dt=sample.game_clock-last.game_clock
    if ((last.session,last.battle_serial,last.sequence+1)!=(sample.session,sample.battle_serial,sample.sequence)
            or not 0<dt<=.8 or marker!=latest or raw_heading!=heading
            or last.marker_step_deg is not None
            or last.state.obstructed or sample.state.obstructed
            or min(last.state.speed_knots,sample.state.speed_knots)<5
            or hypot(sample.state.x-last.state.x,sample.state.north-last.state.north)<.005):
        return None
    predicted=model.advance(last.state,last.controls,dt)
    turn=(predicted.heading_deg-last.state.heading_deg+180)%360-180
    return turn if isfinite(turn) and abs(turn)<=min(5.,8*dt) else None


def align_repeated_marker(samples,state):
    """Bound a stale map orientation with independent native motion.

    Each sample holds clock, native metric position, map marker, heading,
    forward speed and modelled slip. The heading of each displacement is
    measured at the segment midpoint. Course plus slip estimates bow heading.
    """
    if len(samples)<4 or state.obstructed or state.speed_knots<5:
        return state
    if samples[-1][2:4]!=samples[-2][2:4]:
        return state
    headings=[]
    for left,right in zip(samples,samples[1:]):
        if not 0<right[0]-left[0]<=.8 or left[4]<3:
            return state
        east=right[1][0]-left[1][0]
        north=right[1][1]-left[1][1]
        if hypot(east,north)<.005:
            return state
        bow=degrees(atan2(east,north))+(left[5]+right[5])*.5
        headings.append(((left[0]+right[0])*.5,(bow-state.heading_deg+180)%360-180))
    rate=(headings[-1][1]-headings[0][1])/(headings[-1][0]-headings[0][0])
    offset=headings[-1][1]+rate*(samples[-1][0]-headings[-1][0])
    if not isfinite(rate) or not isfinite(offset) or abs(rate)>8 or abs(offset)>5:
        return state
    return replace(state,heading_deg=(state.heading_deg+.5*offset)%360,
                   yaw_rate_deg_s=(state.yaw_rate_deg_s+rate)*.5)


def forecast_power(model, previous, world, state, controls):
    """Estimate transient thrust for this forecast only, never for engine history."""
    if previous is None or model is None:
        return state
    seq, stamp, prior, order, hud = previous
    dt = world.game_clock - stamp
    if (seq + 1 != world.sequence or not .3 < dt < .8 or order != controls
            or controls.telegraph <= 0 or state.engine_cruising or prior.engine_cruising
            or state.obstructed or prior.obstructed or min(state.n_points, prior.n_points) < 5
            or state.engine_power is None or state.engine_power <= 0):
        return state
    p = model.parameters.propulsion
    if (p is None or min(prior.speed_knots, state.speed_knots) <= p.boost_limit_forward + 1
            or not all(isfinite(v) for v in (hud, world.speed_knots, prior.speed_knots, state.speed_knots))
            or max(abs(hud-prior.speed_knots), abs(world.speed_knots-state.speed_knots)) > 2):
        return state
    predicted = prior
    remaining = dt
    while remaining > 1e-9:
        tick = min(.25, remaining)
        predicted = model.advance(predicted, controls, tick)
        remaining -= tick
    speed_change = predicted.speed_knots - prior.speed_knots
    native_error = state.speed_knots - predicted.speed_knots
    hud_error = world.speed_knots - hud - speed_change
    if native_error * hud_error <= 0:
        return state
    # Take half the smaller corroborated acceleration residual. Bound correction
    # by ship-specific power and respect the reduced cap during a downshift.
    cap = p.power_forward * ((controls.telegraph/4)**2 if state.engine_downshift else 1)
    delta = .5 * min(abs(native_error)/dt, abs(hud_error)/dt, cap*.25)
    adjusted = state.engine_power + (delta if native_error > 0 else -delta)
    return replace(state, engine_power=max(0., min(cap, adjusted)))


class MotionObserver:
    _forecast_power = staticmethod(forecast_power)

    def __init__(self,parameters,width,height,*,allow_moving_start=False,dynamics=None):
        self.parameters=parameters;self.width=width;self.height=height
        self.fleet_models=None
        if dynamics is not None and dynamics.parameters!=parameters:raise ValueError('observer/model parameters differ')
        self.dynamics=dynamics
        self.allow_moving_start=allow_moving_start
        self.previous=None;self.history=deque();self.context=None
        self._power_anchor=None
        self.power_residual=PowerResidual()
        self.native_turn_samples=deque(maxlen=5)
        self.position_speed=PositionSpeed()
        self._marker_anchor=None
        self._last_marker=None
        self._yaw_anchor=None

    def sample(self,world):
        state,controls=self.update(world)
        sample=MotionSample(world.source_session,world.battle_serial,world.sequence,world.game_clock,state,controls,
                            sampled_speed_delta=state.speed_knots-self.position_speed.speed_knots,
                            sampled_power_delta=self.sampled_power_delta,
                            residual_power_delta=self.residual_power_delta)
        own=next(s for s in world.ships if s.own)
        source=own_navigation_position(world,own,self.width,self.height)[2] if self.dynamics else None
        structural=bool(getattr(self.dynamics,'kinematics',{}).get('fleet_response'))
        if source!='native_affine' and not (structural and source=='native_settled'):
            self._marker_anchor=None
            self._last_marker=None
            self._yaw_anchor=None
            return sample
        previous=self._yaw_anchor
        self._yaw_anchor=(self.dynamics,sample)
        if structural and previous and previous[0] is self.dynamics and not world.jammed_axes:
            sample=align_yaw_rate(previous[1],sample,self.dynamics)
        obs=(sample,own.map_xy,own.heading_degrees)
        turn=marker_turn_step(self._marker_anchor,obs,self.dynamics)
        self._marker_anchor=obs if self._last_marker!=obs[1:] else None
        self._last_marker=obs[1:]
        if turn is None:return sample
        return replace(sample,state=replace(state,heading_deg=(own.heading_degrees+turn)%360),marker_step_deg=turn)

    def update(self,world):
        if self.fleet_models is not None:
            current=self.fleet_models.for_world(world)[0]
            if current is not self.dynamics:
                if self.previous:
                    t,state,controls=self.previous
                    prior=self.parameters.propulsion
                    following=current.parameters.propulsion
                    field='power_forward' if state.engine_power>=0 else 'power_reverse'
                    fraction=state.engine_power/getattr(prior,field)
                    self.previous=(t,replace(state,engine_power=fraction*getattr(following,field)),controls)
                self.dynamics=current
                self.parameters=current.parameters
                self._power_anchor=None
                self.power_residual=PowerResidual()
        key=(world.source_session,world.battle_serial,world.map_name)
        if key!=self.context:
            self._marker_anchor=None
            self._last_marker=None
            self._yaw_anchor=None
            self.previous=None;self.history.clear();self.context=key
            self._power_anchor=None
            self.power_residual=PowerResidual()
            self.native_turn_samples.clear()
            self.position_speed=PositionSpeed()
        own=next(s for s in world.ships if s.own);current=Controls(world.telegraph,world.rudder_command)
        if own.map_xy is None or own.metric_xz_km is None or own.heading_degrees is None:raise ValueError('missing motion observation')
        engine=None
        if self.previous:
            old_clock,old_state,old_controls=self.previous;elapsed=world.game_clock-old_clock
            if elapsed<=0:raise ValueError('motion observation clock did not advance')
            engine=old_state
            if elapsed>1.5:
                # No integration across missing commands. Anchor the new
                # estimate to observed speed, and learn yaw from subsequent poses.
                self.history.clear()
                engine=replace(old_state,speed_knots=world.speed_knots,engine_power=0.,
                               engine_previous_gear=current.telegraph,engine_downshift=False,
                               engine_cruising=False,engine_rebuilding=False,course_slip_deg=0.,turn_drag_fraction=0.)
                elapsed=0.
            while elapsed>1e-9:
                tick=min(.25,elapsed)
                engine=self.dynamics.advance(engine,old_controls,tick) if self.dynamics is not None else step(engine,old_controls,self.parameters,tick)
                elapsed-=tick
        elif not self.allow_moving_start and (current!=Controls(0,0) or abs(world.speed_knots)>.05):
            raise ValueError('initialize engine observer while stopped and neutral')
        self.history.append((world.game_clock,own.metric_xz_km,own.heading_degrees))
        while len(self.history)>2 and world.game_clock-self.history[1][0]>=1.5:self.history.popleft()
        speed=self.position_speed.update(world.game_clock,own.metric_xz_km,own.heading_degrees,
                                         self.parameters.km_per_second_per_knot,world.speed_knots,current.telegraph)
        oldest=self.history[0];dt=world.game_clock-oldest[0];yaw=0.0
        if dt>0:
            yaw=((own.heading_degrees-oldest[2]+180)%360-180)/dt
        x,north,_=own_navigation_position(world,own,self.width,self.height)
        state=MotionState(x,north,
                          own.heading_degrees,speed,world.rudder_radians/(pi*self.parameters.max_rudder_angle_deg/180),yaw,
                          engine.engine_power if engine else 0,
                          engine.engine_previous_gear if engine else 0,
                          engine.engine_downshift if engine else False,
                          course_slip_deg=engine.course_slip_deg if engine else 0.,
                          turn_drag_fraction=engine.turn_drag_fraction if engine else 0.,
                          engine_cruising=engine.engine_cruising if engine else False,
                          engine_rebuilding=engine.engine_rebuilding if engine else False,
                          speed_source=self.position_speed.speed_source,n_points=self.position_speed.n_points,obstructed=self.position_speed.obstructed,
                          contact_velocity=self.position_speed.contact_velocity)
        # Propagate the longitudinal model's own continuous speed/power history.
        # Correct pose/rudder from observations, without overwriting hidden
        # propulsion dynamics with every noisy finite-difference measurement.
        self.sampled_power_delta=0.
        prior_anchor=self._power_anchor
        carried=replace(state,speed_knots=engine.speed_knots if engine else world.speed_knots)
        self.previous=(world.game_clock,carried,current)
        if self.dynamics is not None and getattr(own,'native_xz',None) is not None:
            raw = state
            state = self._forecast_power(self.dynamics, self._power_anchor, world, raw, current)
            self._power_anchor = (world.sequence, world.game_clock, raw, current, world.speed_knots)
        else:
            self._power_anchor = None
        # Never feed a corrected marker back as an independent observation.
        drift=self.native_turn_samples
        if self.dynamics is None or getattr(own,'native_xz',None) is None or state.obstructed:
            drift.clear()
        else:
            if drift and world.game_clock-drift[-1][0]>.8:
                drift.clear()
            drift.append((world.game_clock,own.metric_xz_km,own.map_xy,own.heading_degrees,
                          state.speed_knots,state.course_slip_deg))
            state=align_repeated_marker(tuple(drift),state)
        self.residual_power_delta=0.
        samples=getattr(world,'native_position_samples',())
        if (samples and self.dynamics is not None and getattr(own,'native_xz',None) is not None
                and not getattr(world,'jammed_axes',None) and not getattr(world,'collision_warning_level',None)):
            fast=estimate(samples,world.game_clock,world.native_unit_km,state.heading_deg,
                          self.parameters.km_per_second_per_knot)
            speed=blend_speed(state,current,fast,self.parameters)
            if speed!=state.speed_knots:
                state=replace(state,speed_knots=speed)
            if prior_anchor is not None and prior_anchor[0]+1==world.sequence:
                delta=spool_adjustment(state,current,fast,self.parameters,world.game_clock-prior_anchor[1])
                if delta:
                    state=replace(state,engine_power=state.engine_power+delta)
                    self.sampled_power_delta=delta
            residual=self.power_residual.observe(self.dynamics,state,current,world.sequence,
                world.game_clock,self.position_speed.speed_knots,samples,world.native_unit_km)
            if residual:
                self.residual_power_delta=residual
                state=replace(state,engine_power=state.engine_power+residual)
        else:
            self.power_residual=PowerResidual()
        # The continuously propagated observer is already rebound from the
        # next live frame. Attach the timer only to the forecast copy.
        if getattr(self.dynamics,'after_boost',None) is not None:
            from .fleet_motion import boost_remaining
            timer=boost_remaining(getattr(world,'consumables',()),world.game_clock,
                                  getattr(self.dynamics,'active_booster_icon',None))
            state=replace(state,boost_remaining_s=timer)
        return state,current
