"""Direct helm trajectory tracking with a metric route and swept-hull predicate.

No game autopilot or native input calls. Terrain predicate is supplied by a
source-bound map adapter; absence of terrain is only suitable for open water.
"""
from math import atan2,cos,degrees,hypot,radians,sin,isfinite
from functools import lru_cache
import numpy as np
from types import SimpleNamespace
from .control_rollout import Controls,rollout
from .heading_capture import signed
from .braking import braking_trajectory
from .braking_commitment import BrakingCommitment
from .escape_set import check_escape,least_bad_escape


class MetricRoute:
    def __init__(self,points,*,smooth_reference=False):
        self.smooth_reference=bool(smooth_reference)
        self.points=np.asarray(points,dtype=float)
        if self.points.ndim!=2 or self.points.shape[1]!=2 or len(self.points)<2 or not np.isfinite(self.points).all():
            raise ValueError('finite metric route points required')
        self.delta=np.diff(self.points,axis=0);self.length=np.linalg.norm(self.delta,axis=1)
        if np.any(self.length<1e-6):raise ValueError('duplicate route vertices')
        self.s=np.concatenate(([0.],np.cumsum(self.length)));self.total=float(self.s[-1])

    def project(self,x,north,lower=0.,upper=None):
        upper=self.total if upper is None else min(self.total,upper);lower=max(0.,min(lower,upper))
        mask=(self.s[:-1]<=upper)&(self.s[1:]>=lower);indices=np.flatnonzero(mask)
        d=self.delta[indices];length=self.length[indices];start=self.points[indices]
        u=np.sum((np.array([x,north])-start)*d,axis=1)/(length**2)
        u=np.maximum(np.maximum(0.,(lower-self.s[indices])/length),np.minimum(np.minimum(1.,(upper-self.s[indices])/length),u))
        points=start+u[:,None]*d;distance=np.linalg.norm(points-[x,north],axis=1);best=int(np.argmin(distance));i=indices[best]
        return float(self.s[i]+u[best]*length[best]),float(distance[best]),float(degrees(atan2(d[best,0],d[best,1]))%360)

    def point(self,along):
        along=max(0.,min(self.total,along));i=min(len(self.length)-1,int(np.searchsorted(self.s,along,side='right')-1))
        return self.points[i]+self.delta[i]*(along-self.s[i])/self.length[i]


class RouteHelmController:
    def __init__(self,route,model,*,gear=2,clearance=None,horizon=16.,allow_terminal_recovery=False,envelope_check=None,endpoint_tolerance_km=.075,stopping_error_bound=None,trajectory_error_bound=None,escape_schedule=True):
        if gear not in (1,2,3,4) or not 8<=horizon<=30:raise ValueError('bounded forward route controller required')
        self.route=route;self.model=model;self.gear=gear;self.clearance=clearance;self.horizon=horizon
        self.progress=0.;self.minimum_clearance=float('inf');self.stopping=False
        self.held_command=None;self.held_since=0.;self.clock=-.5
        self.final_approach=False
        self.final_gear=1
        self.allow_terminal_recovery=allow_terminal_recovery;self.recovery_used=False
        self.envelope_check=envelope_check
        self.brake_gear=0;self.brake_trigger=None
        self.braking_plan=None
        self.braking_commitment=None
        if not isfinite(endpoint_tolerance_km) or endpoint_tolerance_km<=0:raise ValueError('positive tactical endpoint allowance required')
        self.endpoint_tolerance=endpoint_tolerance_km
        self.stopping_error_bound=stopping_error_bound
        self.approach_gear=None
        self.window_gear=None;self.overshoot=None
        self.escape_schedule=escape_schedule;self.last_escape=None
        self.trajectory_error_bound=trajectory_error_bound
        if trajectory_error_bound is not None and not hasattr(clearance,'with_uncertainty'):
            raise ValueError('uncertainty-aware hull clearance required')

    FRAME_S=.5
    COMMIT_S=1.
    def _clearance_at(self,elapsed,s):
        if self.trajectory_error_bound is not None:
            bounds=self.trajectory_error_bound.at(elapsed,s)
            if bounds is None:return -float('inf')
            return self.clearance.with_uncertainty(s,bounds)
        return self.clearance(s) if self.clearance else float('inf')

    def _escape_after_commit(self,best,current,transition):
        """WP8: a complete escape must exist from the state one commit period along the chosen candidate."""
        trace=best['predicted_path']
        point=next(((t,s) for t,s in trace if t>=self.COMMIT_S-1e-9),trace[-1])
        escape,options=check_escape(self.model,point[1],best['desired'],self._clearance_at,elapsed_offset=point[0],
                                    transition=transition,input_delay=None)
        return escape,options

    def _emergency_escape(self,state,current,transition,gear):
        """WP8: no gear keeps an escape after commit -> start the best escape now instead of braking."""
        escape,options=check_escape(self.model,state,current,self._clearance_at,elapsed_offset=0.,transition=transition,gear=gear)
        # Only a complete escape whose whole length keeps clearance is executed. When none
        # exists the caller keeps the original no-feasible verdict (stop / abort): a manoeuvre
        # predicted to touch land is never commanded (WP8 matrix: 12 groundings otherwise).
        option=escape
        if option is None:
            self.last_escape=None;self.last_escape_options=options;return None
        # Keep the escape direction already started while it stays within 10 m of the best option.
        if self.last_escape is not None:
            same=[o for o in options if (o['telegraph'],o['rudder'])==self.last_escape and o['feasible']==option['feasible']]
            if same and same[0]['min_clearance_km']>=option['min_clearance_km']-.01:option=same[0]
        self.last_escape=(option['telegraph'],option['rudder'])
        return {'desired':Controls(option['telegraph'],option['rudder']),'complete':False,'execute':False,
                'escape_emergency':True,'escape_option':option,'escape_options':options,
                'minimum_clearance_km':option['min_clearance_km'],'no_feasible_trajectory':False}
    def window_gear_limit(self):
        """Highest forward gear whose braking window can be hit at the decision rate.

        At equilibrium speed v the predicted stop point advances about v*scale*FRAME_S per
        decision frame; an acceptable stop lies within tolerance - validated stop error of
        the endpoint. Require the window width 2*(tolerance-reserve) >= 1.5 frame advances."""
        scale=self.model.kinematics.get('km_per_second_per_knot',self.model.parameters.km_per_second_per_knot)
        for g in range(self.gear,0,-1):
            v=self.model.parameters.equilibrium_knots[g+1]
            reserve=self.stopping_error_bound(SimpleNamespace(speed_knots=v),0)
            if reserve is not None and 2*(self.endpoint_tolerance-reserve)>=1.5*v*scale*self.FRAME_S:return g
        return None

    def decide(self,state,current,now=None,stationary_observed=None):
        self.clock=self.clock+.5 if now is None else now
        progress,cross,heading=self.route.project(state.x,state.north,max(0.,self.progress-.4),min(self.route.total,self.progress+2.))
        self.progress=max(self.progress,progress)
        remaining=self.route.total-self.progress
        endpoint_distance=hypot(state.x-self.route.points[-1,0],state.north-self.route.points[-1,1])
        if remaining<2. and not self.stopping and self.stopping_error_bound is not None and self.stopping_error_bound(state,0) is None:
            maximum=getattr(self.stopping_error_bound,'maximum_speed_knots',None)
            supported=[g for g in range(1,self.gear+1) if maximum is not None and self.model.parameters.equilibrium_knots[g+1]<=maximum]
            if state.speed_knots>0 and supported:self.approach_gear=max(supported)
            else:return {'desired':Controls(0,0),'complete':False,'no_feasible_trajectory':True,
                         'reason':'braking_state_outside_validated_envelope','progress_km':self.progress,'cross_track_km':cross,'execute':False}
        # WP5: arrive at a gear whose braking window can be hit at the decision rate.
        if remaining<2. and not self.stopping and not self.final_approach and self.stopping_error_bound is not None:
            hittable=self.window_gear_limit()
            if hittable is not None and hittable<(self.approach_gear or self.gear):
                self.approach_gear=self.window_gear=hittable
        # WP5: past the route end without a braking solution -> stop (safe failure), never cruise on.
        if not self.stopping and not self.final_approach and remaining<=1e-6 and state.speed_knots>1:
            toward=(self.route.points[-1,0]-state.x)*sin(radians(state.heading_deg))+(self.route.points[-1,1]-state.north)*cos(radians(state.heading_deg))
            if toward<0:
                self.stopping=True;self.brake_gear=0;self.braking_plan={'rudder':0,'release_at':self.clock}
                self.overshoot={'t':self.clock,'endpoint_distance_km':endpoint_distance,'speed_knots':state.speed_knots}
                self.brake_trigger={'overshoot':True,'brake_gear':0,'endpoint_distance_km':endpoint_distance}
        # Select the closest attainable world-space stop, rather than compare
        # a curved route's remaining length with a different stopping path.
        if remaining<2. and not self.stopping:
            choices=[];approach=Controls(self.final_gear if self.final_approach else self.gear,current.rudder)
            for mode in ((0,-1) if state.speed_knots>1 else (0,)):
                reserve=self.stopping_error_bound(state,mode) if self.stopping_error_bound else 0.
                if reserve is None or reserve>=self.endpoint_tolerance:continue
                profiles=[(0,0.)]+[(r,hold) for r in dict.fromkeys((current.rudder,-1,1)) if r for hold in (2.,4.,8.)]
                for rudder,hold in profiles:
                    result=braking_trajectory(self.model,state,current,brake_gear=mode,rudder=rudder,rudder_hold_s=hold)
                    endpoint=result['trace'][-1][1];miss=hypot(endpoint.x-self.route.points[-1,0],endpoint.north-self.route.points[-1,1])
                    def clear_stop(t,s):
                        if self.trajectory_error_bound is not None:
                            bound=self.trajectory_error_bound.at(t,s)
                            return bound is not None and self.clearance.with_uncertainty(s,bound)>=0
                        return not self.clearance or self.clearance(s)>=0
                    if result['stopped'] and miss+reserve<=self.endpoint_tolerance and all(clear_stop(t,s) for t,s in result['trace']):
                        choices.append((miss,mode,rudder,hold,reserve))
            best_stop=min(choices,key=lambda c:(c[0],c[1]!=0,abs(c[2])),default=None)
            if best_stop:
                self.stopping=True;self.brake_gear=best_stop[1]
                self.braking_plan={'rudder':best_stop[2],'release_at':self.clock+best_stop[3]}
                self.brake_trigger={'predicted_stop_error_km':best_stop[0],'brake_gear':best_stop[1],
                                    'rudder':best_stop[2],'rudder_hold_s':best_stop[3],
                                    'prediction_error_reserve_km':best_stop[4],'tactical_allowance_km':self.endpoint_tolerance}
        if self.stopping and state.speed_knots<=1:self.brake_gear=0
        gear=self.brake_gear if self.stopping else (self.final_gear if self.final_approach else self.approach_gear or self.gear)
        settled=(abs(state.speed_knots)<.1 and abs(state.rudder_fraction)<.025 and abs(state.yaw_rate_deg_s)<.12) if stationary_observed is None else stationary_observed
        if self.stopping and settled and current==Controls(0,0):
            endpoint=hypot(state.x-self.route.points[-1,0],state.north-self.route.points[-1,1])
            toward=(self.route.points[-1,0]-state.x)*sin(radians(state.heading_deg))+(self.route.points[-1,1]-state.north)*cos(radians(state.heading_deg))
            if self.allow_terminal_recovery and self.endpoint_tolerance<endpoint<=.35 and abs(toward)>.5*endpoint:
                self.stopping=False;self.final_approach=True;self.recovery_used=True;self.final_gear=1 if toward>0 else -1;gear=self.final_gear
            else:
                return {'desired':Controls(0,0),'complete':endpoint<=self.endpoint_tolerance,'progress_km':self.progress,'cross_track_km':cross,
                        'endpoint_error_km':endpoint,'endpoint_allowance_km':self.endpoint_tolerance,'no_feasible_trajectory':endpoint>self.endpoint_tolerance,
                        'normal_precision_pass':endpoint<=self.endpoint_tolerance and not self.recovery_used,'recovery_used':self.recovery_used,'execute':False}
        if self.stopping and abs(state.speed_knots)<1.:
            # Keep neutral throughout the settling window, including frames
            # where the command is already neutral. Residual reverse drift must
            # not send the controller back into a new steering optimization.
            return {'desired':Controls(0,0),'complete':False,'progress_km':self.progress,'cross_track_km':cross,
                    'remaining_km':remaining,'stopping':True,'holding_terminal_neutral':True,'execute':False}
        best=None;by_command={}
        transition=lru_cache(maxsize=16384)(self.model.advance)
        @lru_cache(maxsize=16384)
        def geometry(s,elapsed):
            if self.trajectory_error_bound is not None:
                bounds=self.trajectory_error_bound.at(elapsed,s)
                if bounds is None:return -float('inf'),0.,0.,0.
                clear=self.clearance.with_uncertainty(s,bounds)
            else:clear=self.clearance(s) if self.clearance else float('inf')
            if clear<0:return clear,0.,0.,0.
            along,error,tangent=self.route.project(s.x,s.north,max(0.,progress-.4),min(self.route.total,progress+3.))
            look=self.route.point(along+max(.6,abs(s.speed_knots)*.0026854*12))
            course=tangent if self.route.smooth_reference else degrees(atan2(look[0]-s.x,look[1]-s.north))
            travel_heading=s.heading_deg-s.course_slip_deg+(180 if s.speed_knots<-.1 or gear<0 else 0)
            actual_heading_error=signed(course-travel_heading)
            course_error=0. if self.stopping else radians(actual_heading_error)
            if self.envelope_check is not None:
                check=self.envelope_check(s,elapsed,along,error,actual_heading_error)
                if not check.get('permitted',False):return -float('inf'),along,error,course_error
            return clear,along,error,course_error
        # The final approach (< 2 km) is governed by the certified braking plan, whose own
        # trajectories are checked with the error envelope; the planned stop is its fallback.
        schedule=self.escape_schedule and not self.stopping and not self.final_approach and gear>0 and remaining>=2.
        gear_options=list(range(gear,0,-1)) if schedule else [gear]
        escape_log=[];emergency=None;fallback=None;escape_unavailable=False
        for gear in gear_options:
            best=None;by_command={}
            for rudder in dict.fromkeys((current.rudder,0,-1,1,-2,2)):
                if rudder not in (-2,-1,0,1,2):continue
                holds=set(min(t,self.horizon) for t in (2.,4.,8.,12.,18.,self.horizon))
                if self.stopping and self.braking_plan:
                    remaining_hold=max(0.,self.braking_plan['release_at']-self.clock)
                    continuation_rudder=self.braking_plan['rudder'] if remaining_hold>1e-8 else 0
                    if rudder==continuation_rudder:holds.add(remaining_hold)
                for hold in sorted(holds):
                    command=Controls(gear,rudder);program=[(command,hold)]
                    if hold<self.horizon:program.append((Controls(gear,0),self.horizon-hold))
                    if self.stopping:
                        braking=braking_trajectory(self.model,state,current,brake_gear=gear,rudder=rudder,rudder_hold_s=hold,step_function=transition)
                        if not braking['stopped']:continue
                        trace=braking['trace'];end=trace[-1][1]
                        terminal_error=hypot(end.x-self.route.points[-1,0],end.north-self.route.points[-1,1])
                        reserve=self.stopping_error_bound(state,gear) if self.stopping_error_bound else 0.
                        if reserve is None or terminal_error+reserve>self.endpoint_tolerance:continue
                    else:
                        trace=rollout(state,program,self.model.parameters,dt=.5,initial_controls=current,feedback_period=.5,step_function=transition,initial_input_delay=.12)
                        terminal_error=None
                    cost=0.;feasible=True;min_clear=float('inf');last_progress=progress
                    for elapsed,s in trace:
                        clear,along,error,course_error=geometry(s,elapsed if self.envelope_check is not None or self.trajectory_error_bound is not None else 0.);min_clear=min(min_clear,clear)
                        if clear<0:feasible=False;break
                        cost+=((200 if self.route.smooth_reference else 100)*error**2+1.5*course_error**2)*.5/self.horizon
                        last_progress=along
                    if not feasible:continue
                    cost-=(.5 if self.route.smooth_reference else 3)*(last_progress-progress)
                    cost+=.015*abs(rudder-current.rudder)
                    if self.stopping:cost+=1000*terminal_error**2
                    choice={'desired':command,'cost':cost,'minimum_clearance_km':min_clear,'predicted_path':trace,
                              'planned_hold_s':hold,'complete':False,'progress_km':self.progress,'cross_track_km':cross,
                              'remaining_km':remaining,'stopping':self.stopping,'execute':False}
                    choice['control_envelope_checked']=self.envelope_check is not None
                    choice['trajectory_uncertainty_checked']=self.trajectory_error_bound is not None
                    choice['precision_approach_gear']=self.approach_gear
                    if self.stopping:choice.update(predicted_stop_error_km=terminal_error,prediction_error_reserve_km=reserve,braking_mode=gear,brake_trigger=self.brake_trigger)
                    if command not in by_command or cost<by_command[command]['cost']:by_command[command]=choice
                    if best is None or cost<best['cost']:best=choice
            if not schedule or best is None:
                if schedule:escape_log.append({'gear':gear,'candidate':False})
                if not schedule:break
                continue
            escape,options=self._escape_after_commit(best,current,transition)
            escape_log.append({'gear':gear,'candidate':True,'escape':escape})
            if escape is not None:break
            fallback=(gear,best,by_command)
        else:
            if schedule and fallback is not None:
                # A feasible path exists but no gear keeps a complete escape: take the most
                # conservative (lowest-gear) feasible path and report it, rather than maneuver.
                gear,best,by_command=fallback;escape_unavailable=True
            elif schedule and self.envelope_check is None:
                # No feasible path at any gear: start an escape instead of braking. A caller-supplied
                # tactical envelope owns its own infeasibility verdict, so it keeps the stop result.
                best=None;by_command={}
                emergency=self._emergency_escape(state,current,transition,gear_options[0])
        if emergency is not None:
            return emergency|{'progress_km':self.progress,'cross_track_km':cross,'remaining_km':remaining,'escape_schedule':escape_log}
        if best is None and self.stopping and self.braking_commitment is not None and self.envelope_check is None:
            best=self.braking_commitment.follow(state,self.clock,self.trajectory_error_bound,self.route.points[-1],self.endpoint_tolerance)
            if best is not None:
                best.update(progress_km=self.progress,cross_track_km=cross,remaining_km=remaining,brake_trigger=self.brake_trigger)
        if best is None:return {'desired':Controls(0,0),'complete':False,'no_feasible_trajectory':True,
                               'progress_km':self.progress,'cross_track_km':cross,'execute':False}
        if schedule:best['escape_schedule']=escape_log;best['scheduled_gear']=gear;best['escape_unavailable']=escape_unavailable
        self.last_escape=None
        retained=by_command.get(self.held_command)
        if retained is not None and self.held_command.telegraph==gear and best['desired']!=self.held_command:
            disadvantage=retained['cost']-best['cost']
            # Continuity must not prevent correcting a material route error.
            # Preserve quiet helm near the line, release the commitment as the
            # error grows beyond the 50 m tracking scale.
            continuity_scale=1/(1+(cross/.05)**4)
            if disadvantage<=.08*continuity_scale or self.clock-self.held_since<1.5 and disadvantage<=.4*continuity_scale:
                best=retained;best['retained_helm_for_continuity']=True
        if best['desired']!=self.held_command:self.held_command=best['desired'];self.held_since=self.clock
        if self.stopping:
            self.braking_plan={'rudder':best['desired'].rudder,'release_at':self.clock+best['planned_hold_s']}
            best['braking_plan_release_at']=self.braking_plan['release_at']
            if (not best.get('continued_braking_commitment') and self.brake_gear==0 and self.trajectory_error_bound is not None and best['prediction_error_reserve_km']>0):
                self.braking_commitment=BrakingCommitment(state,current,self.clock,best['predicted_path'],best['desired'].rudder,
                    best['planned_hold_s'],self.route.points[-1],best['prediction_error_reserve_km'],self.endpoint_tolerance,best['minimum_clearance_km'])
        return best
