"""Monitor and finish an already accepted finite STOP program.

This retains the original empirical error budget; it does not certify a newly
reanchored forecast or widen the endpoint tolerance. No native input authority.
"""
from bisect import bisect_left
from dataclasses import asdict,replace
from math import cos,hypot,radians,sin,isfinite
from .control_rollout import Controls
from .heading_capture import signed


class BrakingCommitment:
    def __init__(self,state,current,clock,trace,rudder,hold,goal,reserve,tolerance,clearance):
        self.state=state;self.current=current;self.clock=clock;self.trace=tuple([(0.,state)]+list(trace))
        self.times=tuple(t for t,_ in self.trace);self.rudder=rudder;self.hold=hold;self.goal=tuple(goal)
        self.reserve=reserve;self.tolerance=tolerance;self.clearance=clearance
        self.endpoint_error=hypot(self.trace[-1][1].x-goal[0],self.trace[-1][1].north-goal[1])
        if (reserve is None or not isfinite(reserve) or not isfinite(tolerance) or reserve<=0 or self.endpoint_error+reserve>tolerance or clearance<0 or
                abs(self.trace[-1][1].speed_knots)>=.05 or any(b<=a for a,b in zip(self.times,self.times[1:]))):
            raise ValueError('an accepted bounded complete STOP trajectory is required')

    def follow(self,state,clock,bounds,goal,tolerance):
        elapsed=clock-self.clock
        if bounds is None or tuple(goal)!=self.goal or tolerance!=self.tolerance or not 0<=elapsed<=self.times[-1]:return None
        i=max(1,bisect_left(self.times,elapsed));ta,a=self.trace[i-1];tb,b=self.trace[i]
        u=(elapsed-ta)/(tb-ta)
        ref=replace(a,x=a.x+(b.x-a.x)*u,north=a.north+(b.north-a.north)*u,
                    heading_deg=(a.heading_deg+signed(b.heading_deg-a.heading_deg)*u)%360,
                    speed_knots=a.speed_knots+(b.speed_knots-a.speed_knots)*u)
        error=bounds.at(elapsed,ref)
        if error is None or bounds.at(elapsed,state) is None:return None
        dx,dn=state.x-ref.x,state.north-ref.north;angle=radians(ref.heading_deg)
        deviation={'longitudinal_km':dx*sin(angle)+dn*cos(angle),'lateral_km':dx*cos(angle)-dn*sin(angle),
                   'heading_deg':signed(state.heading_deg-ref.heading_deg),'speed_knots':state.speed_knots-ref.speed_knots}
        if any(not isfinite(v) or getattr(error,k) is None or not isfinite(getattr(error,k)) or abs(v)>getattr(error,k) for k,v in deviation.items()) or hypot(dx,dn)>self.reserve:return None
        hold=max(0.,self.hold-elapsed);rudder=self.rudder if hold>1e-8 else 0
        remaining=[(0.,ref)]+[(t-elapsed,s) for t,s in self.trace if t>elapsed+1e-9]
        return {'desired':Controls(0,rudder),'planned_hold_s':hold,'predicted_path':remaining,
                'continued_braking_commitment':True,'braking_origin':{'game_clock':self.clock,'state':asdict(self.state),
                    'current':asdict(self.current),'rudder':self.rudder,'hold_s':self.hold,'elapsed_s':elapsed},
                'commitment_deviation':deviation,'commitment_error_bounds':asdict(error),
                'commitment_position_reserve_km':self.reserve,'prediction_origin_preserved':True,
                'predicted_stop_error_km':self.endpoint_error,'prediction_error_reserve_km':self.reserve,
                'minimum_clearance_km':self.clearance,'cost':0.,'braking_mode':0,
                'trajectory_uncertainty_checked':True,'execute':False,'stopping':True,'complete':False}
