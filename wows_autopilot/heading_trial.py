"""Training-only heading capture schedule and causal own-motion observation."""
from dataclasses import replace
from math import degrees,hypot,pi

from .control_rollout import Controls,MotionState,step
from .heading_capture import HeadingCaptureController,signed
from .position_speed import PositionSpeed


class HeadingTrial:
    CASES=((1,30.),(2,-60.),(4,90.))
    def __init__(self,parameters,kinematics,*,cases=None,interruptions=None):
        self.cases=tuple(cases) if cases is not None else self.CASES
        if not self.cases or any(g not in (-1,1,2,3,4) or not 0<abs(d)<=180 for g,d in self.cases):
            raise ValueError('bounded moving heading cases required')
        self.parameters=parameters;self.controller=HeadingCaptureController(parameters,kinematics=kinematics)
        self.index=0;self.mode='warmup';self.entered=None;self.capture_started=None
        self.history=[];self.carried=None;self.previous_clock=None;self.previous_controls=None
        self.position_speed=PositionSpeed()
        self.origin=None;self.last_heading=None;self.travel=0.;self.quiet_since=None;self.quiet_heading=None
        self.peak_overshoot=0.;self.results=[];self.events=[];self.center_fraction=None
        self.interruptions=dict(interruptions or {});self.interrupted=set();self.request_id=0;self.active_delta=None
        self.wrong_way=0.;self.initial_yaw=0.
        self.control_receipts=[]
        self.capture_timeout=150.;self.warmup_timeout=120.
        if any(i not in range(len(self.cases)) or not 0<seconds<60 or not 0<abs(delta)<=180
               for i,(seconds,delta) in self.interruptions.items()):raise ValueError('invalid bounded target interruption')

    def note_control(self,game_clock,controls):
        if self.previous_clock is None or game_clock<self.previous_clock:
            raise ValueError('control receipt precedes current observation')
        if self.control_receipts and game_clock<self.control_receipts[-1][0]:raise ValueError('out-of-order control receipt')
        self.control_receipts.append((game_clock,controls))

    def begin_capture(self,heading,delta,now,gear,yaw):
        self.controller.set_target(heading+delta,heading);self.request_id+=1
        self.mode='capture';self.capture_started=now;self.last_heading=heading;self.active_delta=delta
        self.travel=0.;self.peak_overshoot=0.;self.center_fraction=None;self.quiet_since=None;self.wrong_way=0.;self.initial_yaw=yaw
        k=self.controller.kinematics or {};speed=abs(self.parameters.equilibrium_knots[gear+1])
        rate=degrees(speed*k.get('km_per_second_per_knot',self.parameters.km_per_second_per_knot)/k.get('turning_radius_km',self.parameters.turning_radius_km))
        if k.get('yaw_gain_saturation_knots'):rate*=min(1.,speed/k['yaw_gain_saturation_knots'])**k['low_speed_yaw_power']
        rudder_time=1/self.parameters.rudder_rate_per_second
        self.capture_timeout=min(360.,max(90.,(abs(delta)+abs(yaw)*2*rudder_time)/max(.25,rate*.65)+4*rudder_time+20))
        self.events.append({'kind':'heading_goal_started','case':self.index,'request_id':self.request_id,
                            'game_clock':now,'gear':gear,'delta_deg':delta,'start_heading_deg':heading,
                            'target_heading_deg':self.controller.target,'initial_yaw_deg_s':yaw,
                            'capture_timeout_s':self.capture_timeout,'timeout_uses_speed_and_rudder_response':True})

    def observe(self,world,own):
        if own.native_xz is None:raise ValueError('direct own position required for heading calibration')
        if self.origin is None:
            self.origin=(own.map_xy[0]*world.map_width_km-own.native_xz[0]*.03,
                         (1-own.map_xy[1])*world.map_height_km-own.native_xz[1]*.03)
        x=own.native_xz[0]*.03+self.origin[0];n=own.native_xz[1]*.03+self.origin[1]
        if hypot(x-own.map_xy[0]*world.map_width_km,n-(1-own.map_xy[1])*world.map_height_km)>.075:
            raise ValueError('native/map observation correspondence changed')
        clock=world.game_clock;controls=Controls(world.telegraph,world.rudder_command)
        if self.carried is None:
            self.carried=MotionState(x,n,own.heading_degrees,world.speed_knots,world.rudder_radians/(pi*self.parameters.max_rudder_angle_deg/180),0.,0.)
        else:
            remaining=clock-self.previous_clock
            if not 0<remaining<=1.5:raise ValueError('heading trial observation gap')
            cursor=self.previous_clock;applied=self.previous_controls
            events=[r for r in self.control_receipts if r[0]<=clock]
            self.control_receipts=[r for r in self.control_receipts if r[0]>clock]
            for at,next_controls in events+[(clock,controls)]:
                duration=at-cursor
                while duration>1e-8:
                    dt=min(.1,duration);self.carried=self.controller.advance(self.carried,applied,dt);duration-=dt
                cursor=at;applied=next_controls
        self.history.append((clock,x,n,own.heading_degrees))
        while len(self.history)>2 and clock-self.history[1][0]>1.:self.history.pop(0)
        speed=self.position_speed.update(clock,(x,n),own.heading_degrees,
                                         self.parameters.km_per_second_per_knot,world.speed_knots,controls.telegraph)
        yaw=self.carried.yaw_rate_deg_s
        old=self.history[0];dt=clock-old[0]
        if dt>0:
            measured_yaw=signed(own.heading_degrees-old[3])/dt
            yaw=.25*measured_yaw+.75*yaw
        observed=replace(self.carried,x=x,north=n,heading_deg=own.heading_degrees,speed_knots=speed,
                         speed_source=self.position_speed.speed_source,n_points=self.position_speed.n_points,obstructed=self.position_speed.obstructed,
                         rudder_fraction=world.rudder_radians/(pi*self.parameters.max_rudder_angle_deg/180),yaw_rate_deg_s=yaw)
        self.carried=replace(observed,speed_knots=self.carried.speed_knots)
        self.previous_clock=clock;self.previous_controls=controls
        return observed,controls

    def update(self,world,own,frame=None):
        state,current=self.observe(world,own);now=world.game_clock
        if self.index>=len(self.cases):return 'stop',Controls(0,0),{'cases_complete':True}
        gear,delta=self.cases[self.index]
        if self.entered is None:self.entered=now
        if self.mode=='warmup':
            target_speed=self.parameters.equilibrium_knots[gear+1]
            if now-self.entered>self.warmup_timeout:raise RuntimeError('heading trial speed preparation timed out')
            if (now-self.entered>=15 and current==Controls(gear,0) and state.speed_source=='five_point' and abs(state.speed_knots-target_speed)<1. and
                    abs(state.yaw_rate_deg_s)<.12 and abs(state.rudder_fraction)<.025):
                self.begin_capture(own.heading_degrees,delta,now,gear,state.yaw_rate_deg_s)
            else:return 'heading_warmup',Controls(gear,0),{'case':self.index,'target_speed_knots':target_speed}
        interruption=self.interruptions.get(self.index)
        if interruption and self.index not in self.interrupted and now-self.capture_started>=interruption[0]:
            self.events.append({'kind':'heading_goal_superseded','case':self.index,'request_id':self.request_id,
                                'game_clock':now,'old_target_heading_deg':self.controller.target,
                                'actual_heading_deg':own.heading_degrees,'yaw_deg_s':state.yaw_rate_deg_s})
            self.interrupted.add(self.index)
            self.begin_capture(own.heading_degrees,interruption[1],now,gear,state.yaw_rate_deg_s)
        delta=self.active_delta
        self.travel+=signed(own.heading_degrees-self.last_heading);self.last_heading=own.heading_degrees
        self.peak_overshoot=max(self.peak_overshoot,(1 if delta>0 else -1)*self.travel-abs(delta))
        self.wrong_way=max(self.wrong_way,-(1 if delta>0 else -1)*self.travel)
        command=self.controller.update(state,current,now)
        if self.center_fraction is None and command['phase']=='center':self.center_fraction=abs(self.travel/delta)
        if now-self.capture_started>self.capture_timeout:raise RuntimeError('heading capture did not settle')
        if command['settled']:
            if self.quiet_since is None:self.quiet_since=now;self.quiet_heading=own.heading_degrees
            if abs(signed(own.heading_degrees-self.quiet_heading))>.3:
                self.quiet_since=now;self.quiet_heading=own.heading_degrees
            if now-self.quiet_since>=2:
                result={'case':self.index,'request_id':self.request_id,'gear':gear,'delta_deg':delta,'duration_s':now-self.capture_started,
                        'final_error_deg':command['error_deg'],'peak_overshoot_deg':self.peak_overshoot,
                        'first_center_fraction':self.center_fraction,'target_heading_deg':self.controller.target,
                        'actual_heading_deg':own.heading_degrees,'final_speed_knots':world.speed_knots,
                        'initial_yaw_deg_s':self.initial_yaw,'wrong_way_excursion_deg':self.wrong_way,
                        'retargeted':self.index in self.interrupted}
                self.results.append(result);self.events.append({'kind':'heading_goal_completed',**result})
                self.index+=1;self.mode='warmup';self.entered=now;self.quiet_since=None
                return 'heading_completed',Controls(gear,0),result
        else:self.quiet_since=None
        # Countersteering must not wait behind unrelated telegraph adjustments.
        requested_gear=current.telegraph if command['phase'] in ('center','trim') and current.rudder!=command['rudder_command'] else gear
        return 'heading_'+command['phase'],Controls(requested_gear,command['rudder_command']),command
